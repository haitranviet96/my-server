#!/usr/bin/env bash
# Owner-run from home. Elevated commands run only on the Ubuntu VPS.
trap 'echo "Kuma handoff failed at line $LINENO" >&2' ERR
set -euo pipefail
exec 8<"$0"
flock -n 8 || exit 1
umask 077
cd "$(dirname "$0")"
src="$HOME/.config/uptime-kuma"
remote=(ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ClearAllForwardings=yes -S none a1arm)
root=/srv/my-server
project="sudo -n docker compose -f $root/kuma-stage/compose.yml"
relay=kuma-status-relay
vps=$("${remote[@]}" 'tailscale ip -4')
export VPS_TAILNET_IP="$vps"
python3 -c 'import ipaddress,sys; sys.exit(ipaddress.ip_address(sys.argv[1]) not in ipaddress.ip_network("100.64.0.0/10"))' "$vps"
docker compose -f compose.yml config --quiet
caddy validate --config Caddyfile --adapter caddyfile
old=$(docker inspect -f '{{.Id}}' uptime-kuma)
[[ $(docker inspect -f '{{.State.Health.Status}}' "$old") == healthy ]]
[[ $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Source}}{{end}}{{end}}' "$old") == "$src" ]]
[[ $(docker exec "$old" node -p 'require("./package.json").version') == 2.2.1 ]]
[[ $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$old") == unless-stopped ]]
[[ -z $(find "$src" ! -type d ! -type f -print -quit) ]]
[[ -z $(docker ps -aq --filter "name=^/${relay}$") ]]
"${remote[@]}" 'sudo -n python3 -' < ../host_check.py >/dev/null
"${remote[@]}" 'sudo -n bash -se' <<'REMOTE'
set -euo pipefail
cd /srv/my-server
test ! -e compose.yml
if [[ -e kuma-stage ]]; then test "$(stat -c %u:%a kuma-stage)" = 0:700 && test ! -L kuma-stage || exit 1; fi
test "$(stat -c '%u:%g:%a' uptime-kuma)" = 19002:19002:700
test -z "$(find uptime-kuma -mindepth 1 -print -quit)"
test -z "$(ss -H -lnt sport = :3001)"
test -z "$(docker ps -aq --filter label=com.docker.compose.project=my-server-vps)"
systemctl is-active --quiet snap.anbox-cloud-appliance.daemon
iptables -C FORWARD -j anbox-forward
iptables -C FORWARD -j ts-forward
docker image inspect louislam/uptime-kuma:2.2.1 >/dev/null
install -d -m 700 kuma-stage
REMOTE
"${remote[@]}" "sudo -n tee $root/kuma-stage/compose.yml >/dev/null" <compose.yml
printf 'VPS_TAILNET_IP=%s\n' "$vps" | "${remote[@]}" "sudo -n tee $root/kuma-stage/.env >/dev/null"
"${remote[@]}" "$project config --quiet"
image=$(docker inspect -f '{{.Image}}' caddy)
created=
stopping=
activating=
probe=
recover() {
  local rc=$?
  trap - EXIT
  set +e
  if [[ -n $probe ]]; then "${remote[@]}" "sudo -n docker rm -f $probe" >/dev/null; fi
  if [[ -n $created ]]; then docker rm -fv "$created" >/dev/null; fi
  if [[ -n $activating ]]; then
    if ! "${remote[@]}" 'sudo -n bash -se' <<'STOP'
set -euo pipefail
cd /srv/my-server/kuma-stage
docker compose stop -t 90 uptime-kuma
active=$(docker ps -q --filter label=com.docker.compose.project=my-server-vps --filter label=com.docker.compose.service=uptime-kuma)
test -z "$active"
STOP
    then
      echo 'Cannot confirm VPS stop. Keep home stopped.' >&2
      exit 1
    fi
  fi
  if [[ -n $stopping ]]; then docker start "$old" >/dev/null || echo 'Check home Kuma manually' >&2; fi
  exit "$rc"
}
trap recover EXIT
trap 'exit 130' INT TERM
# Check the real Docker bridge, tailnet path and restricted home relay before downtime.
candidate=$("${remote[@]}" "$project run -d --no-deps --service-ports --pull never uptime-kuma node -e 'require(\"https\").get(\"https://up.haivita.top/api/status-page/haivita\",res=>{res.resume();if(res.statusCode!==200)process.exit(1);require(\"http\").createServer((q,r)=>r.end(\"kuma-probe\")).listen(3001)})'")
[[ $candidate =~ ^[0-9a-f]{12,64}$ ]]
probe=$candidate
created=$(docker create --name "$relay" --network webserver --restart unless-stopped \
  -e VPS_TAILNET_IP "$image" caddy run --config /etc/caddy/Caddyfile --adapter caddyfile)
docker cp Caddyfile "$created:/etc/caddy/Caddyfile"
docker start "$created" >/dev/null
check_route() {
  local host=$1
  docker exec caddy curl -fsS --max-time 5 "http://$host:3001/api/status-page/haivita"
}
for _ in {1..15}; do
  if [[ $(check_route "$relay" 2>/dev/null) == kuma-probe ]]; then break; fi
  sleep 1
done
[[ $(check_route "$relay") == kuma-probe ]]
[[ $(docker exec caddy curl -s --max-time 5 -o /dev/null -w '%{http_code}' "http://$relay:3001/dashboard") == 404 ]]
"${remote[@]}" "sudo -n docker rm -f $probe" >/dev/null
probe=
echo 'Tailnet status relay passed. Stopping home Kuma.'
stopping=yes
docker stop -t 90 "$old" >/dev/null
[[ $(docker inspect -f '{{.State.ExitCode}}' "$old") != 137 ]]
[[ $(docker inspect -f '{{.State.Running}}' "$old") == false ]]
counts=$(python3 - "$src/kuma.db" <<'PYCODE'
import sqlite3,sys
db=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)
print(*db.execute("SELECT (SELECT count(*) FROM monitor), (SELECT count(*) FROM heartbeat)").fetchone(),sep='|')
PYCODE
)
rsync -rtp --numeric-ids --checksum --chmod=D700,F600 --chown=19002:19002 --owner --group \
  --rsync-path='sudo -n rsync' -e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -S none' \
  "$src/" "a1arm:$root/uptime-kuma/"
(cd "$src"; find . -type f -print0 | sort -z | xargs -0 sha256sum) |
  "${remote[@]}" "sudo -n sh -c 'cd $root/uptime-kuma && sha256sum -c --quiet -'"
copied=$("${remote[@]}" 'sudo -n setpriv --reuid=19002 --regid=19002 --clear-groups bash -se' <<'REMOTE'
cd /srv/my-server/uptime-kuma
test -s db-config.json
test "$(sqlite3 -readonly kuma.db 'PRAGMA integrity_check')" = ok
test "$(sqlite3 -readonly kuma.db "SELECT count(*) FROM status_page WHERE slug='haivita' AND published=1")" = 1
sqlite3 -readonly kuma.db 'SELECT (SELECT count(*) FROM monitor), (SELECT count(*) FROM heartbeat)'
REMOTE
)
[[ $copied == "$counts" ]]
echo "Verified monitor and heartbeat counts $counts"
[[ $(docker inspect -f '{{.State.Running}}' "$old") == false ]]
activating=yes
"${remote[@]}" "$project up -d --pull never --wait --wait-timeout 180 uptime-kuma"
docker network disconnect webserver "$created"
docker network connect --alias uptime-kuma webserver "$created"
check_route uptime-kuma | jq -e '.config.slug == "haivita"' >/dev/null
docker exec caddy curl -fsS --max-time 10 http://uptime-kuma:3001/api/status-page/heartbeat/haivita | jq -e '.heartbeatList | length > 0' >/dev/null
[[ $(docker exec caddy curl -s --max-time 5 -o /dev/null -w '%{http_code}' http://uptime-kuma:3001/dashboard) == 404 ]]
trap - EXIT INT TERM
echo 'PASS VPS Kuma running, home writer stopped, public status relay verified'
