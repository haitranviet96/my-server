# Daily VPS recovery

Enable `vps_backup_enabled: true` in the VPS playbook **after** migrating both applications. The timer runs once a day at 02:30 Vietnam time and catches up after a missed run. Setting the flag back to false skips installation. Disable the installed timer explicitly with `systemctl disable --now my-server-backup.timer` to stop future runs.

## Before migration

Run this from the repository root to install only the tools, private directory
and recovery probe. This step leaves the apps and backup timer unchanged.

```bash
ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml --limit a1arm --tags backup_prepare
```

Prepare the three files below. Use a new dedicated location for a new
repository. Initialize it once with `restic init` after exporting the
three variables in the restore instructions. For an existing repository
use `restic snapshots` to confirm access. Investigate any error before
attempting initialization.

On the VPS as root, run `/usr/local/sbin/my-server-backup-probe`.
It uploads 64 KiB of random data under the separate tag `vps-recovery-test`,
restores without cache and prints the snapshot ID and SHA-256 digest.
Keep this small snapshot for recovery checks. No app files are involved.

On an independent Linux machine with Bash, Restic, rclone and GNU coreutils,
use the recovery copy of the three files in a private absolute directory
owned by the current user with the same modes. From the repository root run

```bash
bash infra/vps/backup/probe.sh "$HOME/.config/vps-recovery" SNAPSHOT_ID SHA256
```

Supply both values from the VPS output. This invocation only restores.
A matching digest verifies recovery access. Repeat the production restore
checks below after migrating both databases.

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

## Rehearse Kuma before cutover

On NixOS with Restic, jq, Python 3 and Docker available, run
`bash infra/vps/backup/kuma-snapshot.sh`. This takes an online SQLite
backup and copies supporting files into private RAM storage. The active
error log and SQLite sidecars are excluded. It stores a separate encrypted
`kuma-rehearsal` snapshot and prints the full ID and database checksum.
Keep this receipt private. This snapshot is outside daily retention.
Review its retention after the first verified production backups.

From the same checkout, substitute the two values from that receipt and run

```bash
ssh -T a1arm 'sudo -n bash -s -- SNAPSHOT_ID DATABASE_SHA256' < infra/vps/backup/kuma-rehearse.sh
```

The VPS pulls the matching ARM image and restores to a disposable directory
in RAM. It checks the checksum, SQLite integrity, published page and APIs.
The container has no external network, published ports or restart policy.
Compare the reported counts to the source receipt. The image stays cached.
Leave home monitoring active. Use a fresh stopped-source copy for cutover.

## Vaultwarden ARM rehearsal

On the home host, run the following with a received read-only snapshot
containing a standalone database export. Substitute its snapshot name.

```bash
bash infra/vps/backup/vault-rehearse.sh home.20261230T0200 --check
bash infra/vps/backup/vault-rehearse.sh home.20261230T0200 --arm
```

The first command checks the local backup only. The second streams the
database and matching private signing key over SSH to a1arm. It runs the
owner's privileged helper on the VPS. The copy is unpacked in private tmpfs
and removed on exit. No production configuration or mail credentials are
included. This test refuses snapshots with attachment rows. Use a complete
restore procedure if attachments exist. The isolated container has no
external network, no published ports and no Docker logs. Invitations are
disabled in the no-mail rehearsal. Production invitation settings stay
unchanged. The checks cover boot, health, the domain and registration UI.
Owner login and sync remain separate cutover checks.

The service opens each live database using SQLite mode=ro as the owning
application UID. The main database files are mounted read-only within
the service. The app directories allow SQLite to coordinate WAL and
shared-memory files. Only standalone copies use immutable mode. Temporary
exports use private directories and the service's PrivateTmp namespace.
