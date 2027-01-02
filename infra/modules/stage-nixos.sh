#!/usr/bin/env bash
# The runner supplies identifiers only. Never evaluate its working tree as root.
set -euo pipefail
IFS=' ' read -r -t 10 -n 256 revision expected
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
[[ "$expected" =~ ^/nix/store/[0-9a-z]{32}-nixos-system-[a-zA-Z0-9.+_-]+$ ]]

# Keep the socket separate from command input and journal output.
exec 3>&1 4<&0 1>&2 </dev/null
repository=https://github.com/haitranviet96/my-server.git
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git clone --depth 1 --single-branch --branch main "$repository" "$work/repo"
cd "$work/repo"
[[ $(git rev-parse HEAD) == "$revision" ]]
nix build --no-write-lock-file --out-link "$work/system" \
  ./infra#nixosConfigurations.myserver.config.system.build.toplevel
[[ $(readlink -e "$work/system") == "$expected" ]]
[[ $(git ls-remote --exit-code "$repository" refs/heads/main) == "$revision"$'\trefs/heads/main' ]]
# If Actions was cancelled during the build, leave the boot profile alone.
printf '?' >&3
read -r -t 10 -n 1 -u 4 answer
[[ "$answer" == y ]]
nixos-rebuild boot --no-write-lock-file --flake ./infra#myserver
[[ $(readlink -e /nix/var/nix/profiles/system) == "$expected" ]]
printf 1 >&3
