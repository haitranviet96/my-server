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
    btop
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
    mc
    python3
    bash
    btrbk
    e2fsprogs # chattr ....
    tmux
    rclone
    gemini-cli
    virt-manager # virt-install
    smartmontools
    caddy
    dig
    nmap
    unzip
    s-tui # power management
    powertop # power management
    linuxPackages.turbostat # power management
    stress-ng
    intel-gpu-tools
    libva-utils
    nvtopPackages.intel
    clinfo
  ];

  # Enable nix-ld for FHS compatibility
  programs.nix-ld.enable = true;

  # Enable envfs for better environment compatibility
  services.envfs.enable = true;

  # iotop with kernel support
  programs.iotop.enable = true;

  # GPG configuration
  programs.gnupg.agent = {
    pinentryPackage = pkgs.pinentry-curses; # For headless server
  };

  # sops-nix configuration
  sops = {
    defaultSopsFile = ../secrets.yaml;
    secrets.git_user_config = {
      # This secret will be written to /run/secrets/git_user_config
      # and included in the git config
      mode = "0444";
    };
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
  };
}
