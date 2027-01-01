# NixOS module for Telegram alerting (AMD Sync Flood, backup failure alerts, daily backup health watchdog)
{
  config,
  pkgs,
  ...
}:
let
  sendTelegramAlert = pkgs.writeShellScriptBin "send-telegram-alert" ''
    set -euo pipefail

    TITLE="''${1:-Alert}"
    BODY="''${2:-}"
    if [ -z "$BODY" ] && [ ! -t 0 ]; then
      BODY=$(${pkgs.coreutils}/bin/cat)
    fi

    # Wait up to 30 seconds for network/DNS reachability
    for _ in $(${pkgs.coreutils}/bin/seq 1 15); do
      if ${pkgs.curl}/bin/curl -s -I --max-time 5 https://api.telegram.org > /dev/null; then
        break
      fi
      ${pkgs.coreutils}/bin/sleep 2
    done

    TOKEN=$(${pkgs.coreutils}/bin/cat ${config.sops.secrets.telegram_bot_token.path})
    CHAT_ID=$(${pkgs.coreutils}/bin/cat ${config.sops.secrets.telegram_chat_id.path})

    # If placeholders are still present, skip sending
    if [ "$TOKEN" = "placeholder_token" ] || [ "$CHAT_ID" = "placeholder_chat_id" ]; then
      echo "Telegram credentials are not configured. Skipping alert."
      exit 0
    fi

    if [ -n "$BODY" ]; then
      MESSAGE="$TITLE"$'\n\n'"$BODY"
    else
      MESSAGE="$TITLE"
    fi

    RESPONSE=$(${pkgs.curl}/bin/curl -sS --max-time 20 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" \
      --data-urlencode "chat_id=$CHAT_ID" \
      --data-urlencode "parse_mode=HTML" \
      --data-urlencode "text=$MESSAGE")

    if ! printf '%s' "$RESPONSE" | ${pkgs.gnugrep}/bin/grep -q '"ok":true'; then
      echo "Telegram API error: $RESPONSE" >&2
      exit 1
    fi
  '';
in
{
  environment.systemPackages = [ sendTelegramAlert ];

  # ═══════════════════════════════════════════════════════════
  # Boot check: AMD Data Fabric Sync Flood crash
  # ═══════════════════════════════════════════════════════════
  systemd.services.sync-flood-check = {
    description = "Check for AMD Data Fabric Sync Flood crash at boot";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];

    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };

    script = ''
      # Check if this boot was caused by a Data Fabric Sync Flood crash (0x08000800)
      if ${pkgs.systemd}/bin/journalctl -b 0 | ${pkgs.gnugrep}/bin/grep -q -E "uncorrected error caused a data fabric sync flood event|0x08000800"; then
        ${sendTelegramAlert}/bin/send-telegram-alert \
          "⚠️ <b>Alert: AMD Data Fabric Sync Flood</b>" \
          "NixOS server rebooted due to an AMD Data Fabric Sync Flood crash! (Error code: <code>0x08000800</code>)"
        echo "AMD Data Fabric Sync Flood detected! Telegram notification sent."
      else
        echo "No AMD Data Fabric Sync Flood crash detected for this boot."
      fi
    '';
  };

  # ═══════════════════════════════════════════════════════════
  # Layer 1: Instant failure alert via OnFailure=unit-failure-alert@%n.service
  # ═══════════════════════════════════════════════════════════
  systemd.services."unit-failure-alert@" = {
    description = "Send Telegram alert on failure of %i";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    path = with pkgs; [
      coreutils
      gnused
      systemd
      inetutils
    ];

    serviceConfig = {
      Type = "oneshot";
    };

    scriptArgs = "%i";
    script = ''
      set -euo pipefail

      UNIT="$1"
      HOST=$(hostname)
      RESULT=$(systemctl show -p Result --value "$UNIT" 2>/dev/null || echo "unknown")
      STATUS=$(systemctl show -p ExecMainStatus --value "$UNIT" 2>/dev/null || echo "unknown")

      # Truncate raw logs before HTML-escaping so entities are never split and message stays under Telegram 4096-char limit
      RAW_LOGS=$(journalctl -u "$UNIT" -n 25 --no-pager -o short-iso 2>&1 | tail -c 2600 || true)
      ESCAPED_LOGS=$(printf '%s' "$RAW_LOGS" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g')
      ESCAPED_UNIT=$(printf '%s' "$UNIT" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g')

      BODY="<b>Unit:</b> <code>$ESCAPED_UNIT</code>"$'\n'"<b>Result:</b> <code>$RESULT</code> (exit code: <code>$STATUS</code>)"$'\n'"<b>Time:</b> $(date '+%Y-%m-%d %H:%M:%S %Z')"$'\n\n'"<b>Recent Logs:</b>"$'\n'"<pre>$ESCAPED_LOGS</pre>"

      ${sendTelegramAlert}/bin/send-telegram-alert \
        "🚨 <b>Backup/Service Failed on $HOST</b>" \
        "$BODY"
    '';
  };

  # ═══════════════════════════════════════════════════════════
  # Layer 2: Daily 06:30 watchdog for missed/stale/degraded backups + Sunday OK summary
  # ═══════════════════════════════════════════════════════════
  systemd.services.backup-health-check = {
    description = "Daily audit of backup timers, snapshots, cloud sync, and Btrfs health";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    onFailure = [ "unit-failure-alert@%n.service" ];
    path = with pkgs; [
      coreutils
      findutils
      gnugrep
      gnused
      util-linux
      btrfs-progs
      systemd
      inetutils
    ];

    serviceConfig = {
      Type = "oneshot";
    };

    script = ''
      set -euo pipefail

      HOST=$(hostname)
      NOW=$(date +%s)
      MAX_AGE=$((25 * 3600))
      ISSUES=()

      # 1. Check required backup timers are active ("cannot run" check)
      for t in btrbk.timer gdrive-backup.timer frigate-mover.timer; do
        if ! systemctl is-active --quiet "$t"; then
          ISSUES+=("Timer inactive: <code>$t</code> is not active")
        fi
      done

      # 2. Check backup services are not left in failed state
      for s in btrbk.service gdrive-backup.service frigate-mover.service; do
        if systemctl is-failed --quiet "$s"; then
          ISSUES+=("Service in failed state: <code>$s</code>")
        fi
      done

      # 3. Check Btrfs mounts and device I/O / corruption error counters
      # Trigger x-systemd.automount on backup drives before inspecting
      ls /media/BackupSystem/ /media/BackupData/ >/dev/null 2>&1 || true

      BACKUP_SYS_MOUNTED=0
      BACKUP_DATA_MOUNTED=0
      for mp in / /mnt/disk1/data /media/BackupSystem /media/BackupData; do
        if findmnt -rn -o FSTYPE -t btrfs --mountpoint "$mp" | grep -qx "btrfs"; then
          if [ "$mp" = "/media/BackupSystem" ]; then
            BACKUP_SYS_MOUNTED=1
          elif [ "$mp" = "/media/BackupData" ]; then
            BACKUP_DATA_MOUNTED=1
          fi
          if ! btrfs device stats -c "$mp" >/dev/null 2>&1; then
            ISSUES+=("Btrfs I/O or corruption errors detected on <code>$mp</code>")
          fi
        else
          ISSUES+=("Volume not mounted as Btrfs: <code>$mp</code>")
        fi
      done

      # 4. Check snapshot existence & freshness (parsed from btrbk name, NOT Btrfs mtime)
      check_snap() {
        local label="$1"
        local dir="$2"
        local prefix="$3"

        if [ ! -d "$dir" ]; then
          ISSUES+=("Snapshot directory missing for <b>$label</b>: <code>$dir</code>")
          return
        fi

        local latest
        latest=$(find "$dir" -mindepth 1 -maxdepth 1 -type d -name "$prefix.*" 2>/dev/null | sort | tail -n 1)
        if [ -z "$latest" ] || [ ! -d "$latest" ]; then
          ISSUES+=("No snapshots found for <b>$label</b> in <code>$dir</code>")
          return
        fi

        local snap_base snap_iso snap_epoch age_secs
        snap_base=$(basename "$latest")
        if [[ "$snap_base" =~ \.([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2}) ]]; then
          snap_iso="''${BASH_REMATCH[1]}-''${BASH_REMATCH[2]}-''${BASH_REMATCH[3]} ''${BASH_REMATCH[4]}:''${BASH_REMATCH[5]}:00"
          snap_epoch=$(date -d "$snap_iso" +%s)
        else
          ISSUES+=("Unparseable snapshot name for <b>$label</b>: <code>$snap_base</code>")
          return
        fi

        age_secs=$((NOW - snap_epoch))
        if [ "$age_secs" -gt "$MAX_AGE" ]; then
          ISSUES+=("Stale snapshot for <b>$label</b>: <code>$snap_base</code> ($((age_secs / 3600))h old &gt; 25h)")
        fi
      }

      # Local snapshots
      check_snap "local /home" "/home/.snapshots" "home"
      check_snap "local /var" "/var/.snapshots" "var"
      check_snap "local /var/lib/vms" "/var/lib/vms/.snapshots" "vms"
      check_snap "local archived" "/mnt/disk1/data/archived/.snapshots" "archived"
      check_snap "local mydata" "/mnt/disk1/data/mydata/.snapshots" "mydata"

      # Target backup HDD snapshots
      if [ "$BACKUP_SYS_MOUNTED" -eq 1 ]; then
        check_snap "BackupSystem/home" "/media/BackupSystem/home" "home"
        check_snap "BackupSystem/var" "/media/BackupSystem/var" "var"
        check_snap "BackupSystem/vms" "/media/BackupSystem/vms" "vms"
      fi

      if [ "$BACKUP_DATA_MOUNTED" -eq 1 ]; then
        check_snap "BackupData/@archived" "/media/BackupData/@archived" "archived"
        check_snap "BackupData/@mydata" "/media/BackupData/@mydata" "mydata"
      fi

      # 5. Read the oneshot state and process start together, even before first success.
      DRIVE_SUMMARY="Google Drive backup succeeded within 25h."
      DRIVE_STATUS=$(systemctl show --timestamp=unix -p ActiveState -p ExecMainStartTimestamp gdrive-backup.service)
      if grep -qx 'ActiveState=activating' <<< "$DRIVE_STATUS"; then
        DRIVE_SUMMARY="Google Drive backup is still running."
        START_EPOCH=$(sed -n 's/^ExecMainStartTimestamp=@\([0-9]\+\)$/\1/p' <<< "$DRIVE_STATUS")
        if [[ -z "$START_EPOCH" ]] || (( START_EPOCH <= 0 || START_EPOCH > NOW )); then
          ISSUES+=("Cannot determine Google Drive backup start time")
        elif (( NOW - START_EPOCH >= 6 * 3600 )); then
          ISSUES+=("Google Drive backup appears stuck (running for $(( (NOW - START_EPOCH) / 3600 ))h)")
        fi
      elif [ -f /var/lib/backup-status/gdrive-last-success ]; then
        LAST_GDRIVE=$(cat /var/lib/backup-status/gdrive-last-success)
        if [[ "$LAST_GDRIVE" =~ ^[0-9]+$ ]]; then
          GDRIVE_AGE=$((NOW - LAST_GDRIVE))
          if [ "$GDRIVE_AGE" -gt "$MAX_AGE" ]; then
            ISSUES+=("Stale Google Drive sync: last succeeded $((GDRIVE_AGE / 3600))h ago (&gt; 25h)")
          fi
        else
          ISSUES+=("Corrupt timestamp in <code>/var/lib/backup-status/gdrive-last-success</code>")
        fi
      else
        # Fallback before first run of updated gdrive-sync.sh
        if ! journalctl -u gdrive-backup.service --since "25 hours ago" -n 50 --no-pager | grep -q "Google Drive backup completed successfully"; then
          ISSUES+=("Google Drive backup has not completed in the last 25h")
        fi
      fi

      # 6. MergerFS epmfs split-brain guard (archived/mydata must live only on disk1)
      for d in /mnt/disk2/data/archived /mnt/disk2/data/mydata; do
        if [ -e "$d" ]; then
          ISSUES+=("MergerFS split-brain risk: <code>$d</code> exists on disk2 and will bypass btrbk!")
        fi
      done

      # Dispatch alert if any issues found, or Sunday weekly heartbeat if all OK
      if [ "''${#ISSUES[@]}" -gt 0 ]; then
        BODY="<b>Time:</b> $(date '+%Y-%m-%d %H:%M:%S %Z')"$'\n'
        for issue in "''${ISSUES[@]}"; do
          BODY+=$'\n'"• $issue"
        done
        echo "Backup health check found ''${#ISSUES[@]} issue(s); sending Telegram alert."
        ${sendTelegramAlert}/bin/send-telegram-alert \
          "⚠️ <b>Backup Health Issue on $HOST</b>" \
          "$BODY"
        # Exit 0 once alert is delivered to prevent duplicate OnFailure notification
        exit 0
      fi

      echo "All backup health checks passed."

      if [ "$(date +%u)" = "7" ] || [ "''${FORCE_SUMMARY:-0}" = "1" ]; then
        ${sendTelegramAlert}/bin/send-telegram-alert \
          "✅ <b>Weekly Backup Health Check: All OK ($HOST)</b>" \
          "All backup timers are active, Btrfs device error counters are 0, and local, BackupSystem and BackupData snapshots are fresh. $DRIVE_SUMMARY"
      fi
    '';
  };

  systemd.timers.backup-health-check = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 06:30:00";
      Persistent = true;
    };
  };
}
