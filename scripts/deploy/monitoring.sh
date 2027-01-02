#!/usr/bin/env bash
# Preserve the existing image and bind mounts for each stateful home service.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
service=${1:-}
case "$service" in
  filebrowser) port=8080 ;;
  scrutiny) port=8080 ;;
  speedtest-tracker) port=80 ;;
  *) echo "Unknown monitoring service" >&2; exit 1 ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
dir="$work/$service"
mkdir "$dir"
git show "HEAD:services/$service/compose.yml" > "$dir/compose.yml"
git show HEAD:services/docker.env > "$work/docker.env"
if [[ $service == speedtest-tracker ]]; then
  test -n "${SOPS_AGE_KEY:-}" || { echo 'Missing SOPS age identity' >&2; exit 1; }
  git show "HEAD:services/$service/config.env" > "$work/config.env"
  sops --decrypt "$work/config.env" > "$dir/config.env"
  test -s "$dir/config.env"
fi
unset SOPS_AGE_KEY
compose=(docker compose --env-file /dev/null -f "$dir/compose.yml")
export COMPOSE_IGNORE_ORPHANS=true
# Resolve ./config.yaml against the persistent home checkout.
recreate=()
if [[ $service == filebrowser ]]; then
  # Compose hashes exclude bind-mounted file contents.
  recreate=(--force-recreate)
  compose+=(--project-directory /home/haitv/my-server/services/filebrowser)
fi
# Do not write environment values to the log or pass them as command arguments.
"${compose[@]}" config --format json | jq -e --arg s "$service" '
  select((.services | keys) == [$s] and .services[$s].container_name == $s)
  | {project: .name, image: .services[$s].image,
     mounts: [.services[$s].volumes[] | [.source, .target, (.read_only != true)]] | sort}
' > "$work/expected.json"
docker inspect --type container "$service" | jq -e --slurpfile expected "$work/expected.json" --arg s "$service" '
  .[0] | select(.Config.Labels["com.docker.compose.project"] == $expected[0].project
    and .Config.Labels["com.docker.compose.service"] == $s
    and .State.Running and ([.Mounts[] | [.Source, .Destination, .RW]] | sort) == $expected[0].mounts)
  | {image: .Image, hash: .Config.Labels["com.docker.compose.config-hash"]}
' > "$work/live.json" || { echo "Check $service identity, mounts and running state" >&2; exit 1; }
image=$(jq -r .image "$work/live.json")
pin=$(jq -r .image "$work/expected.json")
local_id=$(docker image inspect --format '{{.Id}}' "$pin")
[[ $image == "$local_id" ]] || { echo "Image drift for $service" >&2; exit 1; }
docker network inspect "$(jq -r .project "$work/expected.json")" >/dev/null
docker exec caddy curl -fs --max-time 5 -o /dev/null "http://$service:$port/" ||
  { echo "$service failed the pre-deployment HTTP check" >&2; exit 1; }
actual=$(jq -r .hash "$work/live.json")
hash=$(bash scripts/deploy/config-hash.sh "$service" "$actual" "$pin" "${compose[@]}")
if [[ ${#recreate[@]} == 0 && $hash == "$service $actual" ]]; then
  echo "$service already matches"
else
  echo "Updating $service with the existing image"
  "${compose[@]}" up -d --no-deps --pull never --no-build --wait --wait-timeout 180 "${recreate[@]}" "$service"
fi
if [[ $service == filebrowser ]]; then
  docker exec -i filebrowser cmp -s - /home/filebrowser/config.yaml < services/filebrowser/config.yaml ||
    { echo "Update services/filebrowser/config.yaml in the home checkout" >&2; exit 1; }
fi
[[ $(docker inspect --type container --format '{{.Image}}' "$service") == "$image" ]]
for _ in {1..20}; do
  if docker exec caddy curl -fs --max-time 3 -o /dev/null "http://$service:$port/"; then
    echo "$service responded from the Caddy network"
    exit 0
  fi
  sleep 3
done
echo "No successful response from $service" >&2
exit 1
