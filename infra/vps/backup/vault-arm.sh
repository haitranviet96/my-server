#!/usr/bin/env bash
# Executed by the owner over SSH. stdin carries only the backup and signing key.
set -euo pipefail
umask 077
[[ $EUID == 0 && $(uname -m) == aarch64 ]]
[[ $(findmnt -T /dev/shm -nro FSTYPE) == tmpfs ]]
work=$(mktemp -d /dev/shm/vault-rehearsal.XXXXXXXX)
cid=
# shellcheck disable=SC2329 # Called by the EXIT trap.
cleanup() {
  if [[ -n "$cid" ]]; then docker rm -fv "$cid" >/dev/null || return 1; fi
  rm -rf -- "$work"
  echo "Temporary vault data removed"
}
trap 'cleanup' EXIT
trap 'exit 130' HUP INT TERM
cd "$work"
chown 19001:19001 .
app=(setpriv --reuid=19001 --regid=19001 --clear-groups)
"${app[@]}" tar --no-same-owner --no-same-permissions -xf - db.sqlite3.backup rsa_key.pem
for f in db.sqlite3.backup rsa_key.pem; do [[ -s $f && -f $f && ! -L $f ]]; done
mv db.sqlite3.backup db.sqlite3
chmod 600 db.sqlite3 rsa_key.pem
[[ $("${app[@]}" sqlite3 -readonly 'file:db.sqlite3?immutable=1' 'PRAGMA integrity_check; PRAGMA foreign_key_check;') == ok ]]
image=vaultwarden/server:1.37.5
docker pull --quiet "$image" </dev/null
image=$(docker image inspect -f '{{.Id}}' "$image")
[[ $(docker image inspect -f '{{.Architecture}}' "$image") == arm64 ]]
cid=$(docker run -d --network none --cap-drop ALL --security-opt no-new-privileges \
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=16m --log-driver none --user 19001:19001 \
  --mount "type=bind,src=$work,dst=/data" -e SIGNUPS_ALLOWED=false -e INVITATIONS_ALLOWED=false -e PUSH_ENABLED=false \
  -e DISABLE_ICON_DOWNLOAD=true -e DOMAIN=https://vault.haivita.top \
  -e ROCKET_ADDRESS=127.0.0.1 -e ROCKET_PORT=18080 "$image" /usr/bin/timeout 180 /start.sh)
for _ in {1..45}; do
  [[ $(docker inspect -f '{{.State.Running}}' "$cid") == true ]] || break
  if docker exec "$cid" curl -fs --max-time 3 -o /dev/null http://127.0.0.1:18080/alive; then
    docker exec "$cid" curl -fs --max-time 3 http://127.0.0.1:18080/api/config |
      jq -e '.environment.vault == "https://vault.haivita.top" and .settings.disableUserRegistration == true' >/dev/null
    echo 'PASS isolated ARM64 Vaultwarden health, domain and disabled signups'
    exit 0
  fi
  sleep 1
done
echo 'Offline vault startup failed' >&2
exit 1
