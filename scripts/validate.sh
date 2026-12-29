#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

shopt -s globstar nullglob
for script in scripts/**/*.sh infra/**/*.sh; do
  bash -n "$script"
done
nix shell --inputs-from ./infra nixpkgs#actionlint --command actionlint

# Check the repository's flat SOPS documents without decryption keys. Never
# echo values, including the offending line in a mistakenly unencrypted file.
python3 - <<'PY'
import hashlib
import json
import re
from pathlib import Path

json.loads(Path("services/inventory.json").read_text())

ciphertext = re.compile(r"ENC\[AES256_GCM,data:[^,]+,iv:[^,]+,tag:[^,]+,type:\w+\]")
age = re.compile(r"\bage1[a-z0-9]{58}\b")
policy = Path(".sops.yaml").read_text()
recipients = set(age.findall(policy))

def require(condition, path):
    if not condition:
        raise SystemExit(f"{path} failed the encrypted file or age recipient check")

host = Path("infra/secrets.yaml")
data, _, metadata = host.read_text().partition("\nsops:\n")
require(data and recipients and set(age.findall(metadata)) == recipients, host)
mac = re.search(r"^ +mac: (.+)$", metadata, re.MULTILINE)
require(mac and ciphertext.fullmatch(mac[1]), host)
for line in data.splitlines():
    require(ciphertext.fullmatch(line.partition(": ")[2]), host)

for service in Path("services").iterdir():
    if service.name == "homepage" or not service.is_dir():
        continue
    for filename in ("config.env", "pgadmin.env"):
        path = service / filename
        if not path.is_file():
            continue
        text = path.read_text()
        fields = {}
        for line in text.splitlines():
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            require(key and separator and key not in fields, path)
            fields[key] = value
        require(ciphertext.fullmatch(fields.get("sops_mac", "")), path)
        values = [value for key, value in fields.items() if not key.startswith("sops_")]
        require(values and all(ciphertext.fullmatch(value) for value in values), path)
        if path == Path("services/immich/pgadmin.env"):
            # Pin the existing PGP-only file until the dual-recipient migration.
            require(hashlib.sha256(path.read_bytes()).hexdigest() ==
                    "61dfa2bc4171189644e3988e40dd2f1788ba31b82254842f7f6c75cb188d4b65", path)
        else:
            require(set(age.findall(text)) == recipients, path)
PY

# Use inert interpolation values and skip optional local env files, which
# may contain real credentials on the home server.
export UPLOAD_LOCATION=/tmp/validation/uploads DB_DATA_LOCATION=/tmp/validation/db
export DB_USERNAME=example DB_PASSWORD=example DB_DATABASE_NAME=example IMMICH_VERSION=release
export HOME_TAILNET_IP=100.64.0.1 VPS_TAILNET_IP=100.64.0.2 VAULTWARDEN_ENV_FILE=/dev/null
export KUMA_VERSION=2 VAULTWARDEN_VERSION=latest
for file in services/*/compose.yml services/*/docker-compose*.yml; do
  [[ "$file" == services/homepage/* ]] && continue
  printf 'Validating %s\n' "$file"
  docker compose --env-file /dev/null -f "$file" config --quiet --no-env-resolution
done

if [[ -d tests ]]; then
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
fi
nix flake check --no-build --no-write-lock-file ./infra
