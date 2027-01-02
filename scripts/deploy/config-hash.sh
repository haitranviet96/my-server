#!/usr/bin/env bash
# Callers independently verify the running image ID against the pin. An initial
# pin can leave Compose's original tag-only hash on an otherwise identical service.
set -euo pipefail
service=$1 actual=$2 pin=$3
shift 3
expected=$("$@" config --hash "$service")
if [[ $expected != "$service $actual" && $pin == *@sha256:* ]]; then
  tag=${pin%@*}
  baseline=$(jq -r --arg tag "$tag" '.[$tag] // empty' scripts/updates/baselines.json)
  if [[ $pin == "$tag@$baseline" ]]; then
    expected=$(printf 'services:\n  %s:\n    image: %s\n' "$service" "$tag" |
      "$@" -f - config --hash "$service")
  fi
fi
echo "$expected"
