#!/usr/bin/env bash
# Owner-run independently after activation. Never copy or restart a writer.
set -euo pipefail
umask 077
log=${1:-$(mktemp -d "$HOME/.local/state/vps-verification.XXXXXXXX")}
echo "Verification receipt: $log/vps-health"
ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ClearAllForwardings=yes -S none a1arm 'sudo -n bash -se' <<'REMOTE' | tee "$log/vps-health"
set -euo pipefail
cd /srv/my-server
docker compose exec -T vaultwarden curl -fsS http://127.0.0.1:80/api/config </dev/null |
  jq -e '.environment.vault=="https://vault.haivita.top" and .settings.disableUserRegistration == true' >/dev/null
docker compose ps --format '{{.Service}} {{.Status}}'
systemctl is-active snap.anbox-cloud-appliance.daemon
systemctl is-active my-server-backup.timer
cursor=$(journalctl -n 0 --show-cursor --no-pager | sed -n 's/^-- cursor: //p')
test -n "$cursor"
if ! systemctl start my-server-backup.service; then
  journalctl -u my-server-backup.service --after-cursor="$cursor" --no-pager -o cat | grep -E "^(Exporting |Unexpected |Missing |SQLite |sqlite3\.|PermissionError:|FileNotFoundError:|OSError:|OperationalError:)" >&2 || true
  exit 1
fi
journalctl -u my-server-backup.service --after-cursor="$cursor" --no-pager -o cat | grep '^Verified VPS restore of '
REMOTE
grep -Eq '^Verified VPS restore of [0-9a-f]{64}$' "$log/vps-health" || {
  echo 'Missing verified restore receipt' >&2
  exit 1
}
