#!/usr/bin/env bash
# Run on the home server. Optional --test targets the isolated loopback resolver.
set -euo pipefail
if (( $# > 1 )) || [[ $# == 1 && $1 != --test ]]; then
  echo "Usage: $0 [--test]" >&2
  exit 2
fi

check() {
  local name=$1 type=$2 expected=$3 transport=${4:-+notcp} reply answer
  reply=$(dig @"$server" -p "$port" -b "$client" "$name.haivita.top." "$type" \
    "$transport" +tries=1 +time=5 +noall +comments +answer) || {
    echo "DNS request failed for $name $type from $client" >&2
    return 1
  }
  answer=$(awk '!/^;/ && NF {print $5}' <<< "$reply")
  if [[ $reply != *"status: NOERROR,"* || $answer != "$expected" ]]; then
    printf 'FAIL %s from %s, expected %s %s\n%s\n' "$name" "$client" "$type" "${expected:-NODATA}" "$reply" >&2
    return 1
  fi
}

for client in 192.168.1.122 100.109.243.34; do
  server=$client
  port=53
  if [[ ${1:-} == --test ]]; then
    server=127.0.0.1
    port=15537
  fi
  for site in bazarr disk file frigate glances home image jellyfin mon portainer prowlarr qbit radarr seerr sonarr speed up; do
    check "$site" A "$client"
    check "$site" AAAA ""
    check "$site" HTTPS ""
  done
  check jellyfin A "$client" +tcp
  check vault A 168.138.187.20
  check vault AAAA 2603:c024:4527:f00:0:bde9:1031:452f
  echo "PASS $client TCP/UDP, 17 private routes and public Vaultwarden"
done
