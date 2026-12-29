# Networking configuration: SSH, Tailscale, firewall, network bridge
{
  config,
  pkgs,
  lib,
  ...
}:
{
  # SSH configuration - key-only authentication
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      PermitRootLogin = "no";
      KbdInteractiveAuthentication = false;
      PermitEmptyPasswords = false;
      X11Forwarding = true;
    };
  };

  # Tailscale VPN
  services.tailscale = {
    enable = true;
    useRoutingFeatures = "server";
  };

  # # Cloudflared
  # systemd.services.cloudflared = {
  #   description = "Cloudflare Tunnel";
  #   after = [ "network-online.target" ];
  #   wants = [ "network-online.target" ];
  #   wantedBy = [ "multi-user.target" ];

  #   serviceConfig = {
  #     ExecStart = "${pkgs.cloudflared}/bin/cloudflared tunnel run --token-file /home/haitv/.cloudflared/token";
  #     Restart = "always";
  #     RestartSec = "5s";
  #     User = "haitv";
  #   };
  # };

  # firewall
  networking.firewall = {
    enable = true;
    allowedTCPPorts = [
      3493 # Add NUT server (upsd)
      5201 # iperf3
      61208 # glances HTTP
      19999 # netdata default port
      5900 # vnc
    ];
    # Allow Tailscale traffic
    trustedInterfaces = [ "tailscale0" ];
    allowedUDPPorts = [ config.services.tailscale.port ];
  };

  # Network bridge for VMs
  networking.useNetworkd = true;
  networking.useDHCP = false;

  systemd.network = {
    # 1. Interface Renaming & Link Policies
    links = {
      "10-lan0" = {
        matchConfig.Path = "pci-0000:03:00.0";
        linkConfig.Name = "lan0";
      };
      "10-br0" = {
        matchConfig.OriginalName = "br0";
        linkConfig.MACAddressPolicy = "none"; # Inherit MAC from lan0
      };
    };

    # 2. Virtual Device Creation
    netdevs."10-br0".netdevConfig = {
      Name = "br0";
      Kind = "bridge";
      MACAddress = "none"; # Inherit MAC from lan0
    };

    # 3. Network Bindings
    networks = {
      "10-lan0" = {
        matchConfig.Name = "lan0";
        networkConfig.Bridge = "br0";
      };
      "20-br0" = {
        matchConfig.Name = "br0";
        networkConfig.DHCP = "yes";
      };
    };
  };
}
