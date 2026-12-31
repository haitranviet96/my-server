#!/usr/bin/env bash
set -euo pipefail
umask 077

# Run as root on the VPS or as the owner with a separate recovery config.
config=${1:-/etc/my-server-backup}
export RCLONE_CONFIG="$config/rclone.conf"
export RESTIC_PASSWORD_FILE="$config/restic-password"
export RESTIC_REPOSITORY_FILE="$config/repository"
for path in "$config" "$RCLONE_CONFIG" "$RESTIC_PASSWORD_FILE" "$RESTIC_REPOSITORY_FILE"; do
  mode=600
  if [[ "$path" == "$config" ]]; then
    mode=700
    test -d "$path"
  else
    test -f "$path" && test -s "$path" || exit 1
  fi
  if [[ -L "$path" || $(stat -c '%u:%a' "$path") != "$EUID:$mode" ]]; then
    echo "Check ownership and permissions on $path" >&2
    exit 1
  fi
done
mapfile -t lines < "$RESTIC_REPOSITORY_FILE"
[[ ${#lines[@]} == 1 && ${lines[0]} =~ ^rclone:[^:[:space:]]+:[^[:space:]]+$ ]] || exit 1

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export RESTIC_CACHE_DIR="$work/cache"
if [[ $# -le 1 ]]; then
  head -c 65536 /dev/urandom > "$work/probe"
  snapshot=$(restic backup --stdin --stdin-filename probe --tag vps-recovery-test --json < "$work/probe" |
    jq -er 'select(.message_type == "summary") | .snapshot_id')
  digest=$(sha256sum "$work/probe" | cut -d' ' -f1)
elif [[ $# == 3 ]]; then
  snapshot=$2
  digest=$3
else
  echo 'Usage: probe.sh [absolute-config-directory [snapshot-id sha256]]' >&2
  exit 1
fi
[[ $snapshot =~ ^[0-9a-f]{64}$ && $digest =~ ^[0-9a-f]{64}$ ]] || exit 1
restic --no-cache restore "$snapshot" --include /probe --verify --target "$work/recovered"
echo "$digest  $work/recovered/probe" | sha256sum -c -
printf 'Verified probe %s %s\n' "$snapshot" "$digest"
