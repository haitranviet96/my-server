#!/usr/bin/env bash
# Manual maintenance only. Changing the backend interrupts recording.
set -euo pipefail
umask 077
target=${1:-}
case "$target" in
  intel|amd|nvidia|openvino) ;;
  *) echo "Usage: $0 {intel|amd|nvidia|openvino}" >&2; exit 1 ;;
esac
cd "$(dirname "$0")/../services/frigate"
config=/home/haitv/.config/frigate/config.yaml
current=$(awk '/extends:/{f=1} f&&/service:/{print $2; exit}' compose.yml)
case "$current" in
  intel|amd|nvidia|openvino) ;;
  *) echo "Unrecognized current backend" >&2; exit 1 ;;
esac
if [[ $target == "$current" ]]; then
  echo "Already configured for $target"
  exit 0
fi
mountpoint -q /mnt/frigate_media || { echo "Missing recording mount" >&2; exit 1; }
[[ -s $config && -s $config.backup$target ]] || { echo "Check current and target configs" >&2; exit 1; }
candidate=$(mktemp .compose.XXXXXXXX)
trap 'rm -f "$candidate"' EXIT
sed "/extends:/,/service:/ s/service: $current/service: $target/" compose.yml > "$candidate"
docker compose -f "$candidate" config --quiet
cp -- "$config" "$config.backup$current"
docker compose stop frigate
cp -- "$config.backup$target" "$config"
cat "$candidate" > compose.yml
docker compose up -d --no-deps --wait --wait-timeout 180 frigate
