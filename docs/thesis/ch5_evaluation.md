# Chapter 5. Evaluation

This chapter tests the two halves of the thesis claim separately. First correctness: quotas are exact
under concurrency, retries, plan changes and failures (5.2 to 5.4). Then cost: what the leased design
buys in throughput and latency, and what it costs in accuracy and isolation (5.5 to 5.10), with an
estimate for one million checks per second (5.11). Section 5.12 evaluates the merchant layer, 5.13
repeats the main results in November on clock-checked machines, and 5.14 measures the last change to
the design and a first application that uses the service. File names in brackets are records in
`docs/thesis/evidence/` of the repository, which name the scripts, the versions and the raw output.

## 5.1 Setup

The tests of October and December ran on the laptop of Table 5.1.

*Table 5.1: The laptop used for the October and December tests.*

| Item | Value |
| --- | --- |
| Machine | laptop, Intel Core i5-12450H (8 cores, 12 hardware threads), 7 GB of RAM given to WSL2 |
| System | Ubuntu 24.04 in WSL2 (kernel 6.6.114.1), gcc 13.3, `-O3 -march=native` |
| Redis | 7.4.11 in Docker: a cluster of 3 masters; for fault tests, 3 masters with one replica each |
| Limiter | the `release` build at the commit named in each record, defaults unless stated |
| Load | `bench/loadgen` (C++, gRPC callback API): closed loop at a fixed number of calls in flight, or open loop at a fixed rate with latency from each call's scheduled time; Python clients for the accuracy tests |

The load generator, limiter and Redis share the machine, and throughput varies by around ±10% between
runs. The following controls apply.
- **Repetition.** Performance comparisons ran at least 3 times, usually 5; tables give medians.
- **Comparisons.** Builds or settings are compared in alternating runs within one session.
- **Isolation.** For the matrix, servers and load generators are pinned to separate cores.
- **Extrapolation.** The one-million-checks-per-second results are estimates (5.11).

## 5.2 Quota accuracy

**Setup** (`quota_accuracy_2026-10-22.md`). Four limiter instances serve one Free customer (200 a day)
and one Pay customer (2,000 a day with a 10% grace, so 2,200), whose burst limits are raised so that the
quota binds. They receive 400 and 4,400 calls, each with a request id, 64 in flight, spread over the
instances. A tenth of the requests are sent twice at the same moment to two different instances, the
hardest case for deduplication, because neither instance can know about the other's copy.

**Result.** All 20 of 20 runs were exact. In every run three independent counts each equal the
allowance: the request ids that got an allowed answer, the counter in Redis, and the usage events of the
four instances. The 96,000 requests included 9,608 sent twice at once, and none was counted twice. No
request id got an allowed answer from one instance and a denial from the other, and no call failed.

**Property tests** (`property_tests_2026-10-23.md`). Random histories of checks, retries, plan changes,
outages, clock jumps and UTC rollovers go through the real engine on a transcription of the scripts,
under a fake clock. Each answer and usage event is compared with a reference model of Chapter 3's rules.
20,000 histories per configuration gave 22.6 million checks, every one equal to the model. A second
property bounds leased quota for large plans: over 80,490 simulated days, Redis never granted beyond the
plan, and N instances admitted what Redis granted, minus at most N × C units still held in leases. Ten
bugs planted in the engine one at a time were all caught.

**A last review** (`limiter_review_2026-12-29.md`). Reading the decision code once more in December found
three faults that every test above had passed:
- *A large call that did not fit refused the smaller ones after it.* With 5 units left, a refused call of
  cost 10 made that instance refuse calls of cost 1 until the reset. The customer got less than the plan.
- *A clock stepping back over midnight reopened the finished day,* with its whole quota.
- *A reload of merchants' keys that Redis did not answer was never repeated,* so a revoked key stayed
  valid: in 3 of 3 runs it was still accepted 5 seconds later.

Each fault was reproduced, corrected and given a test that fails without the correction. The property
tests had missed the first because their model made the same assumption as the engine, and the second
because their clock only moved forward. With the model corrected and a Redis clock that steps on its own,
the 20,000 histories per configuration were run again: 22.6 million checks, all equal to the model. A
step back of more than an hour is still taken as a new period (6.2).

## 5.3 Plan changes, the reset and overage

- **Upgrades apply at once.** An upgrade written by the admin tool reached two instances 22 ms after
  the tool started. The new limit applied on the next call and kept the day's usage.
- **A downgrade below today's usage** denies with `remaining = 0`, never a negative number.
- **One reset.** The script tests cross a UTC midnight, with two instances meeting yesterday's full
  counter at the same moment, and the property histories crossed 34,425 rollovers, including steps
  landing within ±1.5 s of the reset. The local denial ends exactly at the reset.
- **Request 2,001 gets three answers** under the three overage policies, tested through gRPC: denied
  under `hard`, allowed free under `grace`, and allowed and billed under `cap`. The property histories
  produced 133,772 overage answers, all as the model predicted.

## 5.4 The burst accuracy bound and its model

**Setup** (`burst_bound_2026-10-22.md`). Four instances serve one hot key of a leased bucket of 1,000
tokens refilled at 100 a second, at chunk caps of 1%, 5% and 10% of the limit, so the worst case N × C is
40, 200 and 400 tokens. Two demands arrive at 2,000 calls a second in all: a burst after an idle period,
the worst case the proof allows, and steady overload. The over-admission is the largest excess, over any
window, of what was admitted beyond what any exact bucket could admit. A simulation of the protocol,
written independently of the engine, replays the same calls.
Figure 5.1 and Table 5.2 compare the two.

![Over-admission against the chunk cap](figures/burst_bound.png)

*Figure 5.1: Over-admission against the chunk cap: measured, predicted, and the worst case N × C.*

*Table 5.2: Over-admission in tokens, median of 5 runs, against the worst case and the model.*

| Cap | Worst case N × C | After idle: measured | After idle: model | Steady overload: measured |
| --- | --- | --- | --- | --- |
| 1% | 40 | 34.7 | 34.4 | −0.1 |
| 5% | 200 | 189.0 | 188.8 | −1.1 |
| 10% | 400 | 381.4 | 381.4 | −1.5 |

- **The bound holds and is tight in these runs.** After an idle period the excess approaches it: each
  instance held a full lease, the bucket had refilled, and part of the refill landed within the window.
- **Under steady overload, leases cost no accuracy.** Over a whole run the leases admitted slightly
  fewer calls than an exact bucket would have.
- **The model predicts the system.** Measured and predicted values agree within 0.3 tokens, and the
  admitted counts are identical in 29 of 30 runs.

The bound assumes that Redis refills in proportion to elapsed time (3.5.3). In a repeat on November 1,
WSL2's wall clock stepped forward by up to 3.7 s while Redis was running. Six of 30 runs then exceeded
N × C, and the runs without clock steps matched the model within 0.4 tokens
(`remeasure_2026-11-01.md`). A forward step of Δt can add about `refill_rate × Δt` tokens ahead of real
time. This is a property of any limiter that takes time from a server's clock, and the reason why the
Redis hosts of a deployment need a clock that is slewed, not stepped. A repeat with every component on
its own host remains open.

## 5.5 Floods and many customers

**A flood** (`flood_cardinality_2026-10-22.md`). A Free customer out of quota retried flat out, and
the instance denied it 74,881 times a second, its full rate for any check. Those denials cost Redis
2 calls in 10 seconds, both of them plan re-reads, because the deny cache answers locally. At a fixed
10,000 calls a second a denial took 0.24 ms at the median and 0.61 ms at p99.
Table 5.3 shows the other case, many customers.

*Table 5.3: One instance over 10,000 and 1,000,000 customers.*

| | 10,000 customers | 1,000,000 customers |
| --- | --- | --- |
| customer rule | 38,201 checks/s | 28,365 (−26%), 0.89 plan reads per check |
| leased rule | 72,902 checks/s | 47,320 (−35%), 0.62 refills per check, 224 MB of leases |

**A million customers.** Redis memory per active customer is about 420 bytes: a plan of 171 bytes, plus
a daily counter and a burst bucket of 112 each. Uniform keys over a million customers are the hard case
for both caches: a customer's next call comes after its plan entry has expired, and a lease is used
about once. Skewed traffic, measured in 5.6, keeps both warm.

## 5.6 Strict against leased, and scaling

**Setup** (`matrix_2026-10-24.md`). The matrix crosses the engines (no limiter, strict, leased at three
chunk caps, and the customer check) with 1, 2 and 4 instances and three key distributions: uniform over
a million keys, Zipf over a million keys with exponent 0.99, as YCSB uses [6], and one hot key. The
load is a closed loop at 192 calls in flight in all, 5 runs per cell. None of the 240 runs had a failed
call.
Table 5.4 gives the throughput.

*Table 5.4: Checks per second on one instance, median of 5 runs (p99).*

| Engine | Uniform, 1M keys | Zipf 0.99, 1M keys | One hot key |
| --- | --- | --- | --- |
| gRPC alone | 82,704 (5.5 ms) | | |
| strict | 42,065 (13.2 ms) | 40,571 (12.6 ms) | 18,386 (20.3 ms) |
| leased, cap 1% | 42,073 (12.6 ms) | 62,679 (7.2 ms) | 82,923 (6.0 ms) |
| leased, cap 5% | 38,984 (15.7 ms) | 66,931 (6.9 ms) | 95,605 (4.1 ms) |
| leased, cap 10% | 33,885 (17.9 ms) | 67,459 (6.9 ms) | 95,913 (3.9 ms) |
| customer check | 25,867 (15.7 ms) | 31,519 (13.2 ms) | (depends on its state, below) |

**Leases pay exactly where keys repeat.**
- **Uniform keys over a million:** a run makes about 600,000 checks, so a key is seen less than once,
  nearly every check misses its lease, and leased equals strict.
- **Zipf:** leases add 55% to 66% and halve p99.
- **One hot key:** they reach 4.5 to 5.2 times strict, as fast as gRPC with no limiter within noise. The
  strict path is bound there by one connection, not by Redis: one instance sends a key's calls through
  one client, and two instances reach 46,283 on the same master.
- **The chunk cap:** a larger cap is a little faster on repeated keys, because it needs fewer
  refills. That is the price of the tighter bound of 5.4.

**The customer check on one hot key** depends on the customer's state: 14,365 checks a second while it
was over its burst, every call a script on one master, and 84,106 to 90,754 once it was out of quota,
answered by the deny cache. Section 5.14 shows the first number after the burst flood was also refused
locally.

**Instances.** The instances share the 192 calls in flight and 6 server CPUs, so on one laptop more
instances cannot add capacity. Two beat one on most cells (gRPC alone: 82,704 to 108,946), because one
process does not fill its CPUs; four lose again (98,419). The customer check loses most from 1 to 4
instances, 28% against strict's 12%, probably because each instance has its own plan cache.
Table 5.5 gives the latency at fixed arrival rates.

*Table 5.5: p99 latency at fixed arrival rates, open loop, one instance (`open_loop_2026-10-24.md`).*

| Rule | 10,000/s | 20,000/s | 30,000/s | 40,000/s |
| --- | --- | --- | --- | --- |
| leased `api_default` | 0.58 ms | 1.45 ms | 2.54 ms | 3.30 ms |
| customer check (Pay) | 2.54 ms | 7.84 ms | | |

**One instance under rising concurrency** (`scaling_2026-10-24.md`; Figure 5.2). From 1 to 384 calls in
flight, throughput never fell. The leased engine follows gRPC alone at every point (104,581 against
105,626 checks/s at 384), and the strict engine levels off near 62,500, each check waiting for a Redis
round trip.

![Throughput against concurrency, with USL fits](figures/usl.png)

*Figure 5.2: Throughput of one instance against calls in flight, with Universal Scalability Law fits.*

The Universal Scalability Law [18] does not describe this curve. A least-squares fit matches the plateau
(R² 0.98) but puts the rate at one call in flight at a third of the measured one, and a fit on relative
error misses the plateau by up to 49%. The likely reason is that the law assumes a constant cost per
request, while here the cost per call falls as calls pile up, since gRPC and the Redis client send more
calls per write. So the fit gives no projection beyond the plateau. Little's law [22] holds in all 30
cells: calls in flight ÷ throughput, the mean latency, lies between the measured p50 and p99, so the
load generator's latencies account for the whole time a call is out.

## 5.7 Faults

Each fault is measured before, during and after, with Free, Pay and leased streams at 1,000, 5,000 and
10,000 checks a second (`faults_2026-10-23.md`).
Table 5.6 gives the results.

*Table 5.6: Faults, and what each plan got.*

| Fault | What each plan got | Recovery |
| --- | --- | --- |
| +20 ms on every master (below the 50 ms deadline) | nothing failed; customer checks p50 1.45 → 42.5 ms (two round trips); leased checks 0.61 → 0.64 ms | at once |
| +80 ms on one master | its third of the customers: Free `UNAVAILABLE`, Pay `UNVERIFIED`, at p99 under 4 ms; leases served until dry | within 1 s |
| one master silent (replies lost) | the same | before the next phase |
| every connection killed 5 times in 10 s | 2 to 18 calls followed the policy (those in flight); subscription back in 0.5 s | at once |
| a master killed, replica promoted | a third of the customers got their policy for 4 to 5 s | 4 to 5 s |

No call ended in a gRPC error. The test also found a fault in the design: the Redis client's timeout is
an idle timeout per connection, so before the fix a master 80 ms slow under load was never timed out,
and checks waited about 250 ms with no fallback. Each attempt now has its own deadline (3.7.2).

## 5.8 A noisy neighbour

Other tenants ran at 5,000 checks a second while one tenant sent 20,000 a second
(`noisy_neighbour_2026-10-23.md`).
Table 5.7 shows what the others noticed.

*Table 5.7: One noisy tenant and everyone else.*

| Noisy tenant | Others' p99 | Redis calls a second on its master |
| --- | --- | --- |
| none | 4.5 ms | 3,319 |
| over its daily quota | 14.4 ms | 3,319 |
| over its burst, within quota | 31.4 ms | 25,233 |

The others' answers stayed correct in every run. Over quota, the flood cost Redis nothing; the latency
rise is shared CPU on the laptop. Over burst, each call ran the burst script. This was the isolation gap
of the measured version, and the reason for the local burst denial of 3.6.1, measured in 5.14.

## 5.9 Ablation

Each run switches one mechanism off and compares it with the full system in alternating runs, on the
workload where it should matter (5 runs each, one instance, Zipf keys; `ablation_2026-10-24.md`).
Table 5.8 gives the change.

*Table 5.8: Throughput without each mechanism.*

| Mechanism | Workload | Full system | Without it | Change |
| --- | --- | --- | --- | --- |
| lease | `api_default`, 1M keys | 73,172 checks/s, p99 6.05 ms | 51,434, 8.55 ms | **−29.7%** |
| deny cache | Free customers out of quota | 98,128, 3.92 ms | 34,706, 13.78 ms | **−64.6%** |
| plan cache | Pay customers | 42,232, 10.17 ms | 34,148, 11.09 ms | **−19.1%** |
| early refill | `api_default`, 1M keys | 74,571, 5.79 ms | 73,927, 5.79 ms | noise |
| adaptive chunk | same | 73,715, 6.05 ms | 74,768, 5.79 ms | noise |
| cache-line alignment | same | 73,208, 6.05 ms | 74,904, 6.05 ms | noise |
| batcher (on, against the default off) | strict path | 51,457, 7.84 ms | 50,984, 8.93 ms | noise |

The lease, the deny cache and the plan cache carry the throughput. The other four have no measurable
effect on one instance's throughput, which is not what most of them are for: early refill serves latency
when a lease is about to run dry, and the adaptive chunk limits stranded tokens. Alignment is 14 times
faster in a microbenchmark at 16 threads, but in the server each check also pays for gRPC, which hides
it. The batcher stays off.

A first run of the deny cache measured nothing, because a Free customer's burst of 2 a second cannot
reach its quota of 200 within a run. The run above starts every Free customer out of quota: an ablation
is only as good as its workload.

## 5.10 Profiling and speed-ups

The build was profiled with `perf` under the closed loop on one instance (`profile_2026-10-24.md`), and
drawn as a flame graph [12] in Figure 5.3.
Table 5.9 sums the time by category.

*Table 5.9: Self time by category under load (perf, 10 s).*

| Self time | Leased rule (75,289 checks/s) | Customer rule (39,933) |
| --- | --- | --- |
| gRPC | 53.3% | 39.6% |
| allocation | 15.9% | 20.3% |
| Redis client | 4.3% | 8.6% |
| the limiter's own code | 4.1% | 6.3% |

![Flame graph of the leased rule under load](figures/profile_leased.png)

*Figure 5.3: Where a leased check's CPU goes. Each bar is a function, its width the share of samples.*

**The limiter's own code is a small part of the cost.** gRPC takes the largest share, plus most of
the allocation and all the locks. So the remaining speed-up on the leased path lies in fewer gRPC calls
per check, not in the engine: `CheckBatch` with 10 checks per call reached 400,187 checks/s on one
instance, 5.5 times single calls on the same workload.

**The one large finding came from the same method:** abseil's mutex deadlock detection, running in
gRPC's own threads. Switching it off raised the leased rule from 72,097 to 89,743 checks/s (+24.5%), the
customer rule from 36,469 to 41,654 (+14.2%) and gRPC alone from 74,733 to 91,154 (+22.0%), in medians
of 5 alternating runs (`verification_and_speedups_2026-10-23.md`).

**Smaller results.** The lock-free deadline queue took a Redis call through the resilient layer from 448
to 214 ns. Link-time optimisation, a larger glibc thread cache and jemalloc changed throughput within
noise, so none is adopted. Redis Functions ran the same script at the same rate as `EVALSHA`.

## 5.11 Extrapolation to 1,000,000 checks per second

This section applies the model of Section 3.8 to the October measurements. The result is a
**projection**, not a measurement.
Tables 5.10 and 5.11 give the machines it asks for.

*Table 5.10: Redis masters at 1,000,000 checks per second, for traffic of one kind of check only.*

| All checks are | Redis calls per check | Calls/s | Masters at 120,000 calls/s |
| --- | --- | --- | --- |
| a leased rule, hot keys (10k active) | 0.017 | 17,000 | 1 |
| a leased rule, 1M keys (Zipf) | 0.217 | 217,000 | 2 |
| customer checks, enterprise plans (quota leased) | 1.017 | 1,017,000 | 9 |
| customer checks, Free and Pay, plans cached | 2 | 2,000,000 | 17 |
| customer checks, Free and Pay, worst case for the plan cache | 2.89 | 2,890,000 | 25 |

*Table 5.11: Limiter instances at 1,000,000 checks per second.*

| Operating point | Checks/s per instance | Instances |
| --- | --- | --- |
| leased rule, saturated (p99 about 7 ms) | 67,459 | 15 |
| leased rule, p99 below 2 ms (goal G6) | 20,000 | 50 |
| leased rule, CheckBatch of 10 | 400,187 | 3 |
| customer check, saturated (p99 about 13 ms) | 31,519 | 32 |
| customer check, at a rate answered in full (p99 7.8 ms) | 20,000 | 50 |

A real mix of traffic lies between the rows. Leased rules are cheap in Redis and bound by gRPC: one or
two masters serve them even when a million keys are active, and batching ten checks per call cuts the
instances to three. The customer check is bound by Redis. December's combined script halves its calls
but not its work: Redis's CPU time per check fell by a sixth, from 60 to 50 µs (5.14), so the 17 masters
are an upper estimate for the present version.
Table 5.12 puts a price on three deployments.

*Table 5.12: Monthly cost at 1,000,000 checks per second (estimate).*

| Deployment | Instances | Masters (+ replicas) | Per month | Per billion checks |
| --- | --- | --- | --- | --- |
| leased rule, p99 below 2 ms | 50 | 2 (+2) | $13,670 | $5.20 |
| leased rule, CheckBatch of 10 | 3 | 2 (+2) | $1,421 | $0.54 |
| customer checks, Free and Pay, answered in full | 50 | 17 (+17) | $18,466 | $7.03 |

The cost uses AWS's on-demand prices as listed by instances.vantage.sh on October 24, 2026: $0.357 an
hour for a c7i.2xlarge (8 vCPU) per limiter instance and $0.219 for a cache.r7g.large per Redis master or
replica. Most of it is limiter instances, that is, gRPC calls.

**Assumptions.** Each is a way the estimate can be wrong.
- *A server instance does what a laptop instance does.* On the laptop the load generator, the limiter
  and Redis compete for the same cores, which should make the estimate pessimistic, but only one shared
  VM was measured (5.13.1).
- *Instances scale linearly.* They share nothing but Redis, which makes it plausible. Testing it needs
  one host per limiter.
- *A master absorbs 120,000 script calls a second,* spread evenly over the masters. This was measured
  with the token-bucket script on the laptop; the quota script does more work.
- *The network is a loopback.* A real network adds its round trip to every Redis call. Leases hide it
  from most checks; the customer check does not.

## 5.12 Merchants

The October evaluation (`p4_merchants_2026-10-28.md`) used the limiter with merchants switched on and
the management API. The November repeat of tenant isolation, competing load and billing is in 5.13.

**Isolation (G10).** Two merchants each had a customer named `cust-1`, on a plan of 5 calls a day. All
nine checks passed. A's customer was refused after its 5 calls, while B's was untouched. Each merchant's
API showed only its own usage, and A's management key could neither see nor change B's customers. Calls
naming `shop-b|cust-1` under A's API key did not reach B's customer. An unknown key, and a revoked one,
were refused at once. With a planted bug that put every merchant's customers in one namespace, four of
the nine failed; the other five are decided by the API and the key index, which the bug does not touch.

**A noisy merchant (G10).** Another merchant's 1,000 Pay customers ran at 5,000 checks a second while the
noisy merchant sent 20,000 calls a second to one customer. Redis calls are counted over all three
masters.
Table 5.13 gives the result for each kind of flood.

*Table 5.13: A noisy merchant and another merchant's customers (medians of 3 runs).*

| Noisy merchant's flood | Others' p50 | Others' p99 | Redis calls a second |
| --- | --- | --- | --- |
| none | 1.12 ms | 4.66 ms | 10,135 |
| unknown API key | 2.14 ms | 14.39 ms | 10,115 |
| over the operator's check rate | 1.65 ms | 3.76 ms | 10,281 |
| over its own capacity | 1.65 ms | 3.44 ms | 11,575 |
| over its customer's daily quota | 1.72 ms | 6.32 ms | 10,136 |
| over its customer's burst, within quota | 2.23 ms | 16.38 ms | 30,144 |

The others' calls were all answered and allowed, 50,000 of 50,000 in every run. Four of the five floods
cost Redis little or nothing, and the others' latency rose only where the limiter's CPU, shared with
the load generators, answered 20,000 more calls a second. A flood over a customer's burst cost Redis one
script per call, the gap of 5.8. In one of its three runs, 75 of the others' calls were answered by their
plan's failure policy instead of a counted decision. The operator's check rate removed that load, and
since December the instance refuses such calls itself (5.14).

The first runs of this test also found that a flood over a merchant's capacity cost two Redis calls per
refused call: the customer's burst script, then the return of its token. The call is now refused from
the lease alone. In three alternating runs this took Redis from 42,342 to 12,489 calls a second and the
others' p99 from 44.4 to 14.4 ms (medians), with no measurable cost on other checks.

**The latency of a change (G11).** Two limiters served a background load of 10,000 checks a second.
Changes were made through the management API, and both limiters were then checked in turn until each
answered with the change. The customers were one with a leased quota of 1,000,000 a day and one held by
the deny cache.
Table 5.14 gives the times.

*Table 5.14: From the API's answer to both limiters enforcing a change (30 trials each).*

| Change | p50 | max | API call and propagation, max |
| --- | --- | --- | --- |
| suspend, resume | 2.19, 3.16 ms | 2.86, 4.02 ms | 13.3 ms |
| quota down (a leased quota), up | 3.74, 3.21 ms | 5.82, 4.92 ms | 15.9 ms |
| boost on (a customer denied), off | 4.09, 4.02 ms | 6.57, 5.52 ms | 14.9 ms |
| the merchant's capacity on, off | 1.20, 2.24 ms | 5.77, 4.93 ms | 14.6 ms |

Every change applied within 16 ms, the API call included, against a goal of 1 s. Once the API answered,
neither limiter answered under a customer's old terms. A capacity change gave 1 or 2 old answers in 10
of 60 trials, since it reaches the limiters by a reload of the merchant table rather than a cache drop.

**The spending cap (G13).** The property tests ran 2,000 seeds per configuration, 571,482 checks each,
every answer equal to a model of the rules, with about 10,030 answers of billed overage per
configuration. The leased quota test found Redis granting nothing beyond the cap in 8,146 days. A bug
planted in the script's transcription, letting billed overage go one call past the cap, failed all four
model tests at seed 2.

**Capacity and priority (G14).** A merchant set a capacity of 1,000 calls a second, 30% of it reserved
for plans with a fee. A Free flood arrived at 5,000 a second, and paying customers asked for 100 to 600
a second.
Table 5.15 shows whose calls were admitted.

*Table 5.15: Calls admitted a second under a Free flood (medians of 3 runs, 10 s each).*

| Load | Free | Paid admitted / asked | Total |
| --- | --- | --- | --- |
| 1 limiter, paid 100 a second | 686.6 | 100.0 / 100 | 786.6 |
| 1 limiter, paid 300 a second | 656.4 | 300.0 / 300 | 956.4 |
| 1 limiter, paid 600 a second | 624.7 | 378.5 / 600 | 1,003.2 |
| 2 limiters, paid 300 a second | 654.9 | 300.0 / 300 | 954.9 |

The capacity held: at most 1,003.2 calls a second over 10 s. A property test checks every window from
1 ms to 4 s against the capacity plus N × C, over 2,000 seeds; the fullest window reached 91% of its
bound. Free calls never took the reserve. Paying customers who asked for at most the reserve lost no
call; asking for 600, they got the 300 of the reserve plus about 78 from the shared part, where they
compete with the Free calls.

**Many merchants.** With 10,000 merchants of 100 customers each, Redis held 193 bytes a customer, the
merchants' data included. A limiter loaded the 10,000 keys and answered within 0.10 s of starting, used
118 MiB, and served 25,749 calls a second with a random merchant and customer on each call, where nearly
every call paid a plan read besides its scripts. A new merchant's key worked 36.7 ms after it was
announced.
Table 5.16 compares the throughput with and without merchants.

*Table 5.16: The cost of tenancy: the customer rule over 10,000 Pay customers (5 alternating runs each).*

| Variant | Checks a second, median (range) | Difference | p99 |
| --- | --- | --- | --- |
| without tenancy | 36,009 (31,631 to 38,240) | | 13.78 ms |
| with tenancy | 36,760 (25,243 to 37,483) | +2.1% | 11.59 ms |
| with tenancy, a capacity and a check rate | 34,614 (30,529 to 37,383) | −3.9% | 14.39 ms |

**Tenancy costs less than this setup can measure:** the differences are inside the laptop's noise. The
API key costs a hash-map lookup in the thread's cache, and each of the merchant's buckets a lease hit.

**The portal.** A headless browser drove every action of the portal against the API, and all 22 checks
passed.

## 5.13 November validation

### 5.13.1 Open-loop baseline on Ubuntu

On November 24 the load generator, one limiter and three Redis 7.0.15 primaries shared one Ubuntu
24.04 VM with four Intel Xeon 6975P-C vCPUs (`stable_linux_2026-11-24.md`). A 65 s preflight checked the
clock, and over the 577 s session its offset changed by at most 0.094 ms. Each workload used 10,000
keys and 12 gRPC channels, with five repetitions of 10 s warm-up and 30 s measurement. Latency was
measured from scheduled send to reply.
Table 5.17 gives the medians.

*Table 5.17: November open-loop baseline, medians of five runs.*

| Rule | Completed checks/s | p50 | p99 | Limiter / Redis CPU (cores) | Peak memory, limiter / Redis |
| --- | --- | --- | --- | --- | --- |
| Leased `api_default` | 20,000 | 0.140 ms | 0.215 ms | 0.92 / 0.02 | 42.0 / 49.8 MiB |
| Full Pay `customer` | 5,000 | 0.332 ms | 0.490 ms | 0.78 / 0.43 | 38.2 / 50.7 MiB |

Both workloads met G6, a p50 of 0.50 ms and a p99 of 2 ms, at these rates. Across 3,750,000 scheduled
checks there were no gRPC errors, skipped sends, unanswered checks or unverified decisions. The October
laptop's full Pay check at 5,000/s had a median p99 of 1.88 ms; the two environments are separate
operating points, and their difference says nothing about the code.

### 5.13.2 Tenant isolation and competing load

All nine isolation checks passed again (`tenant_isolation_2026-11-24.md`). On the same Ubuntu VM, five
pairs of runs alternated a flood with and without a cap. Tenant A sent 20,000 checks/s to one customer.
Tenant B sent 5,000 checks/s across 1,000 Pay customers. The capped case set A's check rate to 100
checks/s.
Table 5.18 gives the latency of tenant B.

*Table 5.18: Tenant B under the same flood, with and without a cap on tenant A.*

| Tenant A | B's p99, median (range) | B's verified allows / scheduled | Redis commands, median |
| --- | --- | --- | --- |
| Uncapped | 1.961 ms (1.878 to 1.961) | 250,000 / 250,000 | 335,650 |
| Capped | 0.861 ms (0.861 to 0.939) | 249,991 / 250,000 | 114,649 |

Tenant B's p99 fell in every pair, by 56.1% at the median, and Redis commands fell by 65.8%. The load
generator's own lag also fell, so the latency result includes scheduling effects on the shared VM. Nine
gRPC `UNAVAILABLE` errors occurred, all in one capped repetition. They are transport errors, not the
limiter's own `UNAVAILABLE` decisions, which travel inside an `OK` response. A follow-up ran the capped
workload 15 times on a second clock-checked VM with a trace of the TCP connections: tenant B completed
750,000 checks without an error. The cause of the nine errors remains unknown.

### 5.13.3 Billing reconciliation during Redis failover

The billing test (G12) used two limiters and a disposable Redis cluster with one replica per primary and
AOF synced every second, on the laptop (`billing_failover_2026-11-24.md`). One merchant with 40 postpaid
customers sent 1,500 calls/s for 20 s under a fail-closed policy. The gateway reused each request id on
up to six attempts. In two trials a primary was killed after eight seconds and its replica promoted. The
audit compared the gateway's final decisions, the quota counters, the usage events and the invoice
previews for every customer.
Table 5.19 gives the counts.

*Table 5.19: Billing reconciliation by trial.*

| Run | Requests | In plan | Billed overage | No decision after six attempts | Customers with discrepancies | Invoice total |
| --- | --- | --- | --- | --- | --- | --- |
| Control | 29,997 | 6,000 | 23,997 | 0 | 0 | $772.02 |
| Seed primary stopped | 29,992 | 6,000 | 23,110 | 882 | 0 | $771.57 |
| Other primary stopped | 29,992 | 6,000 | 23,681 | 311 | 0 | $771.85 |

All four records agreed for every customer in all three trials, as they had in October. Of the requests
in the fault trials, 3,688 received a decision after retrying, and 1,193 exhausted their retries without
a decision or a charge. Agreement in these trials is not a proof: Redis replication is asynchronous, so
a promoted replica can still lack a write that the failed primary acknowledged.

## 5.14 December: one round trip per customer check, and a first application

### 5.14.1 Burst and quota in one script

The evaluation had shown two costs of the customer check: two Redis round trips per call (5.6), and one
script per call for a customer flooding over its burst (5.8, 5.12). In December the two scripts became
one (`lua/customer.lua`, 4.2), and the deny cache learned to refuse a customer over its burst (3.6.1).
The versions before and after were compared in 80 alternating runs on the laptop, one instance, 192
calls in flight (`customer_path_2026-12-27.md`). No call failed.
Table 5.20 gives the results.

*Table 5.20: Customer checks before and after (medians of 5 runs).*

| Workload | Checks a second | p99 | Scripts a second in Redis |
| --- | --- | --- | --- |
| 10,000 Pay customers, uniform | 30,842 → 39,144 (+27%) | 13.19 → 11.59 ms | 61,073 → 37,797 |
| 10,000 Pay customers, Zipf | 35,484 → 47,430 (+34%) | 13.19 → 9.74 ms | 53,635 → 24,021 |
| 10 enterprise customers | 45,575 → 63,127 (+39%) | 9.33 → 7.19 ms | 45,611 → 24,890 |
| one Pay customer over its burst | 17,345 → 80,036 (4.6 times) | 19.48 → 4.87 ms | 17,047 → 35 |

The paths that were not changed, a leased rule and a customer out of quota, stayed within noise. Under
uniform keys Redis's CPU time per check fell from 60 to 50 µs and the limiter's from 100 to 82 µs.

**The noisy neighbour again.** The test of 5.8 was repeated with both versions, three alternating runs
each. With one tenant flooding over its burst, the others' p99 fell from 21.25 to 4.66 ms and the calls on
its master from 25,203 to 1,728 a second, the level without a flood. One of the three runs still reached
16.4 ms, from CPU shared on the laptop.

**What it changes in behaviour.** A customer check that times out is no longer retried, because the
combined script also counts the quota; the plan's failure policy applies at once. And during a Redis
outage, a customer already over its burst stays refused until its bucket could hold the call again.

**Correctness.** A test runs the combined script beside the separate ones on random calls and compares
every answer and the state left in Redis. The property tests ran again on the new path, and ten faults
planted in the scripts and engine were caught.

### 5.14.2 The service under a small application

The last test asks whether someone else could use the service. A small paid API, which turns text into
the part of a web address, was written with only what a merchant receives: the limiter's address and
check key, the management API's address and management key, and the protocol file. It signs users up,
maps them to customers on a Free and a monthly paid plan, checks each call, and shows users their usage.

**It worked.** A script played the users and the owner, and compared what the application had served with
what the service had counted (`slug_api_2026-12-28.md`). Eight clients of one user with 100 calls a day,
racing, got exactly 100. A new plan applied on the next call, and the invoice billed exactly the 30 calls
beyond the quota. With the limiter or Redis stopped, the application still answered every call, and only
calls made while it was down were free.

An hour of steady traffic followed, at 20 calls a second. The application served 36,300 calls and refused
35,700, without an error, and the service had counted exactly the 36,300. The p99 of each six-minute window
was between 5.7 and 10.0 ms, and memory stayed level: 15.2 MiB for the limiter at the start, 15.3 at the
end. Six Redis calls missed their 50 ms deadline, probably in short pauses of the laptop. Four of them were
checks, which the plan's policy served as `UNVERIFIED`. The counts agree, so Redis had counted them and
only its replies were late (3.7.1).

**What the application found.** Using the service from outside showed what its own tests had not:
- *A client could be slow to notice that the limiter was back.* gRPC waits longer after each failed
  connection. After an outage of 120 s, a client needed 38.0 s to reach a limiter that was already
  answering. With the delay capped at one second it needed 0.4 s. The cap is now in every client of the
  repository and in the instructions to merchants.
- *A limiter that hangs costs more than one that is down.* A stopped limiter refuses the connection at
  once, while a frozen one costs every call its full deadline, 200 ms in this application. The deadline
  is therefore part of the instructions, not an option.
- *A refused call is invisible to the merchant.* The portal shows admitted calls only, and neither it
  nor the usage shown to a customer includes calls served as `UNVERIFIED` during a Redis outage.

## 5.15 Discussion and threats to validity

- **Shared hosts.** Every performance test placed the load generator, the limiter and Redis on one
  machine. Shared CPU and loopback traffic limit what the results say about production latency and
  capacity. The 20 ms injection (5.7) is a controlled fault, not a network. Separate-host runs were
  prepared, with a kit that starts the machines on AWS, but the account was not allowed to start them;
  scaling over 1, 2 and 4 hosts remains unmeasured.
- **Clock.** The lease proof and the October bounds rely on Redis time advancing in line with elapsed
  time. The November clock steps on WSL2 expose the limit of that assumption (5.4). In December the
  likely cause was found: two time services set that clock and disagreed, because Windows itself was
  not synchronised. The monotonic clock there also ran 2% to 9% slow, so comparisons are between
  versions run in turn in one session, never between days.
- **Workload.** Uniform and Zipf keys are synthetic, and no production trace was replayed. The
  property tests' Redis is a transcription of the scripts, which are tested separately against a real
  Redis.
- **Isolation and recovery.** One capped flood run produced nine transport errors whose cause is
  unresolved (5.13.2). Billing agreement was observed in the tested failovers; durable accounting across
  an asynchronous promotion is not proven (5.13.3).
- **Merchant scope.** Changes and capacity were tested on at most two limiter instances, with the wider
  capacity bound supported by the property tests. The merchant tests of 5.12 were not repeated after
  December's change.
- **Independence.** The tests were written by the author of the system, and a model can repeat its
  author's mistake, as one did until December (5.2). Planted bugs, reference models written apart from the
  engine and published scripts make the results checkable by others.
