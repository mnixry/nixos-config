{
  config,
  lib,
  pkgs,
  inputs,
  ...
}:
{
  imports = [ inputs.nix-index-database.homeModules.nix-index ];

  home.shell = {
    enableShellIntegration = true;
    enableFishIntegration = config.programs.fish.enable;
    enableBashIntegration = config.programs.bash.enable;
    enableZshIntegration = config.programs.zsh.enable;
    enableNushellIntegration = config.programs.nushell.enable;
  };

  programs.fish = {
    enable = true;
    generateCompletions = true;
    interactiveShellInit = ''
      # Disable the greeting message.
      set fish_greeting
    '';
  };

  programs.bash = {
    enable = true;
    enableVteIntegration = true;
    initExtra = lib.mkBefore ''
      source ${pkgs.blesh}/share/blesh/ble.sh
    '';
  };

  programs.zsh = {
    enable = true;
    enableCompletion = true;
    autosuggestion.enable = true;
    syntaxHighlighting.enable = true;
  };

  programs.nushell = {
    enable = true;
    loadSessionVariables = true;
    settings = {
      history = {
        file_format = "sqlite";
      };
      show_banner = false;
    };
  };

  # starship - an customizable prompt for any shell
  programs.starship = {
    enable = true;
    enableTransience = true;
    presets = [ "nerd-font-symbols" ];
    extraPackages = [ pkgs.jj-starship ];
    settings = {
      custom.jj = {
        when = "jj-starship detect";
        shell = [ "jj-starship" ];
        format = "$output ";
      };
      direnv.disabled = false;
      git_branch.disabled = true;
      git_status.disabled = true;
      mise = {
        disabled = false;
        healthy_symbol = "";
        unhealthy_symbol = "✗ ";
      };
      shell.disabled = false;
    };
  };

  programs.mise = {
    enable = true;
    package = pkgs.mise-bin;
    mutableSettings = true;
    globalConfig.settings = {
      activate_shims = false;
      not_found_auto_install = false;
      paranoid = [ "config" ];
    };
  };

  xdg.configFile."mise/miserc.toml".source = (pkgs.formats.toml { }).generate "miserc.toml" {
    override_tool_versions_filenames = [ "none" ];
  };

  programs.direnv = {
    enable = true;
    nix-direnv.enable = true;
    stdlib = ''
      use_mise() {
        direnv_load ${lib.getExe config.programs.mise.package} direnv exec
      }
    '';
  };

  programs.atuin = {
    enable = true;
    daemon.enable = true;
    settings = {
      sync_frequency = 0;
      inline_height = 10;
      history_filter = [
        ''^ls($|(\s+((-([a-zA-Z0-9]|-)+)|"(\.|[^/])[^"]*"|'(\.|[^/])[^']*'|(\.|[^/\s-])[^\s]*))*\s*$)'' # filter ls command with non-absolute pathes
        ''^cd($|\s+('[^/][^']*'|"[^/][^"]*"|[^/\s'"][^\s]*))$'' # filter cd command with non-absolute pathes
        "/nix/store/.*" # command contains /nix/store
        ''--cookie[=\s]+.+'' # command contains cookie
        ''^\s+'' # filter commands with leading spaces
      ];
      store_failed = false;
    };
  };

  programs.tealdeer.enable = true;
  programs.nix-index.enable = true;

  programs.ghostty =
    let
      shaders = pkgs.fetchFromGitHub {
        owner = "sahaj-b";
        repo = "ghostty-cursor-shaders";
        rev = "06d4e90fb5410e9c4d0b3131584060adddf89406";
        hash = "sha256-G/UIr1bKnxn1AcHl/4FL/jou6b7M2VeREslYVELxdmw=";
      };
    in
    {
      enable = true;
      package = if pkgs.stdenv.hostPlatform.isDarwin then pkgs.ghostty-bin else pkgs.ghostty;
      settings = {
        command = "${pkgs.fish}/bin/fish --login --interactive";
        font-family = config.fonts.fontconfig.defaultFonts.monospace;
        keybind = [
          "global:cmd+backquote=toggle_quick_terminal"
        ];
        custom-shader = [
          "${shaders}/cursor_warp.glsl"
          "${shaders}/ripple_rectangle_cursor.glsl"
        ];

        background-opacity = 0.95;
        background-blur = true;
      }
      // lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
        quick-terminal-position = "top";
        quick-terminal-size = "40%";
        quick-terminal-screen = "main";
        quick-terminal-animation-duration = "0.15";
        quick-terminal-autohide = true;
        quick-terminal-space-behavior = "move";

        macos-option-as-alt = true;
      };
    };

  programs.herdr = {
    enable = true;
    settings = {
      onboarding = false;
      update.version_check = false;

      terminal = {
        default_shell = lib.getExe config.programs.fish.package;
        shell_mode = "auto";
        new_cwd = "follow";
      };

      theme = {
        name = "one-dark";
        custom.panel_bg = "reset";
      };

      ui = {
        agent_panel_sort = "priority";
        toast.delivery = "herdr";
        status_indicators = "symbols";
        show_agent_labels_on_pane_borders = true;
      };
    };
  };
}
