# Programs and packages configuration
{
  config,
  pkgs,
  lib,
  ...
}:
{
  # system packages
  environment.systemPackages = with pkgs; [
    inetutils
    vim
    curl
    wget
    dua
    tailscale
    nixfmt
    (btop.override {
      rocmSupport = true;
      cudaSupport = true;
    })
    gnupg
    sops
    age
    pciutils # for lspci command
    psmisc # fuser
    lsof
    gptfdisk
    parted
    nvme-cli
    efibootmgr
    tcpdump
    ethtool
    dmidecode
    mc
    ripgrep
    jq
    python3
    uv
    bash
    btrbk
    e2fsprogs # chattr ....
    tmux
    rclone
    antigravity-cli
    bubblewrap
    virt-manager # virt-install
    smartmontools
    caddy
    dig
    nmap
    unzip
    s-tui # power management
    powertop # power management
    linuxPackages.turbostat # power management
    lm_sensors
    hdparm
    stress-ng
    rocmPackages.rocm-smi
    rocmPackages.rocminfo
    amdgpu_top
    libva-utils
    nvtop
    clinfo
  ];

  # Enable nix-ld for FHS compatibility
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = with pkgs; [
    stdenv.cc.cc.lib
    zlib
    ocl-icd # Highly recommended if you are mining with GPUs
    # If the miner complains about other missing .so files, add their packages here
  ];

  # Expose nix-ld libraries so Python virtual environments and C-extensions (e.g. numpy, scipy)
  # can locate libstdc++, zlib, etc. without manual environment variable export
  # environment.sessionVariables = {
  #   LD_LIBRARY_PATH = "/run/current-system/sw/share/nix-ld/lib";
  # };

  # Enable envfs for better environment compatibility
  services.envfs.enable = true;

  # iotop with kernel support
  programs.iotop.enable = true;

  # GPG configuration
  programs.gnupg.agent = {
    pinentryPackage = pkgs.pinentry-curses; # For headless server
  };

  # Git configuration
  programs.git = {
    enable = true;
    config = {
      # Use include.path to load the secret git config
      include.path = config.sops.secrets.git_user_config.path;
      credential.helper = "store";
    };
  };

  # Zsh configuration
  programs.zsh = {
    enable = true;
    enableCompletion = true;
    interactiveShellInit = ''
      # Automatically attach or create tmux session on interactive SSH logins
      if [[ "$USER" == "haitv" && -n "$SSH_CONNECTION" && -n "$SSH_TTY" && "$TERM_PROGRAM" != "vscode" && -z "$TMUX" ]]; then
        exec tmux new-session -A -s main
      fi
    '';
  };

  # Enable direnv and nix-direnv integration
  programs.direnv = {
    enable = true;
    nix-direnv.enable = true;
  };
}
