#!/run/current-system/sw/bin/bash
set -euo pipefail
umask 077

# rclone must be able to persist OAuth token refreshes. Keep its live config
# outside both the Nix store and user-writable directories.
config_dir=/var/lib/gdrive-backup
export RCLONE_CONFIG="$config_dir/rclone.conf"

# On the first run only, import the existing root-owned file. Inspect and
# copy the same open inode even if the user-controlled path changes mid-run.
# A new machine can provision the destination directly as root, mode 0600.
install -d -m 0700 "$config_dir"
if [[ ! -e "$RCLONE_CONFIG" ]]; then
  legacy=/home/haitv/.config/rclone/rclone.conf
  if [[ ! -f "$legacy" || -L "$legacy" ]]; then
    echo "Missing trusted rclone config. Provision $RCLONE_CONFIG as root (0600)." >&2
    exit 1
  fi
  exec {fd}<"$legacy"
  source_fd=/proc/$$/fd/$fd
  if [[ ! -f "$source_fd" || $(readlink "$source_fd") != "$legacy" ||
        $(stat -Lc '%u:%a:%h' "$source_fd") != 0:600:1 ]]; then
    echo "Refusing to migrate an untrusted rclone config." >&2
    exit 1
  fi
  tmp=$(mktemp "$config_dir/.rclone.XXXXXXXX")
  trap 'rm -f -- "$tmp"' EXIT
  cat <&"$fd" > "$tmp"
  exec {fd}<&-
  test -s "$tmp"
  mv -T "$tmp" "$RCLONE_CONFIG"
  trap - EXIT
fi
if [[ ! -f "$RCLONE_CONFIG" || -L "$RCLONE_CONFIG" ||
      $(stat -c '%u:%a' "$RCLONE_CONFIG") != 0:600 ]]; then
  echo "Expected a root-owned rclone config (0600) at $RCLONE_CONFIG." >&2
  exit 1
fi

RCLONE=rclone
DRIVE=GGDRIVE
MAX_AGE_SECS=$((25 * 3600))
NOW_EPOCH=$(date +%s)

# Optimized rclone parameters for large transfers (non-spammy stats for systemd journal)
RCLONE_OPTS=(
  --transfers=16
  --checkers=32
  --drive-chunk-size=128M
  --drive-upload-cutoff=64M
  --max-backlog=50000
  --tpslimit=10
  --tpslimit-burst=10
  --drive-pacer-min-sleep=100ms
  --drive-pacer-burst=200
  --low-level-retries=20
  --retries=10
  --retries-sleep=20s
  --timeout=10m
  --expect-continue-timeout=10m
  --bwlimit=150M
  --stats=1m
  --stats-one-line
  --fast-list
  # Keep local credentials out of every cloud source, including /var.
  --exclude '.local/state/immich-recovery/**'
  --exclude '.ssh/**'
  --exclude 'ssh_host_*_key'
  --exclude 'id_{rsa,ecdsa,ed25519,dsa}*'
  --exclude '.config/rclone/**'
  --exclude 'rclone.conf*'
  --exclude 'lib/gdrive-backup/**'
  --exclude 'lib/github-runner/**'
  --exclude 'lib/private/github-runner/**'
  --exclude 'age-key.txt'
  --exclude 'gpg-key.b64'
  --exclude 'gh_pat'
  --exclude '.git-credentials'
  --exclude '.config/gh/hosts.yml'
  --exclude '.netrc'
  --exclude '.npmrc'
  --exclude '.aws/**'
  --exclude '.oci/**'
  --exclude '.codex/auth.json*'
  --exclude '.codex/sessions/**'
  --exclude '.codex/memories*/**'
  --exclude 'lib/tailscale/**'
  --exclude '.env'
  --exclude '.gnupg/**'
  --exclude '.config/sops/age/**'
  --exclude '.config/age/**'
  --exclude 'sops-nix/**'
  --exclude '*.agekey'
  --exclude '*.local.env'
  --exclude '.decrypted*'
)

get_fresh_snapshot() {
  local label="$1"
  local snap_dir="$2"
  local prefix="$3"

  if [ ! -d "$snap_dir" ]; then
    echo "ERROR: Snapshot directory missing for ${label}: ${snap_dir}" >&2
    exit 1
  fi

  local latest
  latest=$(find "$snap_dir" -mindepth 1 -maxdepth 1 -type d -name "${prefix}.*" 2>/dev/null | sort | tail -n 1)
  if [ -z "$latest" ] || [ ! -d "$latest" ]; then
    echo "ERROR: No ${label} snapshot found in ${snap_dir}" >&2
    exit 1
  fi

  local snap_base snap_iso snap_epoch age_secs
  snap_base=$(basename "$latest")
  if [[ "$snap_base" =~ \.([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2}) ]]; then
    snap_iso="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}-${BASH_REMATCH[3]} ${BASH_REMATCH[4]}:${BASH_REMATCH[5]}:00"
    snap_epoch=$(date -d "$snap_iso" +%s)
  else
    echo "ERROR: Cannot parse timestamp from ${label} snapshot: ${snap_base}" >&2
    exit 1
  fi

  age_secs=$((NOW_EPOCH - snap_epoch))
  if (( age_secs < 0 || age_secs > MAX_AGE_SECS )); then
    echo "ERROR: Latest ${label} snapshot (${snap_base}) is in the future or older than 25h." >&2
    exit 1
  fi

  printf '%s\n' "$latest"
}

echo "=================================="
echo "Google Drive Backup Started"
echo "Time: $(date)"
echo "=================================="

# Validate all 4 snapshots exist and are fresh before starting syncs
LATEST_HOME=$(get_fresh_snapshot "home" "/home/.snapshots" "home")
LATEST_VAR=$(get_fresh_snapshot "var" "/var/.snapshots" "var")
LATEST_ARCHIVED=$(get_fresh_snapshot "archived" "/mnt/disk1/data/archived/.snapshots" "archived")
LATEST_MYDATA=$(get_fresh_snapshot "mydata" "/mnt/disk1/data/mydata/.snapshots" "mydata")

# Copy only. Never propagate local deletions to existing Drive backups.
# The daily SQLite export is .config/vaultwarden/db.sqlite3.backup. Restore
# it as db.sqlite3 without old WAL/SHM files, alongside the other vault data.
echo ""
echo "Syncing home from snapshot: $LATEST_HOME"
"$RCLONE" copy "$LATEST_HOME/haitv" "$DRIVE:backups/haitv" \
  "${RCLONE_OPTS[@]}" \
  --exclude ".cache/**" \
  --exclude ".local/share/Trash/**" \
  --exclude ".vscode-server/**" \
  --exclude ".cursor-server/**" \
  --exclude ".local/share/pnpm/**" \
  --exclude "rocblas_extract/**" \
  --exclude "*.pkg.tar.zst" \
  --exclude ".docker/**" \
  --exclude ".dotnet/**" \
  --exclude ".pearld/**" \
  --exclude ".npm/**" \
  --exclude ".cargo/**" \
  --exclude "my_project_env/**" \
  --exclude "immich/postgres/**"

# Sync var directory from latest snapshot (preserving VM XML definitions under lib/libvirt/qemu)
echo ""
echo "Syncing var from snapshot: $LATEST_VAR"
"$RCLONE" copy "$LATEST_VAR" "$DRIVE:backups/var" \
  "${RCLONE_OPTS[@]}" \
  --exclude "cache/**" \
  --exclude "tmp/**" \
  --exclude "lib/docker/**" \
  --exclude "lib/libvirt/images/**" \
  --exclude "lib/libvirt/boot/**"

# Sync data archived folder from latest snapshot
echo ""
echo "Syncing archived from snapshot: $LATEST_ARCHIVED"
"$RCLONE" copy "$LATEST_ARCHIVED" "$DRIVE:backups/archived" \
  "${RCLONE_OPTS[@]}" \
  --exclude ".snapshots/**"

# Sync data mydata folder from latest snapshot
echo ""
echo "Syncing mydata from snapshot: $LATEST_MYDATA"
"$RCLONE" copy "$LATEST_MYDATA" "$DRIVE:backups/mydata" \
  "${RCLONE_OPTS[@]}" \
  --exclude ".snapshots/**"

mkdir -p /var/lib/backup-status
date +%s > /var/lib/backup-status/gdrive-last-success

echo ""
echo "=================================="
echo "Google Drive backup completed successfully"
echo "Time: $(date)"
echo "=================================="
