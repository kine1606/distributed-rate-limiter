#!/usr/bin/env bash
# Week 5 gate, second half: latency at fixed offered rates, measured open loop (bench/loadgen with a
# rate: latency from each call's scheduled time). One limiter (engine leased, defaults) on the dev
# cluster, which is flushed and seeded before every run: test data only.
#   bench/open_loop.sh [--baseline | --smoke]    env: BUILD_DIR=build/release REDIS_PORT=7001 LIMITER_PORT=50051
# The baseline and smoke modes record CPU and memory alongside loadgen's results in separate folders.
set -euo pipefail
cd "$(dirname "$0")/.."
port=${REDIS_PORT:-7001}
listen="127.0.0.1:${LIMITER_PORT:-50051}"
build_dir=${BUILD_DIR:-build/release}
mode=${1:-}

# cell: <rule> <rate> <keys> <key prefix>
cells=("api_default 10000 10000 cust:" "api_default 20000 10000 cust:" "api_default 30000 10000 cust:"
       "api_default 40000 10000 cust:" "customer 5000 10000 cust:pay:" "customer 10000 10000 cust:pay:"
       "customer 20000 10000 cust:pay:")
case "$mode" in
  '') runs=${RUNS:-3}; warmup=2; duration=15 ;;
  --baseline) runs=5; warmup=10; duration=30 ;;
  --smoke) runs=1; warmup=1; duration=3 ;;
  *) echo "usage: $0 [--baseline | --smoke]" >&2; exit 2 ;;
esac
out="results/$(date +%F)_open_loop"
if [[ -n "$mode" ]]; then
  cells=("api_default 20000 10000 cust:" "customer 5000 10000 cust:pay:")
  mkdir -p results
  out=$(mktemp -d "${out}_${mode#--}_XXXXXX")
else
  mkdir -p "$out"
fi
sum="$out/summary.txt"
printf '# %s %s RUNS=%s commit=%s BUILD_DIR=%q REDIS_PORT=%s LIMITER_PORT=%s warmup_s=%s seconds=%s channels=12\n' \
  "$0" "$mode" "$runs" "$(git rev-parse --short HEAD)" "$build_dir" "$port" "${listen##*:}" "$warmup" "$duration" >"$sum"
if [[ -n "$mode" ]]; then
  {
    uname -a
    lscpu
    free -h
    redis-cli -e -p "$port" INFO server | awk -F: '$1 == "redis_version" {print}'
    sha256sum "$build_dir/rate_limiter_server" "$build_dir/bench/loadgen" config/rules.yaml tools/plans.sh
  } >"$out/environment.txt"
fi

sp=
stop_server() {
  if [[ -n "$sp" ]]; then
    kill "$sp" 2>/dev/null || true
    wait "$sp" 2>/dev/null || true
    sp=
  fi
}
trap stop_server EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for r in $(seq "$runs"); do
  for cell in "${cells[@]}"; do
    set -- $cell
    cluster=$(redis-cli -e -p "$port" cluster nodes)
    mapfile -t nodes < <(awk '$3 ~ /(^|,)master(,|$)/ {print $1, $2}' <<<"$cluster")
    if (( ${#nodes[@]} == 0 )); then
      echo "No Redis masters found on port $port" >&2
      exit 1
    fi
    masters=()
    for node in "${nodes[@]}"; do
      read -r id address <<<"$node"
      if [[ "$address" =~ ^127\.0\.0\.1:([0-9]+)@ ]]; then
        m=${BASH_REMATCH[1]}
        if [[ "$(redis-cli -e -p "$m" cluster myid)" == "$id" ]]; then
          masters+=("$m")
          continue
        fi
      fi
      echo "The benchmark requires the masters of a local test cluster on loopback" >&2
      exit 1
    done
    for m in "${masters[@]}"; do
      redis-cli -e -p "$m" FLUSHALL >/dev/null
    done
    REDIS_HOST=127.0.0.1 REDIS_PORT=$port tools/seed_plans.sh "$3" >/dev/null
    "$build_dir/rate_limiter_server" "$listen" config/rules.yaml "127.0.0.1:$port" lua leased \
      >"$out/$1_$2_r$r.server.log" 2>&1 &
    sp=$!
    sleep 2
    if ! kill -0 "$sp" 2>/dev/null; then
      cat "$out/$1_$2_r$r.server.log" >&2
      exit 1
    fi
    load=("$build_dir/bench/loadgen" "$listen" "$1" "$duration" 12 2000 "$3" "$warmup" 1 "$2" "$4")
    rc=0
    raw="$out/$1_$2_r$r.loadgen.json"
    if [[ -n "$mode" ]]; then
      python3 bench/open_loop_resources.py "$sp" "$warmup" "$duration" "${masters[@]}" -- "${load[@]}" >"$raw" || rc=$?
    else
      "${load[@]}" >"$raw" || rc=$?
    fi
    if [[ -s "$raw" ]]; then
      printf '{"cell":"%s_%s","run":%s,"result":%s}\n' "$1" "$2" "$r" "$(cat "$raw")" \
        | tee -a "$sum" | cut -c1-200
    fi
    stop_server
    if (( rc != 0 )); then
      echo "Load run exited $rc. Results saved in $out" >&2
      exit "$rc"
    fi
  done
done
echo "summary: $sum"
