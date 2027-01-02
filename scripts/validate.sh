#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# A forced add bypasses .gitignore. The shared defaults are public, and the
# service files below must pass the SOPS checks before Compose loads anything.
unexpected_env=$(git ls-files -- '*.env' ':(exclude)services/docker.env' \
  ':(exclude)infra/vps/vaultwarden/config.env' \
  ':(exclude,glob)services/*/config.env' ':(exclude,glob)services/*/pgadmin.env')
if [[ -n "$unexpected_env" ]]; then
  echo "Unexpected tracked .env file. Keep local environment files out of Git." >&2
  exit 1
fi

python3 -B -m scripts.readme

shopt -s globstar nullglob
for script in scripts/**/*.sh infra/**/*.sh; do
  bash -n "$script"
done
nix shell --inputs-from ./infra nixpkgs#actionlint --command actionlint
nix shell --inputs-from ./infra nixpkgs#renovate --command renovate-config-validator --strict --no-global renovate.json

# Check the repository's flat SOPS documents without decryption keys. Never
# echo values, including the offending line in a mistakenly unencrypted file.
python3 - <<'PY'
import json
import re
from pathlib import Path

json.loads(Path("services/inventory.json").read_text())

ciphertext = re.compile(r"ENC\[AES256_GCM,data:[^,]+,iv:[^,]+,tag:[^,]+,type:\w+\]")
age = re.compile(r"\bage1[a-z0-9]{58}\b")
policy = Path(".sops.yaml").read_text()
recipients = set(age.findall(policy))
[macbook] = re.findall(r"&macbook\s+(age1[a-z0-9]{58})\b", policy)
[home] = re.findall(r"&mydinhdc\s+(age1[a-z0-9]{58})\b", policy)
[pgadmin_pgp] = re.findall(r"^ +pgp: '([a-fA-F0-9]{40})'$", policy, re.MULTILINE)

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

vault = Path("infra/vps/vaultwarden/config.env")
require(vault.is_file() and not vault.is_symlink(), vault)
for service in [vault.parent, *Path("services").iterdir()]:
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
        if path == vault:
            require(sorted(age.findall(text)) == sorted([home, macbook]), path)
            require({fields.get(f"sops_age__list_{i}__map_recipient") for i in (0, 1)}
                    == {home, macbook}, path)
            require(all(fields.get(f"sops_age__list_{i}__map_enc") for i in (0, 1)), path)
        elif path == Path("services/immich/pgadmin.env"):
            require(age.findall(text) == [macbook], path)
            require(fields.get("sops_age__list_0__map_recipient") == macbook, path)
            require(fields.get("sops_pgp__list_0__map_fp") == pgadmin_pgp, path)
            for method in ("age", "pgp"):
                prefix = f"sops_{method}__list_0__map_"
                require(fields.get(prefix + "enc"), path)
                require(all(k.startswith(prefix) for k in fields if k.startswith(f"sops_{method}__")), path)
        else:
            require(set(age.findall(text)) == recipients, path)
PY

# Use inert interpolation values and skip optional local env files, which
# may contain real credentials on the home server.
export UPLOAD_LOCATION=/tmp/validation/uploads DB_DATA_LOCATION=/tmp/validation/db
export DB_USERNAME=example DB_PASSWORD=example DB_DATABASE_NAME=example
export HOME_TAILNET_IP=100.64.0.1 VPS_TAILNET_IP=100.64.0.2 VAULTWARDEN_ENV_FILE=/dev/null
export KUMA_VERSION=2 VAULTWARDEN_VERSION=latest
for file in infra/vps/images/compose.yml services/*/compose.yml services/*/docker-compose*.yml; do
  [[ "$file" == services/homepage/* ]] && continue
  printf 'Validating %s\n' "$file"
  docker compose --env-file /dev/null -f "$file" config --quiet --no-env-resolution
done

# Frigate's internal API bypasses authentication, even on a different host port.
docker compose --env-file /dev/null -f services/frigate/compose.yml \
  config --format json --no-env-resolution |
  jq -e '.services.frigate |
    .network_mode != "host" and
    all(.ports[]?; .target != 5000) and
    any(.ports[]?; .target == 8971 and .published == "8971" and .protocol == "tcp")' >/dev/null ||
  { echo "Keep Frigate port 5000 internal and publish TCP 8971 for Caddy" >&2; exit 1; }

# The optional tailnet overlay must never add a wildcard host binding.
docker compose --env-file /dev/null -f services/caddy/compose.yml \
  -f services/caddy/tailnet.yml config --format json --no-env-resolution |
  jq -e '[.services.caddy.ports[] | select(.target == 9080)] |
    length == 1 and .[0].host_ip == "100.64.0.1" and .[0].published == "9080"' >/dev/null

if [[ -d tests ]]; then
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
fi
nix flake check --no-build --no-write-lock-file ./infra
