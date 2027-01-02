# GitHub Actions self-hosted runners
{
  config,
  pkgs,
  lib,
  ...
}:
{
  # Older installers left these files outside SOPS. Tighten existing files
  # without recreating them on a fresh system.
  systemd.tmpfiles.rules = [
    # Dynamic runners traverse this parent to reach their private state.
    # Only root should be able to rename the legacy files or runner links.
    "z /var/lib/github-runner 0755 root root -"
    "z /var/lib/github-runner/age-key.txt 0600 root root -"
    "z /var/lib/github-runner/gpg-key.b64 0600 root root -"
    "z /var/lib/github-runner/token 0600 root root -"
  ];

  services.github-runners =
    let
      # The home deployment workflow queues pushes and runs its jobs in order.
      runnerCount = 1;

      # Generate runners dynamically
      generateRunners =
        count:
        builtins.listToAttrs (
          map (
            i:
            let
              runnerName = "runner-${toString i}";
            in
            {
              name = runnerName;
              value = {
                enable = true;
                url = "https://github.com/haitranviet96/my-server";
                tokenFile = config.sops.secrets.github_runner_token.path;
                ephemeral = true;
                replace = true;
                name = "nixos-${runnerName}";

                extraLabels = [
                  "nixos"
                  "docker"
                  "home"
                  "self-hosted"
                  "ephemeral"
                  "instance-${toString i}"
                ];

                extraPackages = with pkgs; [
                  curl
                  docker
                  docker-compose
                  git
                  gnutar
                  jq
                  nodejs_22
                  gcc
                  gnumake
                  gnupg
                  sops
                  rsync
                  openssh
                ];

                serviceOverrides = {
                  SupplementaryGroups = [
                    "docker"
                    "my-server-boot"
                  ];
                  Restart = pkgs.lib.mkForce "always";
                  RestartSec = "10s";

                  # Resource limits
                  MemoryMax = "6G";
                  CPUQuota = "300%";

                  # Security
                  NoNewPrivileges = true;
                  PrivateTmp = true;
                };
              };
            }
          ) (builtins.genList (i: i + 1) count)
        );
    in
    generateRunners runnerCount;

  # A local, single-request service keeps the runner unprivileged. It can
  # only stage the independently fetched main revision for the next boot.
  users.groups.my-server-boot = { };
  systemd.sockets.my-server-boot = {
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = "/run/my-server-boot.sock";
      SocketGroup = "my-server-boot";
      SocketMode = "0660";
      Accept = true;
      MaxConnections = 1;
    };
  };

  # Register runners only after Docker has created the shared networks.
  systemd.services =
    lib.mapAttrs' (
      name: _:
      lib.nameValuePair "github-runner-${name}" {
        requires = [ "docker-networks.service" ];
        after = [ "docker-networks.service" ];
        partOf = [ "docker-networks.service" ];
      }
    ) config.services.github-runners
    // {
      "my-server-boot@" = {
        path = [
          pkgs.git
          config.nix.package
          config.system.build.nixos-rebuild
        ];
        environment.HOME = "/root";
        serviceConfig = {
          ExecStart = "${pkgs.bash}/bin/bash ${./stage-nixos.sh}";
          StandardInput = "socket";
          StandardOutput = "socket";
          StandardError = "journal";
          PrivateTmp = true;
          RuntimeMaxSec = "80min";
        };
      };
    };
}
