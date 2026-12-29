# Storage configuration: filesystems, MergerFS, btrbk, mover, spindown
{
  pkgs,
  ...
}:
let
  # Run as the database owner. Keep the last good export until its replacement
  # passes SQLite's integrity check and can be renamed on the same filesystem.
  vaultwardenBackup = pkgs.writeShellScript "vaultwarden-backup" ''
    set -euo pipefail
    umask 077
    cd /home/haitv/.config/vaultwarden
    test -s db.sqlite3
    tmp=$(${pkgs.coreutils}/bin/mktemp -d .backup.XXXXXXXX)
    trap '${pkgs.coreutils}/bin/rm -rf -- "$tmp"' EXIT
    sqlite=(${pkgs.sqlite}/bin/sqlite3 -readonly -batch -bail -init /dev/null)
    "''${sqlite[@]}" db.sqlite3 '.timeout 5000' ".backup $tmp/db.sqlite3"
    test "$("''${sqlite[@]}" "$tmp/db.sqlite3" 'PRAGMA quick_check')" = ok
    ${pkgs.coreutils}/bin/mv -fT "$tmp/db.sqlite3" db.sqlite3.backup
  '';
in
{
  # ═══════════════════════════════════════════════════════════
  # Mounts
  # ═══════════════════════════════════════════════════════════

  # ── SSD Frigate Cache (NOCOW subvolume on OS SSD) ──
  # Managed by disko (disko.nix @frigate_cache subvolume).

  # ── Disk 1: Daily Worker ──
  fileSystems."/mnt/disk1/data" = {
    device = "UUID=ab55a029-4dac-40cd-8b0a-644037166af7";
    fsType = "btrfs";
    options = [
      "subvol=@data"
      "compress=zstd"
      "nofail"
    ];
  };

  # @nvr submount INSIDE @data — appears as /mnt/disk1/data/frigate
  fileSystems."/mnt/disk1/data/frigate" = {
    device = "UUID=ab55a029-4dac-40cd-8b0a-644037166af7";
    fsType = "btrfs";
    options = [
      "subvol=@nvr"
      "nodatacow"
      "nofail"
    ];
  };

  # @data/archived — btrbk source for BackupData
  fileSystems."/mnt/disk1/data/archived" = {
    device = "UUID=ab55a029-4dac-40cd-8b0a-644037166af7";
    fsType = "btrfs";
    options = [
      "subvol=@data/archived"
      "compress=zstd"
      "nofail"
    ];
  };

  # @data/mydata — btrbk source for BackupData
  fileSystems."/mnt/disk1/data/mydata" = {
    device = "UUID=ab55a029-4dac-40cd-8b0a-644037166af7";
    fsType = "btrfs";
    options = [
      "subvol=@data/mydata"
      "compress=zstd"
      "nofail"
    ];
  };

  # ── Disk 2: Media Vault ──
  fileSystems."/mnt/disk2/data" = {
    device = "UUID=f8bc201b-3797-465f-baaa-460f178dca10";
    fsType = "btrfs";
    options = [
      "subvol=@data"
      "compress=zstd"
      "nofail"
    ];
  };

  # ── Backup Drives (automount, unchanged) ──
  fileSystems."/media/BackupData" = {
    device = "UUID=db7abc45-ab91-4f5f-8fc8-05e283b3952e";
    fsType = "btrfs";
    options = [
      "noauto"
      "nofail"
      "x-systemd.automount"
      "compress=zstd"
    ];
  };

  fileSystems."/media/BackupSystem" = {
    device = "UUID=d840202e-d646-420b-997a-196385424912";
    fsType = "btrfs";
    options = [
      "noauto"
      "nofail"
      "x-systemd.automount"
      "compress=zstd"
    ];
  };

  # ── VM disk images ──
  # Managed by disko (disko.nix @vms subvolume).
  # nodatacow disables COW for all files in this subvolume (incompatible with compress)
  # Existing files also need chattr +C set explicitly after copying

  # ═══════════════════════════════════════════════════════════
  # MergerFS Pools
  # ═══════════════════════════════════════════════════════════

  environment.systemPackages = [ pkgs.mergerfs ];

  # Unified data pool: everything under one roof
  fileSystems."/mnt/data" = {
    device = "/mnt/disk1/data:/mnt/disk2/data";
    fsType = "fuse.mergerfs";
    options = [
      "defaults"
      "allow_other"
      "use_ino"
      "category.create=epmfs"
      "dropcacheonclose=true"
      "cache.files=partial"
      "nofail"
      "x-systemd.requires=mnt-disk1-data.mount"
      "x-systemd.requires=mnt-disk2-data.mount"
    ];
  };

  # Frigate pool: SSD cache (write target) + HDD archive (read)
  fileSystems."/mnt/frigate_media" = {
    device = "/mnt/frigate_cache:/mnt/disk1/data/frigate";
    fsType = "fuse.mergerfs";
    options = [
      "defaults"
      "allow_other"
      "use_ino"
      "category.create=ff"
      "dropcacheonclose=true"
      "cache.files=partial"
      "nofail"
      "x-systemd.requires=mnt-frigate_cache.mount"
      "x-systemd.requires=mnt-disk1-data-frigate.mount"
    ];
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/backup-status 0755 root root -"
  ];

  # ═══════════════════════════════════════════════════════════
  # Daily mover from SSD cache to Disk 1 @nvr
  # ═══════════════════════════════════════════════════════════

  systemd.services.frigate-mover = {
    description = "Move Frigate recordings from SSD cache to HDD archive";
    onFailure = [ "unit-failure-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = pkgs.writeShellScript "frigate-mover" ''
        set -euo pipefail
        cache=/mnt/frigate_cache
        archive=/mnt/disk1/data/frigate

        # Fail the service (and trigger OnFailure) if a nofail mount is missing.
        require_subvolume() {
          local root
          if ! root=$(${pkgs.util-linux}/bin/findmnt -rn -t btrfs -O rw -o FSROOT --mountpoint "$1") \
            || [[ "$root" != "$2" ]]; then
            echo "Expected writable Btrfs subvolume $2 at $1" >&2
            exit 1
          fi
        }
        require_subvolume "$cache" /@frigate_cache
        require_subvolume "$archive" /@nvr

        # Leave previews and recordings modified in the last 15 minutes for tomorrow.
        cd "$cache"
        ${pkgs.findutils}/bin/find . -xdev -type f -mmin +15 -print0 |
          ${pkgs.rsync}/bin/rsync -a --checksum --from0 --files-from=- --remove-source-files ./ "$archive/"
        ${pkgs.findutils}/bin/find . -xdev -mindepth 1 -type d -mmin +15 -empty -delete
      '';
    };
    after = [
      "mnt-frigate_cache.mount"
      "mnt-disk1-data-frigate.mount"
    ];
    wants = [
      "mnt-frigate_cache.mount"
      "mnt-disk1-data-frigate.mount"
    ];
  };

  systemd.timers.frigate-mover = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 12:00:00";
      Persistent = true;
    };
  };

  # (disk1-backup rsync removed — replaced by btrbk incremental BTRFS backup)

  # ═══════════════════════════════════════════════════════════
  # btrbk incremental backups
  # ═══════════════════════════════════════════════════════════

  environment.etc."btrbk/btrbk.conf".source = ./btrbk.conf;

  systemd.services.btrbk = {
    description = "Incremental btrfs backups";
    onFailure = [ "unit-failure-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = pkgs.writeShellScript "btrbk-verify-mounts" ''
        set -euo pipefail
        # Trigger x-systemd.automount on backup drives
        ${pkgs.coreutils}/bin/ls /media/BackupSystem/ /media/BackupData/ >/dev/null 2>&1 || true

        missing=()
        for mp in \
          /home \
          /var \
          /var/lib/vms \
          /mnt/disk1/data \
          /mnt/disk1/data/archived \
          /mnt/disk1/data/mydata \
          /media/BackupSystem \
          /media/BackupData; do
          if ! ${pkgs.util-linux}/bin/findmnt -rn -o FSTYPE -t btrfs --mountpoint "$mp" | ${pkgs.gnugrep}/bin/grep -qx "btrfs"; then
            missing+=("$mp")
          fi
        done

        if [ "''${#missing[@]}" -gt 0 ]; then
          echo "ERROR: Cannot run btrbk — required Btrfs volumes are not mounted: ''${missing[*]}" >&2
          exit 1
        fi
      '';
      ExecStart = pkgs.writeShellScript "daily-backup" ''
        set -euo pipefail
        # Still protect the other datasets if the vault export fails, but
        # propagate that failure to the existing systemd notification handler.
        status=0
        ${pkgs.util-linux}/bin/setpriv --reuid=haitv --regid=users --clear-groups \
          ${vaultwardenBackup} || {
            echo "Vaultwarden SQLite export failed. The prior export may be stale." >&2
            status=1
          }
        ${pkgs.btrbk}/bin/btrbk run
        exit "$status"
      '';
    };
    # Wait for backup targets AND all source volumes (use wants + ExecStartPre check so mount failures trigger OnFailure)
    after = [
      "media-BackupSystem.mount"
      "media-BackupData.mount"
      "mnt-disk1-data.mount"
      "mnt-disk1-data-archived.mount"
      "mnt-disk1-data-mydata.mount"
      "var-lib-vms.mount"
    ];
    wants = [
      "media-BackupSystem.mount"
      "media-BackupData.mount"
      "mnt-disk1-data.mount"
      "mnt-disk1-data-archived.mount"
      "mnt-disk1-data-mydata.mount"
      "var-lib-vms.mount"
    ];
  };

  systemd.timers.btrbk = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 02:00:00";
      Persistent = true;
    };
  };

  # ═══════════════════════════════════════════════════════════
  # Google Drive backup (staggered after btrbk)
  # ═══════════════════════════════════════════════════════════

  systemd.services.gdrive-backup = {
    description = "Sync latest backups to Google Drive";
    onFailure = [ "unit-failure-alert@%n.service" ];
    path = with pkgs; [
      coreutils
      findutils
      gnugrep
      rclone
      util-linux
    ];
    serviceConfig = {
      Type = "oneshot";
      User = "root";
      StateDirectory = "gdrive-backup";
      StateDirectoryMode = "0700";
      UMask = "0077";
      ExecStart = "${pkgs.bash}/bin/bash ${../../../scripts/backup/gdrive-sync.sh}";
    };
    # Wait for btrbk to finish so snapshots are up-to-date before syncing
    after = [
      "mnt-disk1-data.mount"
      "mnt-disk1-data-archived.mount"
      "mnt-disk1-data-mydata.mount"
      "btrbk.service"
    ];
    wants = [
      "mnt-disk1-data.mount"
      "mnt-disk1-data-archived.mount"
      "mnt-disk1-data-mydata.mount"
    ];
  };

  systemd.timers.gdrive-backup = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 04:00:00";
      Persistent = true;
    };
  };

  # ═══════════════════════════════════════════════════════════
  # HDD Spindown
  # ═══════════════════════════════════════════════════════════

  systemd.services.hdd-spindown = {
    description = "Spin down HDDs after 30 minutes of inactivity";
    wantedBy = [ "multi-user.target" ];
    after = [ "multi-user.target" ];
    path = [ pkgs.hdparm ];
    script = ''
      # WD Ultrastar 12TB drives (30 min)
      hdparm -S 241 /dev/disk/by-id/ata-WDC_WUH721414ALE6L4_9MGH6TAK
      hdparm -S 241 /dev/disk/by-id/ata-WDC_WUH721414ALE6L4_Y5HWJE0C
      # Toshiba backup drives (30 min)
      hdparm -S 241 /dev/disk/by-id/ata-TOSHIBA_DT01ACA050_84A1SHUBS
      hdparm -S 241 /dev/disk/by-id/ata-TOSHIBA_HDWD220_41U1S1QOSC9H
    '';
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
  };
}
