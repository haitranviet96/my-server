# Hardware configuration: Intel graphics, boot, kernel
{
  config,
  pkgs,
  lib,
  ...
}:
{
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver # QuickSync / VAAPI (iHD)
      intel-compute-runtime # OpenCL (essential for Arc)
      vpl-gpu-rt # oneVPL runtime (Video Processing Library)
    ];
  };

  # Set default VA-API driver to iHD (Intel Media Driver)
  environment.variables.LIBVA_DRIVER_NAME = "iHD";

  # For Intel firmware
  hardware.enableRedistributableFirmware = true;

  # Console-only system (no GUI)
  services.xserver.enable = false;

  # Use the latest kernel for better Intel Arc support
  boot.kernelPackages = pkgs.linuxPackages_latest;

  # UEFI Bootloader
  boot.loader.systemd-boot.enable = true;

  # Enable kernel config for iotop
  boot.kernelParams = [
    "pcie_aspm=force"
    "pcie_aspm.policy=powersupersave"
  ];
}
