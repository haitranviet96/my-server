#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
case "${1:-}" in
  flaresolverr|glances) service=$1 ;;
  *) echo "Expected flaresolverr or glances" >&2; exit 1 ;;
esac

# Both projects also contain unrelated containers. Only recreate the named helper.
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git show "HEAD:services/$service/compose.yml" > "$work/compose.yml"
compose=(docker compose --env-file /dev/null -f "$work/compose.yml")
export COMPOSE_IGNORE_ORPHANS=true
config=$("${compose[@]}" config --format json)
jq -e --arg name "$service" '
  (.services | keys) == [$name] and
  .services[$name].container_name == $name and
  (.services[$name].image | test("@sha256:[0-9a-f]{64}$"))
' <<< "$config" >/dev/null
project=$(jq -r .name <<< "$config")
if [[ $service == flaresolverr ]]; then
  docker network inspect multimedia >/dev/null
else
  # The runner has ProtectHome enabled. Docker owns the host mount namespace.
  docker inspect --type container --format '{{json .Mounts}}' glances |
    jq -e 'any(.[]; .Source == "/mnt/data" and .Destination == "/Data" and .RW == false)
      and any(.[]; .Source == "/home/haitv/.config/glances/glances.conf" and .Destination == "/etc/glances/glances.conf")' >/dev/null
fi

# Preserve the live image before changing this already managed container.
previous=$(docker inspect --type container --format '{{.Image}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}' "$service")
read -r image current_project current_service <<< "$previous"
[[ -n $image && $current_project == "$project" && $current_service == "$service" ]]
rollback="my-server-rollback/$service:previous"
docker image tag "$image" "$rollback"
echo "Deploying $service"
if ! "${compose[@]}" up -d --no-deps --wait --wait-timeout 180 "$service"; then
  echo "Deployment failed. Retrying $service with its previous image." >&2
  jq -n --arg name "$service" --arg image "$rollback" \
    '{services: {($name): {image: $image, pull_policy: "never"}}}' > "$work/rollback.json"
  "${compose[@]}" -f "$work/rollback.json" up -d --no-deps --wait --wait-timeout 90 "$service"
  exit 1
fi
