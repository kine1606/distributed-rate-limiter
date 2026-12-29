# Defense sheet: results through December 28, 2026

Use this sheet alongside `Thesis_Defense_Brief.docx`. Chapter 5.13 reports the November baseline,
isolation and billing results, 5.14 December's change and the first application. Chapter 6 records which
claims still need validation.

## Numbers to know by heart

| Number | What it is | Status and source |
| --- | --- | --- |
| 1,000,000 checks/s | cluster-wide goal | **Projection.** 15 to 50 limiter instances for leased rules, depending on the latency target, and at most 17 Redis masters for cached-plan customer checks (October's two scripts a check; December's one does the same work in 5/6 of the CPU). Multi-host capacity is open (5.11). |
| 0.140 / 0.215 ms | leased `api_default` p50/p99 at 20,000 checks/s | Both G6 targets met at this rate on one clock-checked Ubuntu 24.04 VM (5.13.1). |
| 0.332 / 0.490 ms | full Pay `customer` p50/p99 at 5,000 checks/s | Both G6 targets met at this rate on the same VM. The October laptop p50/p99 at 5,000/s were 0.94/1.88 ms (5.6, 5.13.1). |
| 3,750,000 checks | combined Ubuntu baseline | Each workload used 10,000 keys and five 30 s measurements after 10 s warm-up. Zero gRPC errors, skipped sends, unanswered checks or unverified decisions. [November baseline](evidence/stable_linux_2026-11-24.md#p0-open-loop-baseline) |
| 200 / 2,000 a day | Free and Pay quotas | design (`tools/plans.sh`) |
| 2 and 20 tokens/s | Free and Pay burst limits, burst 2 and 20 | design |
| 10% grace (200), cap +1,000 | overage of the grace and cap plans | design |
| 00:00 UTC by Redis's clock | daily reset | design; tested end to end on two instances |
| N × C | bound on burst over-admission when Redis time advances with elapsed time | October medians 34.7 / 189.0 / 381.4 tokens against 40 / 200 / 400. November WSL2 clock steps invalidated the assumption. Separate-host test pending (5.4). |
| 10% | default chunk cap (`lease_chunk_pct`) | a bigger cap is a little faster where keys repeat (matrix) and looser (bound) |
| off | the batcher | **changed from the brief**: measured, no gain; the 200 µs timer cost 130 µs at p50 (`results/2026-10-18_batcher`) |
| 50 ms | deadline of each Redis attempt | **changed from the brief's 5 to 10 ms**: the client's own timeout is per idle connection, so each attempt has its own deadline |
| 20 failures, 500 ms | breaker: opens after 20 in a row, probes after 500 ms | one breaker per 256 of the 16,384 slots |
| 16,384 | Redis Cluster hash slots | a customer's keys share one slot by hash tag |
| 3 masters | test cluster | 3 + 3 replicas for fault tests |
| 64 bytes | lease alignment | 14 times faster per-thread counters at 16 threads (microbenchmark); within noise in the whole server (ablation) |
| 364 CTest entries | December release regression | All passed: 294 unit and property tests, 47 script tests, 22 integration tests, and one Python tool suite. AddressSanitizer passes them too; ThreadSanitizer reports nothing (22 gRPC tests skipped). (4.8) |
| +27%, +34%, +39% | customer checks a second after burst and quota became one script: uniform, Zipf, enterprise | 80 alternating runs on the laptop. [December record](evidence/customer_path_2026-12-27.md), Table 5.20 |
| 17,047 → 35 scripts/s | one customer flooding over its burst, before and after the local refusal; its throughput 17,345 → 80,036 checks/s | Table 5.20 |
| 21.25 → 4.66 ms | other tenants' p99 during that flood, before and after | 5.14.1 |
| 42,065 checks/s | one instance, strict, uniform keys | matrix, pinned (Week 2's ghz baseline: 25,301) |
| 67,459 / 95,913 / 400,187 checks/s | one instance, leased: Zipf keys / one hot key / `CheckBatch` of 10 | matrix and its CheckBatch section |
| 82,700 to 91,200 checks/s | gRPC alone, one instance | the ceiling of any limiter on this laptop |
| 99.06% | lease hit ratio, Week 2 load | `results/2026-10-18_week3_gate` |
| about 120,000/s | script calls one master absorbs | Week 1 spike (360,000 on 3 masters); FCALL = EVALSHA |
| 4 to 6% | the limiter's own code in the CPU profile | gRPC 40 to 53%, allocation 16 to 20% (`profile_2026-10-24.md`) |

## Merchants (Phase 2): numbers to know

October evidence is in Chapter 5.12. The November isolation and failover repeats are in Chapter 5.13.

| Number | What it is | Source |
| --- | --- | --- |
| `<merchant>\|<customer>` | how merchants are kept apart: every key, lease and denial below the service | 3.9.2 |
| 9 of 9 | access and namespace checks passed again in November. The October planted shared namespace failed four checks. | [November isolation audit](evidence/tenant_isolation_2026-11-24.md#data-and-permission-isolation), 5.12 |
| 10,135 → 30,144 Redis calls/s | another merchant's flood over one customer's burst in October; with the operator's check rate: 10,281. Closed in December (above; the merchant test itself was not repeated) | Table 5.13 |
| 1.961 → 0.861 ms | median tenant B p99 across five November Ubuntu pairs at 5,000 checks/s while A sent 20,000/s. Capping A reduced B's p99 by 56.1% and Redis commands by 65.8%. | [Paired flood comparison](evidence/stable_linux_2026-11-24.md#paired-tenant-flood), Table 5.18 |
| 9 gRPC errors, then 0 of 750,000 | all nine `UNAVAILABLE` errors occurred in one capped repeat. The 15 traced repeats on a second VM did not reproduce them. | [Diagnostic repeat](evidence/stable_linux_2026-11-24.md#capped-error-trace), 5.13.2 |
| 42,000 → 12,400 Redis calls/s | a flood over a merchant's capacity, before and after the early refusal found by this test | 5.12 |
| 6.6 ms | a change (suspend, quota, boost, capacity) in force on both of two limiters after the API answered; 16 ms with the API call (G11: 1 s) | Table 5.14 |
| 0 discrepancies across 40 customers | final gateway decisions, quota counters, usage logs and invoice previews reconciled in all three November trials, including two primary promotions (G12). | [November billing audit](evidence/billing_failover_2026-11-24.md#results), Table 5.19 |
| 1,193 requests | exhausted six attempts in those two fail-closed trials (882 and 311), with zero unverified decisions. | Table 5.19 |
| seed 2 | where a planted bug letting overage pass the cap by one call is caught (G13) | 5.12 |
| 1,003 of 1,000/s | the most a capacity of 1,000 admitted; Free kept to 687 of its 700; paying customers kept the reserve (G14) | Table 5.15 |
| 193 bytes | Redis memory per customer, 10,000 merchants of 100 customers | 5.12 |
| 25,749 calls/s | one limiter, a random merchant and customer per call, a million customers | 5.12 |
| 37 ms | a new merchant's key working after it is announced, with 10,000 loaded | 5.12 |
| +2.1%, −3.9% | tenancy, and tenancy with a capacity and check rate, against none: within the ±10% noise | Table 5.16 |

## P5 and security (2026-10-31): numbers to know

| Number | What it is | Source |
| --- | --- | --- |
| day 1 to 28 | a customer's billing day when the merchant bills from subscription dates (29th to 31st: the 28th); 1 is the calendar month | 3.9.6, `lua/quota.lua` ARGV 10 |
| 87,620 | property-test checks on plans billed from a subscription day, 547 of them crossing that day | `docs/PRODUCT_PLAN.md` P5 |
| 1, 3, 7 days | when a declined charge is retried; the customer is suspended only after the last | 3.9.6 |
| 5 minutes | how old a provider's signed webhook may be before it is refused; each event acts once | `control/README.md` |
| 20 a minute | failed sign-ins allowed per address before `429` | 3.9.5 |
| 7 findings | the 2026-10-31 security review of Phase 1: 3 medium (key with a hash tag, open default address, no Redis password), 4 low; all fixed and tested | `docs/security_review_phase1_2026-10-31.md` |

## The brief's questions, with the evidence

| Question | Answer in one line | Evidence |
| --- | --- | --- |
| Why not AWS API Gateway, Kong or Envoy? | Their limits are per key and approximate; none bills daily quotas exactly with request ids and overage. Envoy's service was measured on the same laptop | `ceiling_and_envoy_2026-10-19.md`, Chapter 2 |
| Who would use this? | Sellers of API access by plan: AI models, SMS and OTP, maps and data | Chapter 1 |
| How do you prove the quota is exact? | Atomic scripts; 20 of 20 runs on four instances exact; 22.6 M checks equal to a model; 10 of 10 planted bugs caught | 5.2 |
| Did your tests miss anything? | Yes. A last review found three faults: a refused large call blocked smaller ones, a clock stepping back over midnight reopened the day, and a failed key reload was not repeated. The model shared the first mistake. All three are fixed, each with a test that fails without the fix | 5.2, [December review](evidence/limiter_review_2026-12-29.md) |
| Midnight with two instances at once? | One script resets the counter by the master's clock; the new end-to-end test sees exactly one reset | 5.3, `plan_change_it.cc` |
| Upgrade while requests are in flight? | Applied on the next call on every instance, 22 ms after the admin tool; usage kept | 5.3 |
| A retried request that succeeded? | Same request id within 5 minutes: the stored answer, not counted again; 9,608 duplicates counted once | 5.2 |
| When does the lease bound hold? | Each instance holds at most C tokens and Redis must refill at the configured rate over real time. October's highest cap gave a median 381.4 against 400 tokens. Wall-clock steps can produce early refills. | 3.5.3, 5.4 |
| Did you measure 1 million checks/s? | It is a capacity projection. The 1/2/4-instance matrix shared CPUs and the Ubuntu run measured two fixed rates on one VM. The next test uses separate hosts. | 5.11, 5.13.1, 6.3 |
| Where does the time go in one check? | gRPC 40 to 53% of the CPU, allocation 16 to 20%, the limiter 4 to 6%; a leased check p50 0.21 ms at 10,000/s | 5.10 |
| Why p99 over the average? | A gateway call waits for the slowest check it makes; tails decide timeouts. The latencies are measured open loop, from each call's scheduled time | 5.6 |
| Was the load generator the bottleneck? | ghz was (Week 3), so a C++ generator replaced it. It is pinned to other cores; Little's law holds in all 30 cells; send lag p99 at most 0.51 ms | 5.6 |
| A Redis master dies? | In October, its slots followed the configured policy for about 4–5 s. In the two November fail-closed billing trials, 1,193 requests exhausted retries, and all customer accounting records agreed. | 5.7, 5.13.3 |
| Could retries make an outage worse? | Retries only on timeouts, never for quota, at most two, jittered, and counted by the breaker, which stops calls after 20 failures | 3.7, 4.6 |
| Leased tokens when an instance restarts? | A clean stop returns them (`return_lease.lua`); a crash loses them, which is stricter, never looser | 3.5, `DESIGN.md` 8 |
| What did the Ubuntu VM add? | Clock-checked fixed-rate latency for both paths, and a within-session tenant-cap comparison. The load generator, limiter and Redis shared the VM. | 5.13, 6.3 |
| Why drop the sliding window? | **It was not dropped:** `lua/sliding_window.lua` (a sliding-window counter, O(1) state) serves `login_attempts`, exactly | `config/rules.yaml` |
| What next? | Measure multi-host scaling and the lease bound, keep tracing the capped flood, and reconcile acknowledged requests through promotion with measured replica lag. | 6.3, [validation procedure](../EVALUATION.md#pending-validation) |
| Can one merchant see or slow another? | Customer namespaces and permissions passed 9/9. Since December a flood over any limit is refused in the instance's memory; merchants still share its CPU. The tenant cap reduced B's p99 by 56.1% in the paired runs, with nine errors in one capped repeat. | 3.9.2, 5.13.2 |
| Why trust the invoice? | The quota script updates billable totals atomically with the decision. Four accounting records reconciled in all three November trials. Asynchronous promotion can still lose an acknowledged update. | 3.9.6, 5.13.3, 6.2 |
| What if a paying customer has an emergency? | Postpaid: past its quota it is admitted as billed overage up to a spending cap (its burst limit and the merchant's capacity still apply); or a boost, or a top-up | 3.9.4 |
| What stops a merchant's backend being flooded? | Its capacity, a leased bucket; a reserve for plans with a fee; Free calls refused first | 3.9.7, 5.12 |
| Are card numbers stored? | No: the API refuses them; only the payment provider's customer id is kept | 3.9.6 |
| A customer upgrades mid-month: what do they pay? | The fee prorated by time: each fee for the part of the month it was in force; the change is recorded with Redis's time | 3.9.6 |
| A payment fails? | Retried after 1, 3 and 7 days, each try its own idempotency key; suspended only after the last. A charge settled later is confirmed by the provider's signed webhook | 3.9.6 |
| How do you know it is secure? | Three review passes, the last finding 7 flaws (a key with `{`/`}` could make paid calls uncounted; the default address was public with no auth; Redis had no password option), all fixed with tests; isolation tests fail with a planted shared namespace | security review, 5.12 |
| Can a call served while Redis fails be billed? | Not if Redis was never reached. If only its reply missed the 50 ms deadline, Redis has counted the call, once, and it was served: 4 of 36,300 calls in the one-hour test | 3.7.1, 5.14.2 |
| Why no client certificates for one API owner? | Caller authentication is `RL_TENANCY=merchants` (API keys) or the network; the limiter warns at start when reachable without it. mTLS is future work | security review |

## Weak points to raise first

- **Separate-host validation is pending.** The one-million-checks-per-second figure is a projection.
  The shared Ubuntu VM met both latency targets at the stated rates. Check the same operating points
  over the network and repeat the lease-bound workload on separate hosts.
- **Intermittent gRPC errors.** Nine status 14 errors affected tenant B in one of five capped runs.
  The 750,000-check traced follow-up reproduced zero errors. The root cause remains unknown.
- **One run allowed about 30,000 calls uncounted** while a paid customer crossed its quota, most
  likely fail-open during a Redis stall that was not observed. Eleven repeats were exact, and the
  load generator now counts such answers.
- **The Universal Scalability Law did not fit one instance's curve.** The data shows instead that
  throughput never falls with concurrency.
- **The burst flood gap was real, and is closed since December.** In October each call of a flood over one
  customer's burst cost Redis a script and slowed the others. The instance now refuses it (5.14.1). The
  merchant version of that test was not repeated, and the instance's CPU is still shared.
- **A customer check that times out is not retried** since burst and quota are one script, because the script
  also counts. The plan's failure policy answers at once.
- **The merchant does not see refused calls** in the portal. Our own first application showed it (5.14.2).
- **The reserve is a floor, not a priority:** paying customers asking for more than the reserve compete
  with Free calls for the rest.
- **The bound needs a Redis clock that advances with elapsed time.** On November 1, WSL2 clock steps
  of up to 3.7 s caused early refills. Six of 30 runs exceeded N × C. [Clock investigation](evidence/remeasure_2026-11-01.md#the-clock-fault)
- **Billing through failover.** Reconciliation found zero customer discrepancies in three November
  trials. The two fault trials had 1,193 exhausted requests, and asynchronous replication can still
  lose an acknowledged increment and undercount an invoice.
