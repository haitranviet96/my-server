#!/usr/bin/env bash
# Compare pinned images and check readiness. No secret files are decrypted.
set -euo pipefail
cd "$(dirname "$0")/../.."
case "${1:-}" in
  immich) containers=(immich_server immich_machine_learning immich_postgres immich_redis) ;;
  vaultwarden) containers=(vaultwarden) ;;
  *) echo 'Expected immich or vaultwarden' >&2; exit 1 ;;
esac

# Resolve only public image references. Paths and credentials are placeholders.
export UPLOAD_LOCATION=/tmp/validation/uploads DB_DATA_LOCATION=/tmp/validation/db
export DB_USERNAME=example DB_PASSWORD=example DB_DATABASE_NAME=example IMMICH_VERSION=release
images=$(docker compose --env-file /dev/null -f "services/$1/compose.yml" config \
  --no-env-resolution --format json | jq -ce '[.services[] | {container_name, image}]')
for container in "${containers[@]}"; do
  pin=$(jq -er --arg c "$container" '.[] | select(.container_name == $c) | .image' <<< "$images")
  [[ $pin =~ @sha256:[a-f0-9]{64}$ ]]
  expected=$(docker image inspect --format '{{.Id}}' "$pin")
  status=$(docker inspect --type container --format '{{.Image}} {{.State.Status}} {{.State.Health.Status}}' "$container")
  [[ $status == "$expected running healthy" ]] || { echo "Check $container image or health" >&2; exit 1; }
  echo "$container healthy with expected image"
done

if [[ $1 == immich ]]; then
  docker exec immich_server sh -ec '
    for dir in /data/library /data/upload /data/profile /data/backups /data/encoded-video /data/thumbs; do
      test -r "$dir/.immich" && test -w "$dir" || exit 1
    done
    test -r /home/user/pictures && test -r /dev/dri/renderD128'
  docker exec caddy curl -fsS --max-time 5 http://immich_server:2283/api/server/ping |
    jq -e '.res == "pong"' >/dev/null
else
  docker exec vaultwarden sh -ec 'test -s /data/db.sqlite3 && test -s /data/rsa_key.pem'
  code=$(docker exec caddy curl -sS --max-time 5 -o /dev/null -w '%{http_code}' http://vaultwarden:80/alive)
  [[ $code == 200 ]]
fi
echo "$1 storage and internal route checks passed"
