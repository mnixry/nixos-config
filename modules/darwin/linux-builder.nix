{ pkgs, ... }:
{
  nix.linux-builder = {
    enable = true;
    package = pkgs.darwin.linux-builder-vz;
    ephemeral = true;
    systems = [
      "aarch64-linux"
      "x86_64-linux"
    ];
    config.virtualisation = {
      cores = 4;
      darwin-builder = {
        memorySize = 6 * 1024;
        diskSize = 40 * 1024;
      };
      vz.nestedVirtualization = true;
    };
  };
}
