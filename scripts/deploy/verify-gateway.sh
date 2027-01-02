#!/usr/bin/env bash
# Check the running gateway without rebuilding, restarting or reloading Caddy.
set -euo pipefail
cd "$(dirname "$0")/../.."
seerr=(docker compose --env-file /dev/null -f services/seerr/compose.yml)
expected=$("${seerr[@]}" config --hash seerr)
actual=$(docker inspect --type container --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' seerr)
pin=$("${seerr[@]}" config --images)
if [[ $expected != "seerr $actual" ]]; then
  # A matching initial digest pin deliberately leaves the tag-only container running.
  tag=${pin%@*}
  baseline=$(jq -er --arg tag "$tag" '.[$tag]' scripts/updates/baselines.json)
  [[ $pin == "$tag@$baseline" ]] || { echo "Seerr configuration drift" >&2; exit 1; }
  expected=$(printf 'services:\n  seerr:\n    image: %s\n' "$tag" |
    "${seerr[@]}" -f - config --hash seerr)
fi
[[ $expected == "seerr $actual" ]] || { echo "Seerr configuration drift" >&2; exit 1; }
image=$(docker image inspect --format '{{.Id}}' "$pin")
state=$(docker inspect --type container --format '{{.Image}} {{.State.Health.Status}}' seerr)
[[ $state == "$image healthy" ]] || { echo "Check Seerr image and health" >&2; exit 1; }

# Compare the file without reading interpolated credentials into the job log.
actual=$(docker exec caddy cat /etc/caddy/Caddyfile | git hash-object --stdin)
[[ $actual == "$(git rev-parse HEAD:services/caddy/Caddyfile)" ]] ||
  { echo "Live Caddyfile differs from the committed file" >&2; exit 1; }
docker exec caddy caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 ||
  { echo "Caddy validation failed. Inspect locally." >&2; exit 1; }
docker inspect --type container --format '{{json .HostConfig.PortBindings}}' caddy |
  jq -e '(.["9080/tcp"] // []) | length == 0' >/dev/null ||
  { echo "Review unexpected publication of the tailnet listener" >&2; exit 1; }

check_route() {
  local host=$1 path=$2 expected=$3 code
  code=$(curl -q --noproxy '*' --resolve "$host:443:127.0.0.1" --max-time 8 \
    -sS -o /dev/null -w '%{http_code}' "https://$host$path")
  echo "$host $code"
  [[ $code == "$expected" ]]
}
check_route seerr.haivita.top /api/v1/settings/public 200
check_route image.haivita.top /api/server/ping 200
check_route jellyfin.haivita.top /health 200
check_route vault.haivita.top /alive 404
check_route haivita.top / 404
check_route unlisted.haivita.top / 404

# The dedicated gateway accepts traffic only from VPS Caddy.
gateway=vps-home-gateway
actual=$(docker exec "$gateway" cat /etc/caddy/Caddyfile | git hash-object --stdin)
[[ $actual == "$(git rev-parse HEAD:infra/vps/home-gateway.Caddyfile)" ]] ||
  { echo "Live gateway configuration differs from the committed file" >&2; exit 1; }
docker inspect --type container --format '{{json .HostConfig.PortBindings}}' "$gateway" |
  jq -e '. == {"9080/tcp":[{"HostIp":"100.109.243.34","HostPort":"9080"}]}' >/dev/null ||
  { echo "Unexpected gateway port binding" >&2; exit 1; }
docker exec "$gateway" sh -c 'test "$VPS_TAILNET_IP" = 100.65.7.33'
code=$(curl -q --noproxy '*' --max-time 8 -sS -o /dev/null -w '%{http_code}' \
  -H 'Host: image.haivita.top' http://100.109.243.34:9080/api/server/ping)
[[ $code == 404 ]] || { echo "Expected gateway to reject home request, got $code" >&2; exit 1; }
