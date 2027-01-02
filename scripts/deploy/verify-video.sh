#!/usr/bin/env bash
# A mismatch requires an explicit maintenance window. Never recreate video services here.
set -euo pipefail
cd "$(dirname "$0")/../.."
service=${1:-}
case "$service" in
  jellyfin|frigate) ;;
  *) echo "Expected jellyfin or frigate" >&2; exit 1 ;;
esac
compose=(docker compose --env-file /dev/null -f "services/$service/compose.yml")
actual=$(docker inspect --type container --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' "$service")
image=$("${compose[@]}" config --images)
expected=$(bash scripts/deploy/config-hash.sh "$service" "$actual" "$image" "${compose[@]}")
[[ $expected == "$service $actual" ]] ||
  { echo "$service configuration drift. Review before restarting." >&2; exit 1; }
local_id=$(docker image inspect --format '{{.Id}}' "$image")
running=$(docker inspect --type container --format '{{.State.Running}} {{.Image}}' "$service")
[[ $running == "true $local_id" ]] || { echo "Review $service image and state" >&2; exit 1; }

if [[ $service == jellyfin ]]; then
  docker exec jellyfin curl -fsS --max-time 5 http://127.0.0.1:8096/health | grep -q Healthy
  docker exec jellyfin /usr/lib/jellyfin-ffmpeg/ffmpeg -nostdin -loglevel error \
    -vaapi_device /dev/dri/renderD128 -f lavfi -i testsrc2=size=640x360:rate=24 \
    -frames:v 24 -vf format=nv12,hwupload -c:v h264_vaapi -f null -
  echo "Jellyfin healthy. VAAPI encoding passed."
else
  docker exec -i frigate python3 - < scripts/deploy/check-recordings.py
fi
