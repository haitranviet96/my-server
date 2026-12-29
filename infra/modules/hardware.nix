# Hardware configuration: graphic cards, boot, kernel
{
  config,
  pkgs,
  lib,
  ...
}:
{
  imports = [
    # VFIO GPU passthrough for HiveOS VM.
    # Comment this line out if you wish to switch back to host NVIDIA compute/mining.
    # DISABLED: NVIDIA GPU physically removed — no VFIO passthrough needed.
    # ./vfio.nix
  ];

  # GPU drivers
  services.xserver.videoDrivers = [ "amdgpu" ]; # "nvidia" commented out — GPU physically removed

  hardware.amdgpu = {
    initrd.enable = true;
    opencl.enable = true;
  };

  hardware.graphics = {
    enable = true;
  };

  # NVIDIA driver (for CUDA/compute)
  # DISABLED: NVIDIA GPU physically removed. Uncomment when GPU is re-installed.
  # hardware.nvidia = {
  #   package = config.boot.kernelPackages.nvidiaPackages.latest;
  #   modesetting.enable = true;
  #   open = true; # Use open kernel modules (Turing+ GPUs)
  #   nvidiaSettings = false; # No GUI settings app on headless server
  #   nvidiaPersistenced = true; # Keep GPU state persistent for compute workloads
  # };

  # For AMD firmware and CPU microcode
  hardware.enableRedistributableFirmware = true;
  hardware.cpu.amd.updateMicrocode = true;

  # run ras-mc-ctl --summary to check for errors
  hardware.rasdaemon.enable = true;

  # Console-only system (no GUI)
  services.xserver.enable = false;

  # LACT - Linux AMDGPU Controller
  services.lact.enable = true;

  # UEFI Bootloader
  boot.loader.systemd-boot.enable = true;

  boot.kernelPackages = pkgs.linuxPackages_zen;
  boot.kernelParams = [ "iommu=pt" ]; # VM passthrough

  # Temperature monitoring and chassis fan control.
  boot.kernelModules = [
    "k10temp"
    "nct6775"
  ];

  systemd.services.set-fan-speed = {
    description = "Set NCT6798 PWM4 fan speed on boot";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-modules-load.service" ];
    path = with pkgs; [
      coreutils
      gnugrep
    ];
    script = ''
      PERCENT=90
      PWM_VAL=$(( PERCENT * 255 / 100 ))

      for hw in /sys/class/hwmon/hwmon*; do
        if [ -f "$hw/name" ] && grep -qE "nct6798|nct6775" "$hw/name"; then
          echo 1 > "$hw/pwm4_enable"
          echo "$PWM_VAL" > "$hw/pwm4"
          echo "Successfully set pwm4 on $hw to $PWM_VAL ($PERCENT%)"
          exit 0
        fi
      done

      echo "Error: nct6798/nct6775 hwmon device not found" >&2
      exit 1
    '';
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
  };
}
