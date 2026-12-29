#!/usr/bin/env bash
# Checks the one-server deployment for merchants (scripts/merchants.sh) the way it is used: over HTTPS, by a merchant
# and by a stranger, through an outage, a restart, and a restore into a second installation. About a minute, after
# the images are built. Uses two throwaway installations on ports of their own and removes only those.
#   tests/eval/merchants_check.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
work="$(mktemp -d)"
failed=0
expect() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: expected '$2', got '$3'"; failed=1; fi; }
# site <a|b>: the installation the next commands use
site() {
  export COMPOSE_PROJECT_NAME="rl-check-$1" XDG_STATE_HOME="$work/$1" RL_DOMAIN=localhost
  if [ "$1" = a ]; then export RL_HTTP_PORT=8088 RL_HTTPS_PORT=8453 RL_OPERATOR_PORT=8110
  else export RL_HTTP_PORT=8089 RL_HTTPS_PORT=8454 RL_OPERATOR_PORT=8111; fi
  export RL_HOST="localhost:$RL_HTTPS_PORT"
}
product() { scripts/merchants.sh "$@"; }
trust() {  # a localhost certificate comes from the proxy's own authority; a real domain needs none of this
  product compose exec -T proxy cat /data/caddy/pki/authorities/local/root.crt >"$work/root.crt"
  export SSL_CERT_FILE="$work/root.crt" GRPC_DEFAULT_SSL_ROOTS_FILE_PATH="$work/root.crt"
}
field() { python3 -c 'import json, sys; print(json.loads(sys.stdin.readline())[sys.argv[1]])' "$1"; }
code() { curl -s -m 10 -o /dev/null -w '%{http_code}' --path-as-is --cacert "$work/root.crt" "$@"; }
run() { control/.venv/bin/python -W ignore examples/quickstart/quickstart.py 2>&1; }
# The clock of a WSL computer can step back to before the new certificate for some seconds: wait that out.
settled() { for _ in $(seq 20); do run >"$work/out" || true; grep -q 'not yet valid' "$work/out" || break; sleep 2; done; cat "$work/out"; }
quickstart() { settled | tail -2 | tr '\n' ' '; }
trap 'for s in a b; do site $s; product compose down -v >/dev/null 2>&1 || true; done' EXIT

site a
product up
trust
admin="Authorization: Bearer $(sed -n 's/^RL_ADMIN_TOKEN=//p' "$XDG_STATE_HOME/rl-merchants.env")"
product add shop-a 50 >"$work/shop-a"
product add shop-b 50 >"$work/shop-b"
RL_CHECK_KEY="$(field check_key <"$work/shop-a")" RL_MANAGEMENT_KEY="$(field management_key <"$work/shop-a")"
export RL_CHECK_KEY RL_MANAGEMENT_KEY
base="https://$RL_HOST"

expect "a merchant connects with the quickstart" "answers: 200 200 200 429 429 used today: 3 " "$(quickstart)"
expect "the portal opens" 200 "$(code "$base/portal")"
expect "another merchant cannot see its customer" 404 \
  "$(code -H "Authorization: Bearer $(field management_key <"$work/shop-b")" "$base/v1/customers/user-1")"

# The operator's token is the right one here: outside, it must open nothing.
for path in /v1/merchants /v1/merchants/shop-a/check-keys //v1/merchants /v1//merchants /v1/./merchants /v1/%6Derchants \
  /x/../v1/merchants /V1/merchants; do
  expect "the operator's $path is closed to the internet" 404 "$(code -H "$admin" "$base$path")"
done
expect "the operator's billing call is closed" 404 "$(code -X POST -H "$admin" "$base/v1/billing/close")"
expect "a test card cannot be added" 404 "$(code -X PUT -H "Authorization: Bearer $RL_MANAGEMENT_KEY" \
  -H 'Content-Type: application/json' -d '{"token":"tok_visa"}' "$base/v1/customers/user-1/payment-method")"
expect "Redis refuses a caller without the password" NOAUTH \
  "$(product compose exec -T redis env -u REDISCLI_AUTH redis-cli ping | cut -d' ' -f1)"
expect "a wrong check key is an error, not a free call" UNAUTHENTICATED \
  "$(RL_CHECK_KEY=rl_wrong settled | grep -o UNAUTHENTICATED | head -1)"

product compose stop limiter >/dev/null 2>&1
expect "limiter down: the merchant's API stays up, uncounted" "answers: 200 200 200 200 200 used today: 3 " "$(quickstart)"
product compose start limiter >/dev/null 2>&1
sleep 2
expect "limiter back: limits hold again" "answers: 429 429 429 429 429 used today: 3 " "$(quickstart)"

file="$(product backup "$work/backups")"
docker restart -t 5 $(docker ps -q --filter label=com.docker.compose.project=rl-check-a) >/dev/null  # all at once, as a reboot
product up >/dev/null
for _ in $(seq 20); do [ "$(code "$base/portal")" = 200 ] && break; sleep 1; done
expect "after a restart the counts are kept" "answers: 429 429 429 429 429 used today: 3 " "$(quickstart)"
expect "a restore over existing data is refused" refused "$(product restore "$file" >/dev/null 2>&1 && echo done || echo refused)"

# Last in this installation: it locks out this address. A made-up X-Forwarded-For must not give a new one.
for i in $(seq 20); do code -H "Authorization: Bearer wrong" -H "X-Forwarded-For: 203.0.113.$i" "$base/v1/plans" >/dev/null; done
expect "failed sign-ins are limited per address" 429 \
  "$(code -H "Authorization: Bearer wrong" -H "X-Forwarded-For: 203.0.113.99" "$base/v1/plans")"
expect "a caller from another address is not locked out with it" 401 "$(product compose exec -T notifier python -c '
import httpx
print(httpx.Client(verify=False).get("https://proxy/v1/plans", extensions={"sni_hostname": "localhost"},
                                     headers={"Host": "localhost", "Authorization": "Bearer wrong"}).status_code)')"

site b
product restore "$file" 2>/dev/null
product up >/dev/null
trust
expect "a second installation continues from the backup" "answers: 429 429 429 429 429 used today: 3 " "$(quickstart)"
exit $failed
