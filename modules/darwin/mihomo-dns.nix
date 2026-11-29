{ pkgs, ... }:
let
  pfRules = pkgs.writeText "mihomo-dns.pf" ''
    rdr pass on lo0 inet proto { udp, tcp } from any to 127.0.0.1 port = 53 -> 127.0.0.53 port 53
    # v6: pf can't rdr across families; fail ::1:53 fast so the resolver falls back to 127.0.0.1 (-> mihomo)
    block return quick on lo0 inet6 proto { udp, tcp } from any to ::1 port = 53
  '';
  script = pkgs.writeShellScript "mihomo-dns" ''
    set -euo pipefail

    if ! /sbin/ifconfig lo0 | /usr/bin/grep -q 'inet 127\.0\.0\.53 '; then
      /sbin/ifconfig lo0 alias 127.0.0.53 up
    fi

    /sbin/pfctl -E -a com.apple/com.mihomo.dns -f ${pfRules}
  '';
in
{
  launchd.daemons.mihomo-dns = {
    command = "${script}";
    serviceConfig = {
      RunAtLoad = true;
      KeepAlive.SuccessfulExit = false;
      StandardOutPath = "/var/log/mihomo-dns.log";
      StandardErrorPath = "/var/log/mihomo-dns.log";
    };
  };
}
