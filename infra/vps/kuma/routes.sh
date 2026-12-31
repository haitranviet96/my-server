#!/usr/bin/env bash
# Owner-run from NixOS. Recreate only Kuma and preserve all monitor history.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
log=$(mktemp "$HOME/.local/state/kuma-routes.XXXXXXXX")
echo "Private receipt: $log"
home=$(tailscale ip -4)
[[ $home == 100.109.243.34 ]] || { echo "Review changed home IP" >&2; exit 1; }
payload=$(base64 -w0 compose.yml)
ssh -T -S none -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ClearAllForwardings=yes a1arm \
  "sudo -n bash -se -- $payload $home" <<'REMOTE' | tee "$log"
set -euo pipefail
umask 077
cd /srv/my-server
exec 9>.kuma-routes.lock
flock -n 9
stage=$(mktemp .kuma-compose.XXXXXXXX)
trap 'rm -f "$stage"' EXIT
printf %s "$1" | base64 -d > "$stage"
test -f compose.override.yml
grep -Fxq "HOME_TAILNET_IP=$2" .env
test -f uptime-kuma/kuma.db
cid=$(docker compose ps -q uptime-kuma)
test -n "$cid"
test "$(docker inspect -f '{{.Image}}' "$cid")" = "$(docker image inspect -f '{{.Id}}' louislam/uptime-kuma:2.2.1)"
# Compare rendered configurations without printing credentials or modifying the IPv6 override.
python3 - "$stage" "$2" <<'PY'
import json, sqlite3, subprocess, sys
from urllib.parse import urlsplit
def config(path):
    return json.loads(subprocess.check_output(["docker","compose","-f",path,"-f","compose.override.yml","config","--format","json"]))
old, new = config("compose.yml"), config(sys.argv[1])
names = "file radarr sonarr bazarr prowlarr qbit glances speed disk mon portainer".split()
db = sqlite3.connect("file:uptime-kuma/kuma.db?mode=ro", uri=True)
query = """
    SELECT m.id, m.url, h.status, h.msg FROM monitor m
    LEFT JOIN heartbeat h ON h.id=(SELECT max(id) FROM heartbeat WHERE monitor_id=m.id)
    WHERE m.active=1 AND m.type='http'
"""
targets = {n+".haivita.top" for n in names}
seen = set()
for mid, url, status, msg in db.execute(query):
    parsed = urlsplit(url)
    if parsed.hostname not in targets:
        continue
    if parsed.scheme != "https" or parsed.port not in (None, 443):
        sys.exit(f"Review private monitor {mid} before deployment")
    seen.add(parsed.hostname)
    reason = next((v for v in ("404","401","certificate","timeout","ECONNREFUSED","ENOTFOUND")
                   if v.lower() in (msg or "").lower()), "other")
    print("Before", mid, parsed.hostname, "OK" if status == 1 else reason)
db.close()
if targets != seen:
    sys.exit("Review changed private monitor inventory. No changes applied.")
def mappings(service):
    entries = service.pop("extra_hosts", [])
    if isinstance(entries, dict):
        return entries
    return dict(entry.replace("=", ":", 1).split(":", 1) for entry in entries)
before = mappings(old["services"]["uptime-kuma"])
after = mappings(new["services"]["uptime-kuma"])
if old != new or (before and before != after) or after != {n+".haivita.top":sys.argv[2] for n in names}:
    sys.exit("Unexpected Compose drift or private mapping. No changes applied.")
PY
backup=$(mktemp .pre-kuma-routes.XXXXXXXX)
cp -p compose.yml "$backup"
echo "Rollback copy: /srv/my-server/$backup"
up() {
  docker compose up -d --no-deps --pull never --wait --wait-timeout 120 uptime-kuma </dev/null
}
rollback() {
  trap - EXIT
  echo 'Restoring Compose and Kuma' >&2
  cp -p "$backup" compose.yml
  up
}
chmod --reference=compose.yml "$stage"
trap 'rm -f "$stage"; rollback' EXIT
mv "$stage" compose.yml
up
docker compose exec -T uptime-kuma node - "$2" <<'JS'
const dns = require("node:dns").promises;
(async () => {
  for (const n of "file radarr sonarr bazarr prowlarr qbit glances speed disk mon portainer".split(" ")) {
    const {address} = await dns.lookup(n+".haivita.top", 4);
    if (address !== process.argv[2]) throw Error("Unexpected route for " + n);
  }
  for (const n of "vault up image jellyfin seerr home frigate".split(" ")) {
    const {address} = await dns.lookup(n+".haivita.top", 4);
    if (address !== "168.138.187.20") throw Error("Unexpected public route for " + n);
  }
  console.log("PASS 11 private and 7 public hostnames inside Kuma");
})().catch(e => {console.error(e.message); process.exit(1);});
JS
trap - EXIT
echo "Waiting for a new monitor cycle"
sleep 75
sqlite3 -readonly uptime-kuma/kuma.db <<'SQL'
.headers on
SELECT m.id, h.status, round((julianday('now')-julianday(h.time))*86400) AS age_seconds
FROM monitor m LEFT JOIN heartbeat h ON h.id=(SELECT max(id) FROM heartbeat WHERE monitor_id=m.id)
WHERE m.active=1 ORDER BY m.id;
SQL
REMOTE
