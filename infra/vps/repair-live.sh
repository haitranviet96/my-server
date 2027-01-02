#!/usr/bin/env bash
# Owner-run only after activation. No application copy, DNS edits or writer changes.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
exec 8<infra/vps/repair-live.sh
flock -n 8 || exit 1
log=$(mktemp -d "$HOME/.local/state/vps-repair.XXXXXXXX")
echo "Private receipts in $log"
play=(uvx --offline --from ansible-core==2.21.7 ansible-playbook -i infra/vps/inventory.yml infra/vps/repair.yml --limit a1arm)
"${play[@]}" --tags backup
bash infra/vps/verify-live.sh "$log"
gateway=vps-home-gateway
home=$(tailscale ip -4)
[[ $(docker inspect -f '{{.State.Running}}' "$gateway") == true ]]
[[ $(docker port "$gateway" 9080/tcp) == "$home:9080" ]]
docker cp "$gateway:/etc/caddy/Caddyfile" "$log/previous.Caddyfile"
docker exec -i "$gateway" caddy validate --adapter caddyfile --config - < infra/vps/home-gateway.Caddyfile
rollback() {
  trap - EXIT
  echo 'Restoring previous home gateway configuration.' >&2
  docker cp "$log/previous.Caddyfile" "$gateway:/etc/caddy/Caddyfile"
  docker restart "$gateway" >/dev/null
}
trap rollback EXIT
docker cp infra/vps/home-gateway.Caddyfile "$gateway:/etc/caddy/Caddyfile"
docker restart "$gateway" >/dev/null
"${play[@]}" --tags routes -e "home_tailnet_ip=$home"
trap - EXIT
echo 'PASS backup restore and eight-host proxy configuration. DNS is unchanged.'
