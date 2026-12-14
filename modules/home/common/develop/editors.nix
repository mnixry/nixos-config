{ pkgs, ... }:
{
  home.packages =
    (with pkgs; [
      datagrip
      intellij-idea
    ])
    ++ [
      (if pkgs.stdenv.hostPlatform.isLinux then pkgs.zed-editor else pkgs.brewCasks.zed)
    ];
}
