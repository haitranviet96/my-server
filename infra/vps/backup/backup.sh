#!/usr/bin/env bash
set -euo pipefail
umask 077

config=/etc/my-server-backup
data=/srv/my-server
export RCLONE_CONFIG="$config/rclone.conf"
export RESTIC_PASSWORD_FILE="$config/restic-password"
export RESTIC_REPOSITORY_FILE="$config/repository"
export RESTIC_CACHE_DIR=/var/cache/my-server-backup
if [[ ! -d "$config" || -L "$config" || $(stat -c '%u:%a' "$config") != 0:700 ]]; then
  echo "Expected root-owned mode 0700 directory at $config" >&2
  exit 1
fi
for file in "$RCLONE_CONFIG" "$RESTIC_PASSWORD_FILE" "$RESTIC_REPOSITORY_FILE" /etc/my-server/vaultwarden.env; do
  if [[ ! -f "$file" || -L "$file" || ! -s "$file" || $(stat -c '%u:%a' "$file") != 0:600 ]]; then
    echo "Expected a nonempty root-owned mode 0600 file at $file" >&2
    exit 1
  fi
done
if ! grep -Eq '^rclone:[^:[:space:]]+:[^[:space:]]+$' "$RESTIC_REPOSITORY_FILE"; then
  echo "Expected a dedicated rclone repository in $RESTIC_REPOSITORY_FILE" >&2
  exit 1
fi

# A private staging area keeps the application directories read-only throughout.
work=$(mktemp -d /var/tmp/my-server-backup.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
stage_app() {
  local app=$1 db=$2
  local src="$data/$app/$db"
  if [[ ! -s "$src" || ! -f "$src" || $(realpath -e "$src") != "$src" ]]; then
    echo "Missing or unexpected SQLite path $src" >&2
    exit 1
  fi
  sqlite3 -readonly -batch -bail "$src" '.timeout 10000' ".backup $db"
  rsync -a --no-devices --no-specials --exclude="/$db" --exclude="/$db-*" "$data/$app/" "$app/"
  chown --reference="$src" "$db"
  mv "$db" "$app/$db"
}

check_data() {
  local dir=$1 db file
  for db in vaultwarden/db.sqlite3 uptime-kuma/kuma.db; do
    if [[ ! -s "$dir/$db" || $(sqlite3 -readonly "file:$dir/$db?immutable=1" 'PRAGMA quick_check') != ok ]]; then
      echo "SQLite integrity check failed for $db" >&2
      exit 1
    fi
  done
  for file in vaultwarden.env vaultwarden/rsa_key.pem uptime-kuma/db-config.json; do
    if [[ ! -s "$dir/$file" || -L "$dir/$file" ]]; then
      echo "Missing required backup file $file" >&2
      exit 1
    fi
  done
}

stage_app vaultwarden db.sqlite3
stage_app uptime-kuma kuma.db
install -m 0600 /etc/my-server/vaultwarden.env vaultwarden.env
check_data .

# The stage path changes each run. Group by host and tag, never by temporary path.
snapshot=$(restic backup --json --group-by host,tags --tag my-server-vps vaultwarden uptime-kuma vaultwarden.env |
  jq -er 'select(.message_type == "summary") | .snapshot_id')
restic restore "$snapshot" --verify --target rehearsal
check_data rehearsal
restic forget --host "$(hostname)" --tag my-server-vps --group-by host,tags \
  --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune
echo "Verified VPS restore of $snapshot"
