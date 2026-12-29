#!/usr/bin/env bash
# Runs the product for outside merchants on one server (docs/SELLING.md).
#   RL_DOMAIN=limits.example.com scripts/merchants.sh up    the first time; afterwards `up` alone
#   scripts/merchants.sh add <merchant> [checks a second]   a new merchant and its keys, shown once
#   scripts/merchants.sh backup [folder]                    everything merchants have, as one file
#   scripts/merchants.sh restore <file>                     into a new, empty installation; then `up`
#   scripts/merchants.sh compose <arguments>                anything else, e.g. compose logs limiter
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
settings="${XDG_STATE_HOME:-$HOME/.local/state}/rl-merchants.env"
if [ ! -f "$settings" ]; then
  : "${RL_DOMAIN:?set it to the domain that points at this server}"
  mkdir -p "$(dirname "$settings")"
  printf 'RL_DOMAIN=%s\nRL_ADMIN_TOKEN=%s\nRL_REDIS_PASSWORD=%s\n' \
    "$RL_DOMAIN" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" >"$settings"
fi
compose() { docker compose --env-file "$settings" -f docker/docker-compose.merchants.yml "$@"; }
# operator <method> <path> <json>: the operator's calls, which the proxy does not let in from outside
operator() {
  curl -sS --fail-with-body -X "$1" "http://127.0.0.1:${RL_OPERATOR_PORT:-8099}$2" -d "$3" -H 'Content-Type: application/json' \
    -H @<(sed -n 's/^RL_ADMIN_TOKEN=/Authorization: Bearer /p' "$settings")
}

case "${1:-}" in
up)
  compose up -d --wait
  echo "portal: https://$(sed -n 's/^RL_DOMAIN=//p' "$settings")/portal   settings and secrets: $settings"
  ;;
add)
  merchant="${2:?the merchant id}" rate="${3:-100}"
  operator POST /v1/merchants "{\"id\":\"$merchant\"}" && echo
  operator PUT "/v1/merchants/$merchant/check-rate" "{\"rate\":$rate}" && echo
  ;;
backup)
  folder="${2:-$HOME/rl-backups}"
  mkdir -p "$folder"
  file="$folder/rl-merchants-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
  # Redis must not start a new append-only file while the old one is read. It may still append to it, which tar
  # reports as 1: Redis drops a half-written last command when it loads the copy.
  compose exec -T redis sh -ec '
    redis-cli config set auto-aof-rewrite-percentage 0 >&2
    trap "redis-cli config set auto-aof-rewrite-percentage 100 >&2" EXIT
    while redis-cli info persistence | grep -q aof_rewrite_in_progress:1; do sleep 1; done
    tar -C /data -czf - . || [ $? -eq 1 ]' >"$file.part" 2>/dev/null
  tar -tzf "$file.part" | grep 'appendonly.*manifest' >/dev/null
  mv "$file.part" "$file"  # a file without .part is complete
  echo "$file"
  ;;
restore)
  compose run --rm --no-deps -T --entrypoint sh redis -ec '
    [ -z "$(ls -A /data)" ] || { echo "this installation already has data" >&2; exit 1; }
    tar -C /data -xzf -' <"${2:?the backup file}"
  ;;
compose) shift && compose "$@" ;;
*) sed -n '2,7s/^# \{0,1\}//p' "$0" && exit 2 ;;
esac
