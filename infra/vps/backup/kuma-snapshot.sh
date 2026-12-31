#!/usr/bin/env bash
# Run as the home owner. Create a rehearsal snapshot, never a final cutover copy.
set -euo pipefail
umask 077
src="$HOME/.config/uptime-kuma"
config="$HOME/.config/vps-recovery"
export RCLONE_CONFIG="$config/rclone.conf"
export RESTIC_PASSWORD_FILE="$config/restic-password"
export RESTIC_REPOSITORY_FILE="$config/repository"
[[ $(cat "$RESTIC_REPOSITORY_FILE") == rclone:vpsdrive:backups/my-server-vps ]]
[[ $(docker exec uptime-kuma node -p 'require("./package.json").version') == 2.2.1 ]]
[[ $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Source}}{{end}}{{end}}' uptime-kuma) == "$src" ]]
work=$(mktemp -d /dev/shm/kuma-snapshot.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
python3 - "$src" <<'PY'
import contextlib, json, pathlib, shutil, sqlite3, sys
src = pathlib.Path(sys.argv[1])
dst = pathlib.Path("uptime-kuma")
dst.mkdir()
for item in src.iterdir():
    if item.name in {"error.log", "kuma.db", "kuma.db-shm", "kuma.db-wal", "kuma.db-journal"}:
        continue
    if item.is_symlink() or any(p.is_symlink() for p in item.rglob("*")):
        sys.exit("Unexpected symlink in Kuma data")
    copy = shutil.copytree if item.is_dir() else shutil.copyfile
    copy(item, dst / item.name)
if json.loads((dst / "db-config.json").read_text()).get("type") != "sqlite":
    sys.exit("Expected SQLite")
with contextlib.closing(sqlite3.connect((src/"kuma.db").as_uri()+"?mode=ro", uri=True)) as live, \
        contextlib.closing(sqlite3.connect(dst/"kuma.db")) as db:
    live.backup(db, pages=2048)
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        sys.exit("SQLite integrity failed")
    if not db.execute("SELECT 1 FROM status_page WHERE slug='haivita' AND published=1").fetchone():
        sys.exit("Missing published status page")
    print("Expected monitors and heartbeats:", *db.execute("SELECT (SELECT count(*) FROM monitor), (SELECT count(*) FROM heartbeat)").fetchone())
PY
digest=$(sha256sum uptime-kuma/kuma.db | cut -d' ' -f1)
snapshot=$(restic backup --tag kuma-rehearsal --json uptime-kuma |
  jq -er 'select(.message_type == "summary") | .snapshot_id')
[[ $snapshot =~ ^[0-9a-f]{64}$ ]]
printf 'KUMA_SNAPSHOT %s %s\n' "$snapshot" "$digest"
