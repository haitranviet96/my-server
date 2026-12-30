#!/usr/bin/env bash
# Run on the VPS as root with an explicit snapshot ID and database checksum.
set -euo pipefail
umask 077
snapshot=${1:?snapshot ID required}
digest=${2:?database SHA-256 required}
[[ $snapshot =~ ^[0-9a-f]{64}$ && $digest =~ ^[0-9a-f]{64}$ ]]
[[ $EUID == 0 && $(uname -m) == aarch64 ]]
config=/etc/my-server-backup
export RCLONE_CONFIG="$config/rclone.conf"
export RESTIC_PASSWORD_FILE="$config/restic-password"
export RESTIC_REPOSITORY_FILE="$config/repository"
image=louislam/uptime-kuma:2.2.1
docker pull --quiet "$image"
image=$(docker image inspect --format '{{.Id}}' "$image")
[[ $(docker image inspect --format '{{.Architecture}}' "$image") == arm64 ]]
[[ $(df --output=avail -B1 /dev/shm | tail -1) -gt 2147483648 ]]
work=$(mktemp -d /dev/shm/kuma-rehearsal.XXXXXXXX)
cid=
cleanup() {
  if [[ -n "$cid" ]]; then docker rm -f "$cid" >/dev/null || return 1; fi
  rm -rf -- "$work"
}
trap cleanup EXIT
restic --no-cache restore "$snapshot" --verify --target "$work" --include /uptime-kuma
data="$work/uptime-kuma"
[[ -d "$data" && ! -L "$data" && -s "$data/db-config.json" ]]
[[ -z $(find "$data" ! -type d ! -type f -print -quit) ]]
printf '%s  %s\n' "$digest" "$data/kuma.db" | sha256sum -c -
chgrp 19002 "$work"
chmod 0710 "$work"
cd "$data"
chown -R 19002:19002 .
chmod 700 .
sql() { setpriv --reuid=19002 --regid=19002 --clear-groups sqlite3 -readonly 'file:kuma.db?immutable=1' "$1"; }
[[ $(sql 'PRAGMA integrity_check') == ok ]]
[[ $(sql "SELECT count(*) FROM status_page WHERE slug='haivita' AND published=1") == 1 ]]
sql "SELECT 'Monitors and heartbeats', (SELECT count(*) FROM monitor), (SELECT count(*) FROM heartbeat)"
cd /
cid=$(docker run -d --network none --log-driver none --cap-drop ALL --security-opt no-new-privileges \
  --user 19002:19002 --mount "type=bind,source=$data,target=/app/data" "$image")
for _ in {1..60}; do
  [[ $(docker inspect -f '{{.State.Running}}' "$cid") == true ]] || break
  if timeout 10 docker exec "$cid" node -e '
    (async () => {
      if (require("./package.json").version !== "2.2.1") process.exit(1);
      for (const path of ["/status/haivita", "/api/status-page/haivita", "/api/status-page/heartbeat/haivita"]) {
        const r = await fetch("http://127.0.0.1:3001" + path);
        if (r.status !== 200) process.exit(1);
        if (path.startsWith("/api/")) await r.json();
      }
    })().catch(() => process.exit(1))' 2>/dev/null; then
    echo "PASS isolated ARM64 Kuma 2.2.1 status page and APIs"
    exit 0
  fi
  sleep 2
done
echo 'Kuma rehearsal failed' >&2
exit 1
