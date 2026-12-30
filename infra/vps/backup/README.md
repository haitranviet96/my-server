# Daily VPS recovery

Enable `vps_backup_enabled: true` in the VPS playbook **after** migrating both applications. The timer runs once a day at 02:30 Vietnam time and catches up after a missed run. Setting the flag back to false skips installation. Disable the installed timer explicitly with `systemctl disable --now my-server-backup.timer` to stop future runs.

## Prerequisites

As root, prepare `/etc/my-server-backup` with mode `0700`. Install these three nonempty root-owned files with mode `0600`. Keep an independent, secure copy of the recovery credentials outside the VPS.

| File | Contents |
| --- | --- |
| `rclone.conf` | A VPS-specific authorized Google Drive remote with write access. |
| `repository` | A single line such as `rclone:drive:backups/my-server-vps` pointing to a dedicated, already initialized Restic repository. |
| `restic-password` | The password for that repository. |

The playbook installs the tools and timer. It never initializes a repository. Confirm access with `restic snapshots` using the environment below. Ensure `/etc/my-server/vaultwarden.env` is also root-owned and mode `0600`. Both services must use SQLite in their configured data directories. Keep space in `/var/tmp` for two complete copies plus Restic cache space in `/var/cache`.

Every run takes online SQLite backups, copies the remaining app data including vault keys and attachments, and includes the vault environment file in the encrypted snapshot. It restores the exact new snapshot to private temporary storage, verifies contents, and reruns SQLite integrity checks. Only then does it prune older snapshots for this host and tag, keeping 14 daily, 8 weekly and 6 monthly recovery points. The databases are individually consistent. File uploads in progress can span the snapshot boundary.

After installation run `systemctl start my-server-backup.service` once and look for `Verified VPS restore` in `journalctl -u my-server-backup.service`. Monitor failed or stale runs from outside the VPS.

## Restore to a separate directory

Run as root on the recovery machine with the same tools and credentials.

```bash
umask 077
export RCLONE_CONFIG=/etc/my-server-backup/rclone.conf
export RESTIC_PASSWORD_FILE=/etc/my-server-backup/restic-password
export RESTIC_REPOSITORY_FILE=/etc/my-server-backup/repository
restic snapshots --tag my-server-vps
read -r -p 'Verified snapshot ID to restore? ' SNAPSHOT_ID
recovery=$(mktemp -d /var/tmp/my-server-restore.XXXXXXXX)
restic restore "$SNAPSHOT_ID" --verify --target "$recovery"
sqlite3 -readonly "$recovery/vaultwarden/db.sqlite3" 'PRAGMA integrity_check'
sqlite3 -readonly "$recovery/uptime-kuma/kuma.db" 'PRAGMA integrity_check'
```

Both checks must print `ok`. Stop both apps and preserve the old directories for rollback. Replace the complete `vaultwarden` and `uptime-kuma` directories under `/srv/my-server` with the restored copies owned by `19001:19001` and `19002:19002` respectively with mode `0700` on the two data directories. Never merge old SQLite WAL or SHM files into the restored directories. Restore `vaultwarden.env` to `/etc/my-server/` with owner root and mode `0600`. Restart the apps, test a vault login and attachment download, and check Kuma monitors before retiring the previous copies.
