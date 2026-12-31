# Virtualization configuration: Docker, libvirtd
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  # Docker restores containers itself using their Compose restart policies.
  # Check the backing mounts as well as the pools before that can happen.
  dockerMounts = [
    "/home"
    "/var"
    "/var/lib/vms"
    "/mnt/disk1/data"
    "/mnt/disk1/data/archived"
    "/mnt/disk1/data/mydata"
    "/mnt/disk1/data/frigate"
    "/mnt/disk2/data"
    "/mnt/frigate_cache"
    "/mnt/data"
    "/mnt/frigate_media"
  ];
  mountUnits = map (path: "${utils.escapeSystemdPath path}.mount") dockerMounts;
  checkMount =
    path:
    let
      fs = config.fileSystems.${path};
      subvol = lib.findFirst (lib.hasPrefix "subvol=") "subvol=" fs.options;
      root = "/" + lib.removePrefix "/" (lib.removePrefix "subvol=" subvol);
    in
    ''
      if ! root=$(${pkgs.util-linux}/bin/findmnt -rn -o FSROOT -O rw -t ${fs.fsType} --mountpoint ${path}) \
        || [[ "$root" != "${root}" ]]; then
        echo "Docker requires writable ${fs.fsType} ${root} mounted at ${path}" >&2
        exit 1
      fi
    '';
in
{
  virtualisation.docker.enable = true;

  # Keep nofail for host recovery, but stop Docker if a required mount disappears.
  systemd.services.docker = {
    bindsTo = mountUnits;
    after = mountUnits;
    preStart = lib.concatMapStringsSep "\n" checkMount dockerMounts;
  };

  # NVIDIA Container Toolkit (GPU support in Docker)
  # Automatically enabled only when host NVIDIA driver is active
  hardware.nvidia-container-toolkit.enable = config.hardware.nvidia.enabled;

  systemd.services.docker-networks = {
    description = "Ensure shared Docker networks exist";
    wantedBy = [ "docker.service" ];
    requires = [ "docker.service" ];
    after = [ "docker.service" ];
    partOf = [ "docker.service" ];
    path = [ config.virtualisation.docker.package ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      set -euo pipefail
      existing=$(docker network ls --format '{{.Name}}')
      for network in multimedia webserver tools; do
        if ! grep -Fxq "$network" <<< "$existing"; then
          docker network create --driver bridge --ipv6 "$network"
        fi
      done
    '';
  };

  # Docker can restore containers before tailscaled has acquired its address.
  # Only retry the existing gateway after this specific bind failure.
  systemd.services.vps-home-gateway-recovery = {
    description = "Recover the home gateway after a delayed Tailscale address";
    wantedBy = [ "docker.service" ];
    after = [
      "docker-networks.service"
      "tailscaled.service"
    ];
    requires = [ "docker-networks.service" ];
    wants = [ "tailscaled.service" ];
    partOf = [ "docker.service" ];
    path = [
      config.virtualisation.docker.package
      pkgs.iproute2
    ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      Restart = "on-failure";
      RestartSec = "10s";
    };
    script = builtins.readFile ./recover-gateway.sh;
  };

  # Enable virtualization stack (KVM/QEMU)
  virtualisation.libvirtd = {
    enable = true;
    qemu = {
      package = pkgs.qemu_kvm;
      runAsRoot = true;
      swtpm.enable = true;
    };
  };
}
