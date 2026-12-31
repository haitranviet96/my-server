{ ... }:
let
  lan = "192.168.1.122";
  lanPrefix = "fd4f:7519:975:1::";
  lanDns = "${lanPrefix}122";
  tail = "100.109.243.34";
  # Home Caddy proxies private Kuma access to the VPS. Vaultwarden stays public.
  sites = [
    "bazarr"
    "disk"
    "file"
    "frigate"
    "glances"
    "home"
    "image"
    "jellyfin"
    "mon"
    "portainer"
    "prowlarr"
    "qbit"
    "radarr"
    "seerr"
    "sonarr"
    "speed"
    "up"
  ];
  homeView = name: address: {
    inherit name;
    view-first = true;
    # For these exact names return NODATA for AAAA and HTTPS queries. Otherwise
    # clients could use the public IPv6 wildcard instead of the direct route.
    local-zone = [ ''"haivita.top." transparent'' ];
    local-data = map (site: ''"${site}.haivita.top. 60 IN A ${address}"'') sites;
  };
in
{
  # Add a stable DNS endpoint alongside the existing DHCP and ISP addresses.
  systemd.network.networks."20-br0" = {
    address = [ "${lanDns}/64" ];
    networkConfig = {
      # Keep learning the ISP prefix and default route from the ZTE.
      IPv6AcceptRA = true;
      IPv6SendRA = true;
      DHCPPrefixDelegation = false;
    };
    ipv6SendRAConfig = {
      # Only advertise the on-link ULA. The ZTE supplies the gateway and DNS.
      RouterLifetimeSec = 0;
      EmitDNS = false;
      EmitDomains = false;
      Managed = false;
      OtherInformation = true;
    };
    ipv6Prefixes = [
      {
        Prefix = "${lanPrefix}/64";
        OnLink = true;
        AddressAutoconfiguration = true;
        Assign = false;
        PreferredLifetimeSec = 1800;
        ValidLifetimeSec = 3600;
      }
    ];
  };

  services.unbound = {
    enable = true;
    checkconf = true;
    resolveLocalQueries = false;
    settings = {
      server = {
        interface = [
          lan
          lanDns
          tail
        ];
        access-control = [
          "0.0.0.0/0 refuse"
          "::/0 refuse"
          "${lanPrefix}/64 allow"
          "192.168.1.0/24 allow"
          "100.64.0.0/10 allow"
        ];
        access-control-view = [
          "192.168.1.0/24 lan"
          "${lanPrefix}/64 lan"
          "100.64.0.0/10 tailnet"
          "100.65.7.33/32 public"
        ];
        hide-identity = true;
        hide-version = true;
      };
      view = [
        (homeView "lan" lan)
        (homeView "tailnet" tail)
        # Kuma must monitor the public path, even if the VPS accepts tailnet DNS.
        {
          name = "public";
          view-first = true;
        }
      ];
      # Never forward back to the router or Tailscale's resolver.
      forward-zone = [
        {
          name = ''"."'';
          forward-addr = [
            "1.1.1.1"
            "1.0.0.1"
          ];
        }
      ];
    };
  };

  # tailscale0 is already trusted in networking.nix.
  networking.firewall.interfaces.br0 = {
    allowedTCPPorts = [ 53 ];
    allowedUDPPorts = [ 53 ];
  };
}
