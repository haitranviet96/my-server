# VFIO GPU Passthrough configuration
# Dedicated to passing 1x NVIDIA GeForce RTX 5060 Ti (10de:2d04, Audio: 10de:22eb) to HiveOS VM.
# Host display and compute are handled by the AMD Cezanne APU (Vega Graphics).
{
  pkgs,
  lib,
  ...
}:
{
  # Only AMD GPU driver on host (NVIDIA GPU is isolated for VFIO passthrough)
  services.xserver.videoDrivers = lib.mkForce [ "amdgpu" ];

  # Explicitly disable NVIDIA container toolkit on host when GPU is passed through
  hardware.nvidia-container-toolkit.enable = lib.mkForce false;

  # VFIO early boot modules to bind NVIDIA GPU before host drivers can claim it
  boot.initrd.kernelModules = [
    "vfio_pci"
    "vfio"
    "vfio_iommu_type1"
  ];

  boot.kernelParams = [
    # VFIO & IOMMU configuration
    "iommu=pt"
    "vfio-pci.ids=10de:2d04,10de:22eb"
  ];

  boot.extraModprobeConfig = ''
    options vfio-pci ids=10de:2d04,10de:22eb
  '';
}
