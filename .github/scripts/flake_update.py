#! /nix/var/nix/profiles/default/bin/nix-shell
#! nix-shell -i python3 -p python3Packages.requests python3Packages.pydantic -I nixpkgs=flake:nixpkgs
"""Grouped flake.lock updater for GitHub Actions."""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import requests
from pydantic import BaseModel, Field

GROUPS = ("nixpkgs", "nixpkgs-nixos", "others")
UPDATE_GROUPS = ("all", *GROUPS)
MAINTENANCE_PREFIX = "automated flake lock maintenance at"
RESULT_ARTIFACT_PREFIX = "update-result-"
WORKER_WORKFLOW = "update-group.yml"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "github-actions[bot]@users.noreply.github.com"


def run(*cmd: str) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"{' '.join(cmd)} failed ({proc.returncode}): {detail}")
    return proc.stdout


def warn(msg: str) -> None:
    print(f"::warning::{msg}", flush=True)


def append_env_file(env_name: str, content: str) -> None:
    path = os.environ.get(env_name)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)


def set_output(key: str, value: str) -> None:
    append_env_file("GITHUB_OUTPUT", f"{key}={value}\n")


def add_summary(text: str) -> None:
    append_env_file("GITHUB_STEP_SUMMARY", text + "\n")


class LockedNode(BaseModel):
    type: str
    nar_hash: str = Field(alias="narHash")
    rev: str | None = None
    owner: str | None = None
    repo: str | None = None
    last_modified: int | None = Field(default=None, alias="lastModified")

    @property
    def ident(self) -> str:
        return self.rev or self.nar_hash

    def label(self) -> str:
        if self.rev is None:
            return self.nar_hash
        suffix = ""
        if self.last_modified is not None:
            day = datetime.fromtimestamp(self.last_modified, tz=timezone.utc).strftime("%Y-%m-%d")
            suffix = f" ({day})"
        return f"{self.rev[:7]}{suffix}"

    def compare_url(self, old: LockedNode) -> str | None:
        if self.type == "github" and self.owner and self.repo and self.rev and old.rev:
            return f"https://github.com/{self.owner}/{self.repo}/compare/{old.rev}...{self.rev}"
        return None


class FlakeNode(BaseModel):
    inputs: dict[str, str | list[str]] = Field(default_factory=dict)
    locked: LockedNode | None = None


class NodeChange(BaseModel):
    kind: Literal["added", "removed", "updated"]
    name: str
    old: LockedNode | None = None
    new: LockedNode | None = None

    def format(self) -> str:
        if self.kind == "removed":
            return f"• Removed {self.name}"
        assert self.new is not None
        if self.kind == "added":
            return f"• Added {self.name}: {self.new.label()}"
        assert self.old is not None
        head = f"• {self.name}: {self.old.label()} -> {self.new.label()}"
        url = self.new.compare_url(self.old)
        return f"{head}\n  {url}" if url else head


class FlakeLock(BaseModel):
    root: str
    nodes: dict[str, FlakeNode]

    @classmethod
    def load(cls, path: Path = Path("flake.lock")) -> FlakeLock:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def locked(self, key: str) -> LockedNode:
        node = self.nodes[key].locked
        assert node is not None, f"node {key} has no locked info"
        return node

    def resolve(self, target: str | list[str]) -> str | None:
        if isinstance(target, str):
            return target
        cur: str | None = self.root
        for alias in target:
            if cur is None:
                return None
            nxt = self.nodes[cur].inputs.get(alias)
            if nxt is None:
                return None
            cur = self.resolve(nxt)
        return cur

    def root_revs(self) -> dict[str, str]:
        revs: dict[str, str] = {}
        for name, target in self.nodes[self.root].inputs.items():
            key = self.resolve(target)
            if key is not None:
                revs[name] = self.locked(key).ident
        return revs

    def root_targets(self, new: FlakeLock) -> dict[str, str]:
        old_revs = self.root_revs()
        return {name: rev for name, rev in new.root_revs().items() if rev and old_revs.get(name) != rev}

    def node_paths(self) -> dict[str, str]:
        paths: dict[str, str] = {}
        queue: deque[tuple[str, str]] = deque([(self.root, "")])
        while queue:
            key, prefix = queue.popleft()
            for alias, target in self.nodes[key].inputs.items():
                child = self.resolve(target)
                if child is None or child in paths:
                    continue
                child_path = f"{prefix}/{alias}" if prefix else alias
                paths[child] = child_path
                queue.append((child, child_path))
        return paths

    def diff(self, new: FlakeLock) -> list[NodeChange]:
        old_paths, new_paths = self.node_paths(), new.node_paths()
        changes: list[NodeChange] = []
        for key in set(self.nodes) | set(new.nodes):
            if key == self.root:
                continue
            name = new_paths.get(key) or old_paths.get(key) or key
            if key not in self.nodes:
                changes.append(NodeChange(kind="added", name=name, new=new.locked(key)))
            elif key not in new.nodes:
                changes.append(NodeChange(kind="removed", name=name))
            else:
                old_locked, new_locked = self.locked(key), new.locked(key)
                if old_locked.rev != new_locked.rev or old_locked.nar_hash != new_locked.nar_hash:
                    changes.append(NodeChange(kind="updated", name=name, old=old_locked, new=new_locked))
        return sorted(changes, key=lambda c: c.name)

    def format_diff(self, new: FlakeLock) -> str:
        return "\n".join(change.format() for change in self.diff(new))


class UpdateMeta(BaseModel):
    group: str
    head_before: str
    parent_sha: str
    is_bump: bool
    targets: dict[str, str]


class UpdateResult(BaseModel):
    group: str
    status: Literal["success", "failed", "infra-error", "superseded"]
    base: str
    parent: str
    targets: dict[str, str]
    linux: str
    macos: str
    run_url: str

    def blocks(self, targets: dict[str, str], base: str) -> bool:
        return self.status == "failed" and self.targets == targets and self.base == base

    def failure_summary(self) -> str:
        targets = ", ".join(f"{name}@{rev[:7]}" for name, rev in sorted(self.targets.items()))
        return f"• {self.group} (linux={self.linux}, macos={self.macos}): {targets}\n  {self.run_url}"


class Artifact(BaseModel):
    id: int
    expired: bool


class ArtifactList(BaseModel):
    artifacts: list[Artifact]


class WorkflowRunList(BaseModel):
    total_count: int


def group_inputs(group: str, lock: FlakeLock) -> list[str]:
    if group == "all":
        return []
    if group in ("nixpkgs", "nixpkgs-nixos"):
        return [group]
    if group == "others":
        return [name for name in lock.root_revs() if name not in ("nixpkgs", "nixpkgs-nixos")]
    raise ValueError(f"unknown group: {group}")


def nix_flake_update(inputs: list[str]) -> None:
    run("nix", "flake", "update", *inputs, "--quiet")


class GitHub:
    def __init__(self) -> None:
        self.repo = os.environ.get("GITHUB_REPOSITORY", "")
        self.api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def worker_busy(self) -> bool:
        for status in ("in_progress", "queued", "waiting"):
            resp = self.session.get(
                f"{self.api_base}/repos/{self.repo}/actions/workflows/{WORKER_WORKFLOW}/runs",
                params={"status": status, "per_page": 1},
                timeout=30,
            )
            resp.raise_for_status()
            if WorkflowRunList.model_validate(resp.json()).total_count > 0:
                return True
        return False

    def latest_result(self, group: str) -> UpdateResult | None:
        resp = self.session.get(
            f"{self.api_base}/repos/{self.repo}/actions/artifacts",
            params={"name": f"{RESULT_ARTIFACT_PREFIX}{group}", "per_page": 10},
            timeout=30,
        )
        resp.raise_for_status()
        active = [a for a in ArtifactList.model_validate(resp.json()).artifacts if not a.expired]
        if not active:
            return None
        archive = self.session.get(
            f"{self.api_base}/repos/{self.repo}/actions/artifacts/{active[0].id}/zip",
            timeout=60,
        )
        archive.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
            return UpdateResult.model_validate_json(zf.read("result.json"))

    def known_failures(self, exclude: str) -> list[UpdateResult]:
        failures = []
        for group in GROUPS:
            if group == exclude:
                continue
            result = self.latest_result(group)
            if result and result.status == "failed":
                failures.append(result)
        return failures

    def dispatch(self, group: str, ref: str = "main") -> None:
        resp = self.session.post(
            f"{self.api_base}/repos/{self.repo}/actions/workflows/{WORKER_WORKFLOW}/dispatches",
            json={"ref": ref, "inputs": {"group": group}},
            timeout=30,
        )
        resp.raise_for_status()


def cmd_probe(dry_run: bool) -> None:
    gh = GitHub()
    if not dry_run and gh.worker_busy():
        print(f"{WORKER_WORKFLOW} is already running or queued; skipping this round.")
        return

    base = run("git", "rev-parse", "HEAD").strip()
    old_lock = FlakeLock.load()

    for group in GROUPS:
        run("git", "checkout", "--", "flake.lock")
        nix_flake_update(group_inputs(group, old_lock))

        targets = old_lock.root_targets(FlakeLock.load())
        if not targets:
            print(f"{group}: up to date")
            continue

        prev = gh.latest_result(group)
        if prev and prev.blocks(targets, base):
            print(f"{group}: skipping previously failed update (run: {prev.run_url})")
            continue

        print(f"{group}: update available {json.dumps(targets, sort_keys=True)}")
        if dry_run:
            print(f"[dry-run] would dispatch {WORKER_WORKFLOW} for {group}")
        else:
            gh.dispatch(group)
            add_summary(f"Dispatched `{WORKER_WORKFLOW}` for **{group}**.")
        run("git", "checkout", "--", "flake.lock")
        return

    run("git", "checkout", "--", "flake.lock")
    print("No eligible group updates.")


def cmd_update(group: str, out_dir: Path) -> None:
    if group not in UPDATE_GROUPS:
        raise ValueError(f"unknown group: {group}")

    head_before = run("git", "rev-parse", "HEAD").strip()
    last_subject = run("git", "log", "-1", "--pretty=%s").strip()
    is_bump = last_subject.startswith(MAINTENANCE_PREFIX)
    parent_sha = run("git", "rev-parse", "HEAD~1").strip() if is_bump else head_before

    before_lock = FlakeLock.load()
    nix_flake_update(group_inputs(group, before_lock))

    new_lock = FlakeLock.load()
    targets = before_lock.root_targets(new_lock)
    if not targets:
        print(f"No changes for {group}.")
        set_output("updated", "false")
        return

    parent_lock = FlakeLock.model_validate_json(run("git", "show", f"{parent_sha}:flake.lock"))
    body = parent_lock.format_diff(new_lock)
    if group != "all":
        failures = GitHub().known_failures(exclude=group)
        if failures:
            details = "\n".join(f.failure_summary() for f in failures)
            body += f"\n\nKnown failures in other groups:\n{details}"
        else:
            body += "\n\nKnown failures in other groups: none"
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    subject = f"{MAINTENANCE_PREFIX} {timestamp}"

    out_dir.mkdir(parents=True, exist_ok=True)
    msg_file = out_dir / "COMMIT_MSG"
    msg_file.write_text(f"{subject}\n\n{body}\n\n[skip ci]\n", encoding="utf-8")

    run("git", "config", "user.name", BOT_NAME)
    run("git", "config", "user.email", BOT_EMAIL)
    run("git", "add", "flake.lock")
    commit_args = ["git", "commit", "--amend", "--file", str(msg_file)] if is_bump else ["git", "commit", "--file", str(msg_file)]
    run(*commit_args)

    (out_dir / "update.patch").write_text(run("git", "format-patch", "-1", "--stdout", "HEAD"), encoding="utf-8")
    (out_dir / "flake.lock.diff").write_text(run("git", "diff", head_before, "HEAD", "--", "flake.lock"), encoding="utf-8")
    msg_file.unlink()

    meta = UpdateMeta(
        group=group,
        head_before=head_before,
        parent_sha=parent_sha,
        is_bump=is_bump,
        targets=targets,
    )
    (out_dir / "meta.json").write_text(meta.model_dump_json(indent=2) + "\n", encoding="utf-8")

    set_output("updated", "true")
    set_output("parent_sha", parent_sha)
    add_summary(f"### Flake lock update: {group}\n\n```\n{subject}\n\n{body}\n```")


def cmd_finalize(patch_dir: Path, out_dir: Path, linux: str, macos: str, check_result: str) -> None:
    meta = UpdateMeta.model_validate_json((patch_dir / "meta.json").read_text(encoding="utf-8"))
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    run_url = f"{server}/{repo}/actions/runs/{run_id}"

    status: Literal["success", "failed", "infra-error", "superseded"]
    if check_result == "success" and linux == "success" and macos == "success":
        status = "success"
    elif "failure" in (linux, macos):
        status = "failed"
    else:
        status = "infra-error"

    if status == "success":
        run("git", "config", "user.name", BOT_NAME)
        run("git", "config", "user.email", BOT_EMAIL)
        remote_head = run("git", "ls-remote", "origin", "refs/heads/main").split()[0]

        if remote_head != meta.head_before:
            warn(f"origin/main moved from {meta.head_before} to {remote_head}; skipping push.")
            status = "superseded"
            summary = f"Build succeeded for **{meta.group}**, but `origin/main` moved to `{remote_head}`. Skipping push; next round will retry."
        else:
            run("git", "reset", "--hard", meta.parent_sha)
            run("git", "am", str(patch_dir / "update.patch"))
            lease = f"--force-with-lease=refs/heads/main:{meta.head_before}"
            run("git", "push", lease, "origin", "HEAD:refs/heads/main")
            new_head = run("git", "rev-parse", "HEAD").strip()
            action = "amended maintenance commit" if meta.is_bump else "pushed maintenance commit"
            summary = f"Build succeeded for **{meta.group}**; {action} `{new_head}`."
            print(summary)
    elif status == "failed":
        summary = f"Build failed for **{meta.group}** (linux: `{linux}`, macos: `{macos}`). Recorded failure artifact; push skipped."
        warn(summary)
    else:
        summary = f"Infrastructure error for **{meta.group}** (check result: `{check_result}`). Push skipped; next round will retry."
        warn(summary)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "flake.lock.diff").write_text((patch_dir / "flake.lock.diff").read_text(encoding="utf-8"), encoding="utf-8")
    result = UpdateResult(
        group=meta.group,
        status=status,
        base=meta.head_before,
        parent=meta.parent_sha,
        targets=meta.targets,
        linux=linux,
        macos=macos,
        run_url=run_url,
    )
    (out_dir / "result.json").write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    add_summary(f"### Flake lock update: {meta.group}\n\n{summary}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--dry-run", action="store_true")

    p_update = sub.add_parser("update")
    p_update.add_argument("group", choices=UPDATE_GROUPS)
    p_update.add_argument("--out-dir", type=Path, required=True)

    p_finalize = sub.add_parser("finalize")
    p_finalize.add_argument("--patch-dir", type=Path, required=True)
    p_finalize.add_argument("--out-dir", type=Path, required=True)
    p_finalize.add_argument("--linux", default="")
    p_finalize.add_argument("--macos", default="")
    p_finalize.add_argument("--check-result", default="")

    args = parser.parse_args()
    if args.command == "probe":
        cmd_probe(args.dry_run)
    elif args.command == "update":
        cmd_update(args.group, args.out_dir)
    elif args.command == "finalize":
        cmd_finalize(args.patch_dir, args.out_dir, args.linux, args.macos, args.check_result)


if __name__ == "__main__":
    main()
