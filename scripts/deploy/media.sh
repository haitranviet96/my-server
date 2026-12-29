#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
service=${1:-}
[[ $# == 1 || ( $# == 2 && $2 == --preview ) ]] || exit 1
case "$service" in
  prowlarr) port=9696 ;;
  qbittorrent) port=8080 ;;
  radarr) port=7878 ;;
  sonarr) port=8989 ;;
  bazarr) port=6767 ;;
  *) echo "Unknown media service" >&2; exit 1 ;;
esac

# Use the local APIs. Keep keys inside the respective containers and suppress
# all response bodies, including file names and queue contents.
check_idle() {
  docker exec -u abc qbittorrent curl -fs --max-time 5 http://127.0.0.1:8080/api/v2/torrents/info |
    jq -es 'length == 1 and (.[0] | type == "array" and all(.[];
      (.state == "stoppedUP" or .state == "pausedUP" or .state == "stalledUP")
      and .progress == 1 and .dlspeed == 0 and .upspeed == 0
      and (.save_path | test("^/downloads/torrents(/|$)"))))' >/dev/null || return 1
  local app api_port
  for app in radarr sonarr; do
    api_port=7878
    if [[ $app == sonarr ]]; then api_port=8989; fi
    docker exec -u abc "$app" sh -ec '
      key=$(sed -n "s:.*<ApiKey>\\([^<]*\\)</ApiKey>.*:\\1:p" /config/config.xml)
      test -n "$key"
      for api in queue command; do
        printf "X-Api-Key: %s\n" "$key" | curl -fs --max-time 5 -H @- "http://127.0.0.1:$1/api/v3/$api"
        echo
      done
    ' check "$api_port" |
      jq -es 'length == 2 and .[0].totalRecords == 0 and (.[0].records == [])
        and (.[1] | type == "array" and all(.[]; .status == "completed"))' >/dev/null || return 1
  done
}

check_http() {
  docker exec caddy curl -fs --max-time 5 -o /dev/null "http://$service:$port/"
}

check_paths() {
  docker exec -u abc "$service" sh -ec '
    writable() { test -d "$1" && test -w "$1" && test -x "$1"; }
    writable /config || exit 1
    case "$1" in
      qbittorrent) writable /downloads/torrents ;;
      bazarr) writable /data/media ;;
      radarr|sonarr)
        writable /data/media || exit 1
        writable /data/torrents || exit 1
        if test "$2" = after; then
          for path in archived mydata frigate cache .immich-rollback; do
            grep -F " /data/$path tmpfs ro," /proc/mounts >/dev/null || exit 1
          done
        fi ;;
    esac
  ' check "$service" "$1"
}

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/$service"
git show "HEAD:services/$service/compose.yml" > "$work/$service/compose.yml"
git show HEAD:services/docker.env > "$work/docker.env"
compose=(docker compose --env-file /dev/null -f "$work/$service/compose.yml")
export COMPOSE_IGNORE_ORPHANS=true

# Accept only the planned transition from the old broad bind or the final
# bind. Keep the existing config directory and shared multimedia project.
"${compose[@]}" config --format json | jq -e --arg s "$service" '
  def masks: ["archived","mydata","frigate","cache",".immich-rollback"]
    | map("/data/" + . + ":ro,size=4096") | sort;
  def data:
    if $s == "prowlarr" then []
    elif $s == "bazarr" then [["/mnt/data/media","/data/media"]]
    elif $s == "qbittorrent" then [["/mnt/data/torrents","/downloads/torrents"]]
    else [["/mnt/data","/data"]] end;
  select(.name == "multimedia" and (.services|keys) == [$s])
  | .services[$s]
  | select(.container_name == $s and all(.volumes[]; .type == "bind" and (.read_only != true))
      and ([.volumes[] | [.source,.target]] | sort) ==
        ([["/home/haitv/.config/" + $s,"/config"]] + data | sort)
      and ((.tmpfs // []) | sort) == (if $s == "radarr" or $s == "sonarr" then masks else [] end))
  | {image, mounts: [.volumes[] | [.source,.target]] | sort}
' > "$work/expected"

inspect_live() {
  docker inspect --type container "$service" |
    jq -e --arg s "$service" --arg phase "$1" --slurpfile config "$work/expected" '
      .[0] | .Config.Labels as $labels
      | [.Mounts[] | select(.Type != "tmpfs")] as $binds
      | ([$binds[] | [.Source,.Destination]] | sort) as $mounts
      | select(.State.Running and $labels["com.docker.compose.project"] == "multimedia"
          and $labels["com.docker.compose.service"] == $s
          and all($binds[]; .Type == "bind" and .RW == true)
          and ($mounts == $config[0].mounts or
            ($phase == "before" and ($s == "bazarr" or $s == "qbittorrent") and
            $mounts == [["/home/haitv/.config/" + $s, "/config"],
                        ["/mnt/data", (if $s == "bazarr" then "/data" else "/downloads" end)]])))
      | {image: .Image, hash: $labels["com.docker.compose.config-hash"]}
    ' > "$work/live"
}

inspect_live before || { echo "Check $service identity and mounts" >&2; exit 1; }
image=$(jq -r .image "$work/live")
local_id=$(docker image inspect --format '{{.Id}}' "$(jq -r .image "$work/expected")")
[[ $image == "$local_id" ]] || { echo "Image drift for $service" >&2; exit 1; }
docker network inspect multimedia >/dev/null
check_http && check_paths before || { echo "$service preflight failed" >&2; exit 1; }
hash=$("${compose[@]}" config --hash "$service")
if [[ $hash == "$service $(jq -r .hash "$work/live")" ]]; then
  echo "$service already matches"
else
  check_idle || { echo "Media work active or activity unavailable. Retry when idle." >&2; exit 1; }
  if [[ ${2:-} == --preview ]]; then
    "${compose[@]}" --dry-run up -d --no-deps --pull never --no-build --wait --wait-timeout 180 "$service"
    exit 0
  fi
  echo "Updating $service with the existing image"
  "${compose[@]}" up -d --no-deps --pull never --no-build --wait --wait-timeout 180 "$service"
fi
inspect_live after
[[ $(jq -r .image "$work/live") == "$image" ]]
check_paths after || { echo "$service storage verification failed" >&2; exit 1; }
for _ in {1..20}; do
  if check_http; then
    echo "$service ready"
    exit 0
  fi
  sleep 3
done
echo "$service HTTP check failed" >&2
exit 1
