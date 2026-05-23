{
  config,
  pkgs,
  ...
}:

{
  # Define the nut group explicitly so sops-nix can find it during activation
  users.groups.nut = { };

  power.ups = {
    enable = true;
    mode = "standalone";

    upsd.listen = [
      {
        address = "0.0.0.0";
        port = 3493;
      }
    ];

    ups.cyberpower = {
      driver = "usbhid-ups";
      port = "auto";
      description = "CyberPower CP1500 AVR UPS";
      directives = [
        "ignorelb"
        "lowbatt = 90"
      ];
    };

    upsmon.monitor.cyberpower = {
      user = "upsmon";
      passwordFile = config.sops.secrets.ups_password.path;
      system = "cyberpower@localhost";
      type = "master";
    };

    users.upsmon = {
      passwordFile = config.sops.secrets.ups_password.path;
      upsmon = "primary";
    };
  };
}
