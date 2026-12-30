#!/usr/bin/env bash
# Shared idle, application and storage checks.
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
