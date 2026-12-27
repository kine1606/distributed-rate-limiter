#!/usr/bin/env bash
# Starts the slug API and our limiter under it. The first run signs the slug API up as a merchant of our
# product and defines its two plans; the keys go to a file outside the repository. Safe to run again.
#   examples/slug-api/start.sh          stop: docker compose -p slug-api stop
#   start over: docker compose -p slug-api down -v && rm ~/.local/state/slug-api.env
set -euo pipefail
cd "$(dirname "$0")"
keys="${XDG_STATE_HOME:-$HOME/.local/state}/slug-api.env"
umask 077
mkdir -p "$(dirname "$keys")"
[ -f "$keys" ] || echo "RL_ADMIN_TOKEN=$(openssl rand -hex 24)" >"$keys"
compose() { docker compose --env-file "$keys" "$@"; }
# api <method> <path> <bearer> <json>
api() { curl -sSf -X "$1" "http://127.0.0.1:8096$2" -H "Authorization: Bearer $3" -H 'Content-Type: application/json' -d "$4"; }

compose up -d --build --wait limiter manage
source "$keys"
if [ -z "${RL_MANAGEMENT_KEY:-}" ]; then
  api POST /v1/merchants "$RL_ADMIN_TOKEN" '{"id":"slug"}' |  # what the platform's operator does for a new customer
    python3 -c 'import json, sys; d = json.load(sys.stdin); print("RL_CHECK_KEY=" + d["check_key"] + "\nRL_MANAGEMENT_KEY=" + d["management_key"])' >>"$keys"
  source "$keys"
fi
# What the customer does. failure open: a slug costs us nothing, so serve it when Redis is down.
api PUT /v1/plans/free "$RL_MANAGEMENT_KEY" '{"daily":100,"burst":20,"refill":10,"failure":"open"}' >/dev/null
api PUT /v1/plans/pro "$RL_MANAGEMENT_KEY" '{"daily":10000,"period":"month","burst":100,"refill":50,"failure":"open",
  "overage":"postpaid","allowance":5000,"fee":500,"overage_price":50}' >/dev/null
compose up -d --wait slug
echo "slug API   http://127.0.0.1:8095/docs"
echo "our portal http://127.0.0.1:8096/portal   (sign in with RL_MANAGEMENT_KEY from $keys)"
