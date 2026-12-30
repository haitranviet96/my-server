#!/usr/bin/env bash
# Owner-run from the NixOS checkout. Never changes DNS or the host network.
set -euo pipefail
cd "$(dirname "$0")"
remote=(ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ClearAllForwardings=yes -S none a1arm)
addr=$(python3 -c 'import ipaddress,sys
ip=ipaddress.IPv6Address(sys.argv[1])
if not ip.is_global or ip.is_multicast or ip.scope_id: sys.exit("Expected a public unicast address")
print(ip)' "${1:?Pass the IPv6 assigned to enp0s6}")
"${remote[@]}" 'sudo -n python3 -' <host_check.py >/dev/null
template=$(base64 -w0 compose.ipv6.yml)
"${remote[@]}" "sudo -n bash -se -- $addr $template" <<'REMOTE'
set -euo pipefail
umask 077
cd /srv/my-server
addr=$1
ip -j -6 addr show dev enp0s6 scope global | jq -e --arg a "$addr" '
  any(.[].addr_info[]; .local == $a and (.temporary or .tentative or .deprecated or .dadfailed | not))' >/dev/null
ip -6 route show default dev enp0s6 | grep '^default '
for name in compose.override.yml compose.override.yaml docker-compose.override.yml docker-compose.override.yaml; do
  if [[ -e $name || -L $name ]]; then echo "Existing $name, refusing to overwrite" >&2; exit 1; fi
done
stage=$(mktemp .ipv6.XXXXXXXX)
trap 'rm -f -- "$stage"' EXIT
printf '%s' "$2" | base64 -d | sed "s|\$[{]VPS_INGRESS_IPV6:?.*[}]|$addr|g" > "$stage"
docker compose -f compose.yml -f "$stage" config --quiet
current=$(docker compose ps -q caddy)
test -n "$current"
test "$(docker inspect -f '{{.Image}}' "$current")" = "$(docker image inspect -f '{{.Id}}' caddy:2-alpine)"
ip4=$(ip -j -4 addr show dev enp0s6 scope global | jq -er '.[0].addr_info[0].local')
check_ports() {
  docker compose config --format json | jq -e --arg a "$addr" --arg b "$ip4" '
    [.services.caddy.ports[]|[.host_ip,.published,.protocol]]|sort ==
    ([$a,$b] | map(. as $ip | [[$ip,"80","tcp"],[$ip,"443","tcp"],[$ip,"443","udp"]])|add|sort)' >/dev/null
}
rollback() {
  trap - EXIT
  echo 'Restoring original IPv4 Caddy bindings' >&2
  rm -f compose.override.yml
  docker compose up -d --pull never --no-deps caddy </dev/null
}
mv "$stage" compose.override.yml
trap rollback EXIT
check_ports
docker compose up -d --pull never --no-deps caddy </dev/null
for target in "$ip4" "[$addr]"; do
  curl --noproxy '*' --retry 5 --retry-delay 2 --retry-all-errors --max-time 6 -fsS \
    --resolve "vault.haivita.top:443:$target" https://vault.haivita.top/alive -o /dev/null
done
systemctl is-active snap.anbox-cloud-appliance.daemon
trap - EXIT
echo 'VPS dual-stack Caddy health passed'
REMOTE
for route in vault/alive up/status/haivita image/api/server/ping jellyfin/health seerr/api/v1/settings/public frigate/ home/; do
  host=${route%%/*}.haivita.top
  code=$(curl --noproxy '*' --max-time 10 -6 -sS --resolve "$host:443:[$addr]" \
    -o /dev/null -w '%{http_code}' "https://$host/${route#*/}")
  echo "$host IPv6 $code"
  [[ $code == 200 ]]
done
echo 'All seven HTTPS checks passed via IPv6. DNS unchanged.'
