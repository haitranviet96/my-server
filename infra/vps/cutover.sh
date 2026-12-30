#!/usr/bin/env bash
# Owner-run on NixOS. DNS and provider rules remain with the operator.
set -euo pipefail
umask 077
exec 8<"$0"
flock -n 8 || exit 1
cd "$(dirname "$0")/../.."
mode=${1:---check}
[[ $mode == --check || $mode == --live ]] || exit 2
src="$HOME/.config/vaultwarden"
remote=(ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ClearAllForwardings=yes -o ConnectTimeout=10 -S none a1arm)
work=$(mktemp -d /dev/shm/vps-cutover.XXXXXXXX)
stage=preflight
gateway=
cleanup() {
  local rc=$?
  trap - EXIT
  set +e
  rm -rf -- "$work"
  if ((rc != 0)); then
    echo "Cutover failed during $stage" >&2
    if [[ $stage == activation ]]; then
      echo 'VPS may have accepted writes. Leave home stopped and verify the VPS before recovery.' >&2
    else
      if [[ $stage == transfer ]]; then docker start "$old" >/dev/null || echo 'Inspect home vault' >&2; fi
      if [[ -n $gateway ]]; then docker rm -fv "$gateway" >/dev/null; fi
    fi
  fi
  exit "$rc"
}
trap 'cleanup' EXIT
trap 'echo "Cutover check failed at line $LINENO" >&2' ERR
trap 'exit 130' INT TERM HUP
old=$(docker inspect -f '{{.Id}}' vaultwarden)
[[ $(docker inspect -f '{{.State.Health.Status}}' "$old") == healthy ]]
[[ $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$old") == unless-stopped ]]
[[ $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$old") == "$src" ]]
[[ $(docker inspect -f '{{.State.Running}}' uptime-kuma) == false ]]
docker exec "$old" /vaultwarden --version | grep -Fx 'Vaultwarden 1.37.5'
[[ $(realpath -e "$src") == "$src" && -s "$src/rsa_key.pem" && -s "$src/db.sqlite3" ]]
[[ -z $(find "$src" ! -type d ! -type f -print -quit) ]]
export HOME_TAILNET_IP VPS_TAILNET_IP VAULTWARDEN_VERSION=1.37.5 KUMA_VERSION=2.2.1
HOME_TAILNET_IP=$(tailscale ip -4)
VPS_TAILNET_IP=$("${remote[@]}" 'tailscale ip -4')
export VAULTWARDEN_ENV_FILE="$work/vaultwarden.env"
sops decrypt services/vaultwarden/config.env > "$VAULTWARDEN_ENV_FILE"
VPS_INGRESS_IP=192.0.2.1 python3 - "$src" <<'PY'
import ipaddress, json, os, pathlib, subprocess, sys
ips = {os.environ[k] for k in ("HOME_TAILNET_IP","VPS_TAILNET_IP")}
if len(ips) != 2 or not all(ipaddress.ip_address(x) in ipaddress.ip_network("100.64.0.0/10") for x in ips):
    sys.exit("Invalid tailnet addresses")
cfg = json.loads((pathlib.Path(sys.argv[1])/"config.json").read_text())
if cfg.get("domain") != "https://vault.haivita.top" or cfg.get("signups_allowed") is not False or cfg.get("signups_domains_whitelist"):
    sys.exit("Review saved vault domain and registration")
def read(*args):
    return json.loads(subprocess.check_output(args,stderr=subprocess.DEVNULL))
target = read("docker","compose","-f","infra/vps/compose.yml","config","--format","json")["services"]["vaultwarden"]["environment"]
live = dict(v.split("=",1) for v in read("docker","inspect","-f","{{json .Config.Env}}","vaultwarden"))
if not target.get("ADMIN_TOKEN") or any(v.replace("$$","$") != live.get(k) for k,v in target.items()):
    sys.exit("Encrypted vault configuration differs from production")
PY
caddy validate --adapter caddyfile --config infra/vps/home-gateway.Caddyfile
play=(uvx --offline --from ansible-core==2.21.7 ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml --limit a1arm)
"${play[@]}" --syntax-check
if [[ $mode == --check ]]; then echo 'PASS read-only preflight'; exit 0; fi
log=$(mktemp -d "$HOME/.local/state/vps-cutover.XXXXXXXX")
echo "Private receipts: $log"
for host in vault up image jellyfin seerr; do
  for type in A AAAA CNAME; do dig +noall +answer "$host.haivita.top" "$type"; done
done > "$log/dns-before"
"${remote[@]}" 'sudo -n python3 -' <infra/vps/host_check.py >/dev/null
"${remote[@]}" 'sudo -n bash -se' <<'REMOTE'
set -euo pipefail
cd /srv/my-server
test ! -e compose.yml
test ! -e /etc/my-server/vaultwarden.env
test "$(stat -c '%u:%g:%a' vaultwarden)" = 19001:19001:700
test -z "$(find vaultwarden -mindepth 1 -print -quit)"
test -z "$(docker ps -aq --filter label=com.docker.compose.project=my-server-vps --filter label=com.docker.compose.service=vaultwarden)"
test "$(docker inspect -f '{{.State.Health.Status}}' my-server-vps-uptime-kuma-1)" = healthy
docker image inspect vaultwarden/server:1.37.5 >/dev/null
docker pull --quiet caddy:2-alpine
systemctl is-active --quiet snap.anbox-cloud-appliance.daemon
iptables -C FORWARD -j anbox-forward
iptables -C FORWARD -j ts-forward
export RESTIC_PASSWORD_FILE=/etc/my-server-backup/restic-password
export RESTIC_REPOSITORY_FILE=/etc/my-server-backup/repository
export RCLONE_CONFIG=/etc/my-server-backup/rclone.conf
restic snapshots --json --tag vps-recovery-test | jq -e 'length > 0' >/dev/null
REMOTE
gateway=$(docker create --name vps-home-gateway --restart unless-stopped --network multimedia \
  -p "$HOME_TAILNET_IP:9080:9080" -e VPS_TAILNET_IP "$(docker inspect -f '{{.Image}}' caddy)" \
  caddy run --config /etc/caddy/Caddyfile --adapter caddyfile)
docker network connect tools "$gateway"
docker network connect webserver "$gateway"
docker cp infra/vps/home-gateway.Caddyfile "$gateway:/etc/caddy/Caddyfile"
docker start "$gateway" >/dev/null
"${remote[@]}" "bash -se -- $HOME_TAILNET_IP" <<'REMOTE'
set -euo pipefail
check() {
  code=$(curl --noproxy '*' --retry 3 --retry-connrefused --max-time 10 -sS -o /dev/null -w '%{http_code}' -H "Host: $1.haivita.top" "$base$2")
  echo "$1 $code"
  [[ $code == "$3" ]]
}
base=http://$1:9080
check image /api/server/ping 200
check jellyfin /health 200
check seerr /api/v1/settings/public 200
check vault /alive 404
check unknown / 404
REMOTE
echo 'Gateway verified. Stopping home Vaultwarden.'
stage=transfer
docker stop -t 90 "$old" >/dev/null
[[ $(docker inspect -f '{{.State.ExitCode}}' "$old") != 137 ]]
[[ $(docker inspect -f '{{.State.Running}}' "$old") == false ]]
rsync -rtp --numeric-ids --checksum --chmod=D700,F600 --chown=19001:19001 --owner --group \
  --exclude='/db.sqlite3.backup' --exclude='/.backup.*' --exclude='/db.sqlite3-shm' \
  --rsync-path='sudo -n rsync' -e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -S none' \
  "$src/" a1arm:/srv/my-server/vaultwarden/
(cd "$src"; find . -type f ! -path './db.sqlite3.backup' ! -path './db.sqlite3-shm' ! -path './.backup.*/*' -print0 | sort -z | xargs -0 sha256sum) |
  "${remote[@]}" "sudo -n sh -c 'cd /srv/my-server/vaultwarden && sha256sum -c --quiet -'"
"${remote[@]}" "sudo -n bash -c 'umask 077; set -C; cat > /etc/my-server/vaultwarden.env'" < "$VAULTWARDEN_ENV_FILE"
"${remote[@]}" "sudo -n python3 - $HOME_TAILNET_IP $VPS_TAILNET_IP" <infra/vps/preflight.py
[[ $(docker inspect -f '{{.State.Running}}' "$old") == false ]]
stage=activation
echo 'Transfer verified. Activating VPS stack and scheduled backups.'
"${play[@]}" -e vps_activate=true -e vps_backup_enabled=true -e "home_tailnet_ip=$HOME_TAILNET_IP" \
  -e "vaultwarden_version=$VAULTWARDEN_VERSION" -e "kuma_version=$KUMA_VERSION"
"${remote[@]}" 'sudo -n bash -se' <<'REMOTE' |tee "$log/vps-health"
set -euo pipefail
cd /srv/my-server
docker compose exec -T vaultwarden curl -fsS http://127.0.0.1:80/api/config |
  jq -e '.environment.vault=="https://vault.haivita.top" and .settings.disableUserRegistration == true' >/dev/null
docker compose ps --format '{{.Service}} {{.Status}}'
systemctl is-active snap.anbox-cloud-appliance.daemon
systemctl is-active my-server-backup.timer
cursor=$(journalctl -n 0 --show-cursor --no-pager | sed -n 's/^-- cursor: //p')
test -n "$cursor"
systemctl start my-server-backup.service
journalctl -u my-server-backup.service --after-cursor="$cursor" --no-pager -o cat | grep '^Verified VPS restore of '

REMOTE
echo 'PASS VPS activated and restore verified. DNS is unchanged.'
