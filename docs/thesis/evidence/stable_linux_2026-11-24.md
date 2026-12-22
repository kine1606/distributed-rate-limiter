# Stable-clock P0 baseline and tenant flood follow-up, 2026-11-24

The [baseline and paired flood run](https://github.com/kine1606/distributed-rate-limiter/actions/runs/45431305814)
used an Ubuntu 24.04 VM with four Intel Xeon 6975P-C vCPUs, one limiter, and Redis
7.0.15 with three loopback primaries. The clock passed a 65.06-second preflight.
The largest measured realtime-offset change during the 577.42-second session was
0.094 ms. All Redis `TIME` replies fell inside their local request brackets.

## P0 open-loop baseline

Each workload used 10,000 keys, 12 gRPC channels, and five repetitions of
10 seconds of warm-up plus 30 seconds measured. The table shows run medians.
CPU counts are logical cores and RSS values are the highest sampled across runs.

| Check | Completed/s | p50, ms | p99, ms | Limiter / Redis CPU cores | Limiter / Redis peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Leased `api_default` | 20,000 | 0.140 | 0.215 | 0.92 / 0.02 | 42.0 / 49.8 MiB |
| Full Pay `customer` | 5,000 | 0.332 | 0.490 | 0.78 / 0.43 | 38.2 / 50.7 MiB |

Across 3,750,000 scheduled checks there were zero gRPC errors, skipped sends,
unanswered checks or unverified decisions. The full Pay check met the p50 target
of 0.50 ms and p99 target of 2 ms on this VM.

## Paired tenant flood

On the same VM, five alternating pairs held tenant A at 20,000 checks/s against
one customer and tenant B at 5,000 checks/s across 1,000 Pay customers. Each B
run measured 10 seconds after one second of warm-up. The capped case added a
tenant-wide rate and burst of 100 to A.

| Case | B p99, ms (median and range) | B verified allows / scheduled | Median Redis commands |
| --- | ---: | ---: | ---: |
| Uncapped | 1.961 (1.878–1.961) | 250,000 / 250,000 | 335,650 |
| Capped | 0.861 (0.861–0.939) | 249,991 / 250,000 | 114,649 |

B's p99 fell in all five pairs. The median reduction was 56.1%, and Redis commands
fell 65.8%. B's p99 sender lag also fell, from 0.304 to 0.173 ms. Latency covers
scheduling through reply on the shared VM. All nine gRPC `UNAVAILABLE` errors were
in one capped repetition.

## Capped error trace

The [traced repeat](https://github.com/kine1606/distributed-rate-limiter/actions/runs/45440820628)
ran the capped workload 15 times on a separate clock-checked Ubuntu 24.04 VM with
four AMD EPYC 7763 vCPUs. Tenant B completed 750,000 checks with zero gRPC errors,
unverified decisions, skipped sends or unanswered checks. Redis reported a healthy
cluster in all 90 snapshots and the TCP capture showed no resets during B's workload
windows. The nine earlier errors remain an intermittent finding with an unknown cause.
The Check handler reports Redis policy outcomes in gRPC OK replies. Future traces
can correlate status 14 details with limiter, Redis and TCP events when it recurs.

The diagnostic VM measured B p99 at 12.098 ms. The paired cap effect is the
same-session comparison above. Local raw data are saved in
`results/2026-11-24_stable_linux_benchmark/` and
`results/2026-11-24_capped_flood_trace/`. Use the
[capped trace procedure](../../EVALUATION.md#capped-merchant-flood-trace) for future runs.
