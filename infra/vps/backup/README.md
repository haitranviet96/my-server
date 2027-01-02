# VPS backup and recovery

Use this guide to check or restore **Vaultwarden and Uptime Kuma**.
[Restic backups](backup.sh) include both SQLite databases, application files,
vault keys, attachments, and `vaultwarden.env`.

[Check the last backup](#check-the-last-backup) · [Restore data](#restore-to-a-separate-directory) ·
[Set up backups](#set-up-backups)

## Check the last backup

The [timer](my-server-backup.timer) runs daily at **02:30 Vietnam time**
and catches up after a missed run. On the VPS as root, inspect the log.

```bash
journalctl -u my-server-backup.service
```

Look for `Verified VPS restore of` followed by the snapshot ID. Check the
timestamp and any later failures. [VPS releases](../../../docs/updates.md#vps-release-checks)
require a successful restore within 26 hours.

Each run restores the exact snapshot to private temporary storage and checks
the files and databases. Only then does it prune snapshots for this host and
tag, keeping **14 daily, 8 weekly, and 6 monthly** recovery points.

Each database has its own consistent copy. An upload in progress can span
the backup boundary. Monitor missed and failed jobs from outside the VPS.

## Restore to a separate directory

Start on a recovery machine with Bash, Restic, rclone, SQLite, and the
[recovery credentials](#recovery-credentials). Run as root in one Bash session.
You can verify the snapshot while both live apps keep running.

1. Load the credentials and list production snapshots.

   ```bash
   umask 077
   export RCLONE_CONFIG=/etc/my-server-backup/rclone.conf
   export RESTIC_PASSWORD_FILE=/etc/my-server-backup/restic-password
   export RESTIC_REPOSITORY_FILE=/etc/my-server-backup/repository
   restic snapshots --tag my-server-vps
   ```

2. Choose a verified snapshot from before the incident. Restore it into a
   fresh directory. If the restore fails, stop here.

   ```bash
   read -r -p 'Verified snapshot ID to restore? ' SNAPSHOT_ID
   recovery=$(mktemp -d /var/tmp/my-server-restore.XXXXXXXX)
   restic restore "$SNAPSHOT_ID" --verify --target "$recovery"
   ```

3. Check both databases in the restored copy.

   ```bash
   sqlite3 -readonly "$recovery/vaultwarden/db.sqlite3" 'PRAGMA integrity_check'
   sqlite3 -readonly "$recovery/uptime-kuma/kuma.db" 'PRAGMA integrity_check'
   ```

**Both checks must print `ok`.** For a rehearsal, stop here.
For a live restore, confirm the app versions support the restored databases.

## Replace live data

**This interrupts both apps.** Never mix old SQLite WAL or SHM files into
restored directories or run a second vault writer.

1. Pause VPS releases with `VPS_UPDATES_ENABLED=false` and stop both apps.
2. Preserve the existing directories and environment file for rollback.
3. Install the complete restored copies on the VPS with these owners and modes.

   | Destination | Owner | Mode |
   | --- | --- | --- |
   | `/srv/my-server/vaultwarden` | `19001:19001` | `0700` |
   | `/srv/my-server/uptime-kuma` | `19002:19002` | `0700` |
   | `/etc/my-server/vaultwarden.env` | `root:root` | `0600` |

4. Compare the recovered environment with the [Git settings](../README.md#update-vaultwarden-settings)
   privately. If the snapshot contains `vaultwarden/config.json`, preserve it
   separately and reconcile its settings before starting Vaultwarden. Use the
   reviewed SOPS environment for the target release. Recreate Vaultwarden to
   load the environment, start Kuma and test vault login, sync and an attachment download.
   Check Kuma history and fresh monitor results.
5. Keep the old copies until the tests pass. [Verify both apps](../README.md#check-both-apps)
   before resuming releases.

## Set up backups

Use these steps when preparing a VPS. Keep an independent, secure copy
of the recovery credentials outside the server.

### Recovery credentials

Use a root-owned `/etc/my-server-backup` directory with mode `0700`.
Each file must be nonempty, root-owned, and mode `0600`.

| File | Contents |
| --- | --- |
| `rclone.conf` | Dedicated Google Drive remote with write access |
| `repository` | One line, such as `rclone:drive:backups/my-server-vps` |
| `restic-password` | Password for that Restic repository |

<details>
<summary>Prepare the repository and test access from a second machine</summary>

1. From the repository root, install only the tools, private directory,
   and recovery probe. This leaves apps and the timer unchanged.

   ```bash
   ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml \
     --limit a1arm --tags backup_prepare
   ```

2. Install the three files on the VPS. As root, export the three variables
   from [the restore procedure](#restore-to-a-separate-directory).
   For an existing repository, confirm `restic snapshots` works.
   Investigate errors before continuing. Run `restic init` only once for a
   new, dedicated location. The playbook never initializes it.
3. On the VPS as root, run `/usr/local/sbin/my-server-backup-probe`.
   It uploads 64 KiB of random data under `vps-recovery-test` and restores
   it without cache. Keep this snapshot and its ID and SHA-256 digest.
4. On another Linux machine with Bash, Restic, rclone, and GNU coreutils,
   put the independent credentials in `$HOME/.config/vps-recovery`.
   Use the same modes with your own account as owner.
5. From the repository root, replace `SNAPSHOT_ID` and `SHA256` with the
   probe values. Expect `Verified probe` with a matching digest.

   ```bash
   bash infra/vps/backup/probe.sh "$HOME/.config/vps-recovery" SNAPSHOT_ID SHA256
   ```

</details>

<details>
<summary>Enable or stop the daily timer</summary>

1. Confirm both apps use SQLite in the listed directories.
   Check `/etc/my-server/vaultwarden.env` ownership and permissions.
   Reserve space for two full copies in `/var/tmp` and the cache in `/var/cache`.
2. Enable `vps_backup_enabled: true` in the [VPS playbook](../playbook.yml)
   when provisioning with both apps in place.
3. On the VPS as root, run `systemctl start my-server-backup.service`.
   [Check the log](#check-the-last-backup), then rehearse a production restore
   on an independent machine.

To stop future runs, use `systemctl disable --now my-server-backup.timer`.
Setting the playbook flag to `false` only skips installation.

</details>
