#!/usr/bin/env bash
# Owner-run on NixOS. Use only a received, read-only SQLite export and matching key.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
snapshot=${1:?Pass the received home snapshot name}
[[ $snapshot =~ ^home\.[0-9]{8}T[0-9]{4}$ ]]
src="/media/BackupSystem/home/$snapshot/haitv/.config/vaultwarden"
[[ $(realpath -e "$src") == "$src" ]]
[[ $(btrfs property get -ts "/media/BackupSystem/home/$snapshot" ro) == ro=true ]]
for name in db.sqlite3.backup rsa_key.pem; do
  [[ -f "$src/$name" && -s "$src/$name" && ! -L "$src/$name" ]]
done
cmp -s "$src/rsa_key.pem" "$HOME/.config/vaultwarden/rsa_key.pem"
python3 - "$src/db.sqlite3.backup" <<'PY'
from pathlib import Path
import sqlite3, sys
db = sqlite3.connect(Path(sys.argv[1]).as_uri() + "?immutable=1", uri=True)
db.execute("PRAGMA trusted_schema=OFF")
if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
    sys.exit("Failed database checks")
if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
    sys.exit("Empty vault")
if db.execute("SELECT 1 FROM attachments LIMIT 1").fetchone():
    sys.exit("Attachment data requires a complete restore")
print("Verified received database and matching key")
PY
case "${2:-}" in
  --check) exit 0 ;;
  --arm) ;;
  *) echo 'Specify --check or --arm' >&2; exit 1 ;;
esac
remote=$(python3 -c 'import pathlib, shlex; print(shlex.quote(pathlib.Path("vault-arm.sh").read_text()))')
tar -C "$src" -cf - db.sqlite3.backup rsa_key.pem |
  ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no \
    -o ClearAllForwardings=yes -S none a1arm "sudo -n bash -c $remote"
