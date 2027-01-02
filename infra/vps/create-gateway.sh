#!/usr/bin/env bash
# Owner-run on the home host. Never replace an existing gateway.
set -euo pipefail
cd "$(dirname "$0")"
home=100.109.243.34
vps=100.65.7.33
[[ $(tailscale ip -4) == "$home" ]] || { echo "Review home Tailscale address" >&2; exit 1; }
image=$(docker inspect --type container -f '{{.Image}}' caddy)
docker exec -i -e "VPS_TAILNET_IP=$vps" caddy caddy validate --adapter caddyfile --config - < home-gateway.Caddyfile

gateway=$(docker create --name vps-home-gateway --restart unless-stopped --network multimedia \
  -p "$home:9080:9080" -e "VPS_TAILNET_IP=$vps" "$image" \
  caddy run --config /etc/caddy/Caddyfile --adapter caddyfile)
trap 'docker rm -fv "$gateway" >/dev/null' EXIT
docker network connect tools "$gateway"
docker network connect webserver "$gateway"
docker cp home-gateway.Caddyfile "$gateway:/etc/caddy/Caddyfile"
docker start "$gateway" >/dev/null
[[ $(docker port "$gateway" 9080/tcp) == "$home:9080" ]]
trap - EXIT
echo "Gateway started. Verify the routes from the VPS."
