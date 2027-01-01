#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# Syntax checks only. These values do not reach the VPS.
export VPS_INGRESS_IP=192.0.2.10 HOME_TAILNET_IP=100.64.0.1 VPS_TAILNET_IP=100.64.0.2
export VAULTWARDEN_VERSION=1.37.5 KUMA_VERSION=2.2.1 VAULTWARDEN_ENV_FILE=/dev/null
docker compose --env-file /dev/null -f images/compose.yml config --quiet
docker compose -f compose.yml config --format json | python3 -B check_bindings.py
VPS_INGRESS_IPV6=2001:db8::20 docker compose -f compose.yml -f compose.ipv6.yml config --format json |
  python3 -B check_bindings.py --dual-stack
if env -u VPS_INGRESS_IPV6 docker compose --env-file /dev/null -f compose.yml -f compose.ipv6.yml config --quiet 2>/dev/null; then
  echo "Missing IPv6 address accepted" >&2
  exit 1
fi
if env -u VPS_INGRESS_IP docker compose --env-file /dev/null -f compose.yml config --quiet 2>/dev/null; then
  echo "Refusing an implicit wildcard Caddy binding" >&2
  exit 1
fi
caddy validate --config caddy/Caddyfile --adapter caddyfile
python3 -c 'import ast, pathlib; ast.parse(pathlib.Path("preflight.py").read_text())'
bash -n backup/backup.sh
bash -n backup/probe.sh
bash -n backup/kuma-snapshot.sh
bash -n backup/kuma-rehearse.sh
bash -n backup/vault-rehearse.sh
bash -n backup/vault-arm.sh
bash -n kuma/handoff.sh
bash -n kuma/routes.sh
bash -n cutover.sh
bash -n enable-ipv6.sh
bash -n verify-live.sh
bash -n repair-live.sh
ansible-playbook -i inventory.yml repair.yml --syntax-check
caddy validate --config home-gateway.Caddyfile --adapter caddyfile
docker compose -f kuma/compose.yml config --quiet
caddy validate --config kuma/Caddyfile --adapter caddyfile
ansible-playbook -i inventory.yml playbook.yml --syntax-check
