# Users configuration: haitv, github-runner
{
  config,
  pkgs,
  lib,
  ...
}:
{
  # Main user
  users.users.haitv = {
    isNormalUser = true;
    uid = 1000;
    group = "users";
    hashedPasswordFile = config.sops.secrets.haitv_password.path;
    extraGroups = [
      "wheel"
      "networkmanager"
      "libvirtd"
      "docker"
      "video"
      "render"
    ];
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIB2+OS6UOfiyAeJNyAvFvPLbVhcjeSTHni08+9O0vTjy nixos-vm"
    ];
    shell = pkgs.zsh;
  };

  # default shell for all newly created interactive users
  users.defaultUserShell = pkgs.zsh;

  # expose shells
  environment.shells = with pkgs; [
    zsh
    bash
  ];

  # GitHub runner user
  users.users.github-runner = {
    isSystemUser = true;
    group = "github-runner";
    extraGroups = [ "docker" ];
  };
  users.groups.github-runner = { };

  # Deploy user for remote nixos-rebuild via SSH
  users.users.deploy = {
    isNormalUser = true;
    uid = 1001;
    group = "users";
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFpBpi50Fn48u210u7Fj6otV6CVeV9FoiRaKdkQoqMSv deploy"
    ];
  };

  # Allow deploy user to run nixos-rebuild without password
  security.sudo.extraRules = [
    {
      users = [ "deploy" ];
      commands = [
        {
          command = "/run/current-system/sw/bin/nixos-rebuild";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
