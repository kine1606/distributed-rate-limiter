# Evidence: one Redis trip per customer check, and burst floods refused locally (2026-12-27)

Before: commit 74a6795 with its own `lua/`. After: the commit that adds this file.
Raw output: `results/2026-12-27_customer_path/`.

## What changed

- **One round trip instead of two.** `lua/customer.lua` decides a customer's burst and quota, and gives the
  burst token back on a quota denial, in one atomic script.
- **A customer over its burst is refused on the instance.** The deny cache keeps a copy of the bucket Redis
  denied. It only refuses, so it cannot loosen a limit (`docs/DESIGN.md`, local burst denial).
- **Fewer allocations per script call,** and no `printf` to format the refill rate.

## Setup

- Intel i5-12450H laptop (12 hardware threads), WSL2 kernel 6.6.114.1, Redis 7.4.11 in Docker (3 masters).
  Limiter on CPUs 0-5, load generator on 6-11, Redis not pinned.
- One instance, engine `leased`, metrics off. Closed loop of 12 connections × 16 in flight, except the
  open-loop row. 3 s measured after 1 s of warm-up. FLUSHALL and 10,000 plans seeded before every run.
- 5 runs of each version per workload, alternating, with the order swapped every round: 80 runs.
- **The clock:** WSL's monotonic clock ran 2.4% slow against Windows (19,586 against 20,064 ms). Both
  versions ran under it, so the changes stand; do not compare the absolute numbers with other days.

## Throughput and latency

Medians of 5 runs, range in brackets. No call failed and none was `UNVERIFIED`.

| Workload | Before: checks/s | After: checks/s | Change | p50, ms | p99, ms | Scripts/s in Redis |
| --- | --- | --- | --- | --- | --- | --- |
| 10,000 Pay customers, uniform | 30,842 (30,333 to 31,866) | 39,144 (36,479 to 40,864) | **+27%** | 5.79 → 4.47 | 13.19 → 11.59 | 61,073 → 37,797 |
| 10,000 Pay customers, Zipf | 35,484 (32,716 to 39,585) | 47,430 (45,593 to 55,865) | **+34%** | 5.09 → 3.76 | 13.19 → 9.74 | 53,635 → 24,021 |
| 10 enterprise customers | 45,575 (43,697 to 50,082) | 63,127 (56,186 to 65,839) | **+39%** | 3.92 → 2.90 | 9.33 → 7.19 | 45,611 → 24,890 |
| one Pay customer over its burst | 17,345 (15,126 to 24,448) | 80,036 (72,502 to 88,276) | **4.6 times** | 11.59 → 2.33 | 19.48 → 4.87 | 17,047 → 35 |
| one enterprise customer over its burst | 17,616 (16,224 to 19,560) | 83,280 (67,102 to 83,687) | **4.7 times** | 11.59 → 2.33 | 19.48 → 4.28 | 18,314 → 2,536 |
| Pay customers, open loop at 10,000/s | 10,000 | 10,000 | | 1.58 → 1.07 | 5.55 → 5.31 (noise) | 19,362 → 9,709 |
| *Unchanged paths:* leased `api_default`, Zipf 1M | 58,348 (54,142 to 63,147) | 58,203 (53,522 to 63,995) | −0.2% (noise) | 3.16 → 3.02 | 7.51 → 8.55 (noise) | 19,339 → 18,666 |
| *Unchanged paths:* one customer out of quota | 82,286 (69,259 to 89,357) | 88,436 (83,834 to 91,790) | +7.5% (noise) | 2.33 → 2.14 | 4.66 → 4.10 | 16 → 2 |

The leased p99 values overlap: 7.19 to 8.93 ms before, 6.89 to 9.74 ms after. In the flood rows nearly
every answer is a denial, so they measure how fast a flood is refused, not admitted work.

**Zipf gains more than uniform** because its busiest customers are over their burst, so both changes apply.
Under uniform keys Redis's CPU per check fell from 60 to 50 µs, and the limiter's from 100 to 82 µs.

## A noisy neighbour, repeated

`tests/eval/noisy_neighbour.sh` as on 2026-10-23: others at 5,000 checks/s, one tenant at 20,000/s. Medians
of 3 alternating runs of each version. The others got 50,000 `OK` and no error in every run.

| Noisy tenant | Others' p50, ms | Others' p99, ms (range after) | Redis calls/s on its master |
| --- | --- | --- | --- |
| none | 0.94 → 0.69 | 1.88 → 1.65 (1.51 to 3.60) | 3,319 → 1,702 |
| over quota | 1.80 → 1.27 | 8.55 → 3.16 (3.02 to 3.16) | 3,319 → 1,702 |
| over burst | 2.33 → 1.39 | **21.25 → 4.66** (3.16 to 16.38) | **25,203 → 1,728** |

An over-burst flood now costs Redis about 26 calls a second. What is left of the latency rise is shared CPU, as
for a flood over quota. One of the three runs still reached 16.4 ms.

**Does the copy refuse calls Redis would admit?** In those runs the noisy tenant got 278 to 279 calls through,
against 299 to 300 before, where its plan allows 280 in 13 s. So a flood was repeated for 8 s (180 allowed) with
Redis `TIME` sampled against the monotonic clock:

| Redis's clock during the run | Before: admitted | After: admitted |
| --- | --- | --- |
| steady | 179, 180, 179 | 179 |
| stepped (WSL) | no such run | 178, 178 (Redis's clock alone would allow 199 and 200) |

With a steady clock both versions admit the same. When Redis's clock steps forward it refills a bucket for time
that did not pass. The copy uses the limiter's monotonic clock and does not follow, so it admits what the plan
allows. The 299 to 300 were such extra calls, most likely: the clock was not sampled in those runs.

## Why there are no new atomics

`perf` on the old build (user CPU, self time):

| Where | One customer flooding | Pay customers, uniform |
| --- | --- | --- |
| gRPC, protobuf, abseil | 72.1% | 45.2% |
| gRPC's mutex | 8.7% | 3.4% |
| allocation | 9.9% | 20.2% |
| the limiter's own code | 1.3% | 7.4% |
| **all pthread mutexes** | **0.7%** | **0.9%** |

The flood is the worst case for the deny cache's mutex, because every check lands on one shard. Making that
lock free could win back 0.7% at most, below the noise of these runs. The lease hit path and the thread's
own plan copy were already lock-free. What was slow was waiting for Redis.

## Correctness

- 290 unit, 46 Redis script and 22 cluster tests pass. The property tests compare random histories with an
  independent model (2,000 seeds per configuration).
- `CustomerScriptDecidesAsItsScriptsInTurn` runs `customer.lua` beside the three separate scripts on random
  calls and compares every answer and the state left in Redis.
- Ten faults put into the scripts and the C++ one at a time were each caught by at least one test.
- ASan: all 358 tests pass, no report. TSan: no report; it skips the 22 gRPC tests, as always on Ubuntu (the
  system gRPC is not instrumented).

## What behaves differently

- **A customer check that times out is no longer retried.** The burst script alone could be; the combined
  script also counts the quota, and a repeat could count twice. The plan's failure policy applies at once.
- **During a Redis outage a customer already over its burst stays refused** until its bucket could hold the
  call again. Before, a fail-open plan admitted it.
- **A burst token given back by a call in flight** can be missed by the local copy, which is then stricter
  than Redis by that token until it is refilled.
- **When Redis's clock steps forward during a flood,** the extra burst it would grant is not used (above).
- **An older binary cannot use the new `lua/`:** it rejects the bucket script's fourth value. Ship both
  together, as the Docker image does. Old and new instances can share one Redis, because the stored state
  did not change.

## Not measured

- Separate hosts. Everything shared one laptop, and Redis had no network delay. A real network would
  make the saved round trip worth more.
- Checks under a merchant's capacity still make separate trips; they gain only the local burst denial.

To repeat: `LUA_A=<old lua> LUA_B=lua bench/ab_compare.sh customer_path <old binary> build/release/rate_limiter_server`
covers the Zipf, flood and leased rows, and `tests/eval/noisy_neighbour.sh` the neighbour.
