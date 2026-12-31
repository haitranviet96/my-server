#!/usr/bin/env bash
set -euo pipefail
name=vps-home-gateway
address=100.109.243.34
id=$(docker ps -aq --no-trunc --filter "name=^/${name}$")
[[ -n $id ]] || exit 0
state=$(docker inspect --format '{{.State.Status}} {{.State.Error}}' "$id")
case "$state" in
  "exited "*"failed to bind host port $address:9080/tcp: cannot assign requested address"*) ;;
  *) exit 0 ;;
esac
binding=$(docker inspect --format '{{json .HostConfig.PortBindings}}' "$id")
if [[ $binding != '{"9080/tcp":[{"HostIp":"100.109.243.34","HostPort":"9080"}]}' ]]; then
  echo "Unexpected gateway port binding. Leaving the container stopped." >&2
  exit 0
fi
if ! ip -4 -o addr show dev tailscale0 | grep -Fq " inet $address/"; then
  echo "Waiting for the home Tailscale address" >&2
  exit 1
fi
docker start "$id"
