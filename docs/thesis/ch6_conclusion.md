# Chapter 6. Conclusion

This thesis set out to show that a multi-tenant rate limiter can keep quotas exact while answering
most checks without a round trip to shared storage. The design splits the two kinds of limit:
- **Daily quotas, which are billed, are decided in Redis by atomic Lua scripts:** exact, deduplicated
  by request id, and reset once by Redis's clock.
- **Burst limits are served from leases:** tokens an instance takes from Redis in chunks and hands out
  with one atomic operation. When Redis time advances in line with elapsed time, their over-admission
  is at most N × C, the number of instances times the chunk cap.

Between the two sit:
- a deny cache, which answers a customer out of quota locally;
- a plan cache, kept fresh by Redis Pub/Sub;
- a failure policy per plan. The Free and Pay presets fail closed and fail open, respectively. The
  billing failover trials deliberately configured the postpaid plan to fail closed.

It then made the limiter a service for many API owners (merchants), without changing how a check is
decided:
- **A merchant's customers are named apart** (`<merchant>|<customer>`), from an API key resolved in memory.
- **Changes are made by a management API** and announced, as plan changes were.
- **Billing totals are kept by the quota script,** in the same atomic step as the decision, and invoices
  are made from them.
- **A merchant's capacity is one more leased bucket,** with a reserve for paying customers.

## 6.1 Results against the goals

*Table 6.1: The goals of Section 1.3 and what the evaluation found.*

| Goal | Result | Status |
| --- | --- | --- |
| G1 quota never over-admitted | four instances, 20 of 20 adversarial runs exact; 22.6 million checks equal to a reference model; 10 of 10 planted bugs caught (5.2) | met |
| G2 retries not counted twice | 9,608 duplicates sent at once to two instances, each counted once (5.2) | met |
| G3 plan changes apply at once | an upgrade reached two instances 22 ms after the admin tool started; usage kept (5.3) | met |
| G4 one reset instant | a full counter from yesterday resets once though two instances meet it at once; 34,425 simulated rollovers (5.3) | met |
| G5 about 1,000,000 checks/s on a cluster | model projects 15 to 50 instances for leased rules depending on the latency target, and 17 Redis masters for cached-plan customer checks (5.11) | projection, pending multi-host measurement |
| G6 p50 < 500 µs, p99 < 2 ms | November Ubuntu VM: leased p50/p99 of 0.140/0.215 ms at 20,000 checks/s and full Pay p50/p99 of 0.332/0.490 ms at 5,000 checks/s, medians of five runs each (5.13.1) | met at both tested rates |
| G7 over-admission at most N × C | proved under the Redis clock assumption. The October runs measured 34.7, 189.0 and 381.4 tokens against bounds of 40, 200 and 400. A WSL2 clock step invalidated that assumption in the November repeat (5.4) | supported on a shared host under the stated assumption |
| G8 floods refused locally | 74,881 denials a second cost Redis 2 calls in 10 s; without the deny cache, throughput falls by 64.6% (5.5, 5.9) | met |
| G9 documented behaviour when Redis fails | the October controlled faults reached the affected slots' configured policies. The November fail-closed trials ended with 1,193 requests exhausting retries and zero `UNVERIFIED` decisions (5.7, 5.13.3) | policy observed in the tested faults |
| G10 merchants isolated | 9 of 9 isolation checks passed again. Across five paired Ubuntu flood tests, the cap cut the other tenant's median p99 by 56.1% and Redis commands by 65.8%. One capped run contained nine gRPC errors (5.12, 5.13.2) | access isolation verified and flood benefit measured |
| G11 a change applies everywhere within 1 s | on both of two instances within 6.6 ms of the API's answer, at most 16 ms with the API call (5.12) | met |
| G12 invoices equal metered usage | four accounting records agreed for all 40 customers in three November trials, including two primary promotions (5.13.3) | reconciled in tested trials |
| G13 overage within the spending cap | 2.3 million checks equal to a model, about 10,030 billed overage answers per configuration; a planted cap bug caught at seed 2 (5.12) | met |
| G14 capacity plus N × C, reserve kept | at most 1,003.2/s against 1,000/s. Paid calls kept the reserve. All 2,000 seeds stayed within the bound (5.12). | met at tested load |

**The engineering rules held,** measured rather than assumed:
- *The lease hot path* takes no lock and makes no allocation (microbenchmark, profile). The limiter's
  own code is 4 to 6% of the CPU under load.
- *Regression tests:* the saved November release run passed all 345 CTest entries, including the
  Python tool suite. The earlier sanitizer and coverage runs are reported separately in the
  project records. See [the regression and clock record](evidence/remeasure_2026-11-01.md).

**One intermediate target was not met.** A leased instance at four times the strict baseline would be
101,204 checks/s. On the laptop, gRPC with no limiter at all runs at 82,700 to 91,200, so no limiter
can reach that on one instance with one check per call. With `CheckBatch` of 10 checks per call, one
instance reached 400,187 checks/s (5.10).

**What the numbers say about the design:**
- **Leases pay where keys repeat:** 1.7 times strict on Zipf keys, 5.2 times on one hot key, and
  nothing when keys are spread so thin that each is seen once (5.6).
- **The full Pay check made two Redis round trips when it was measured.** Their cost matters for latency
  and for sizing Redis as traffic grows. The November baseline established a 5,000 checks/s operating
  point on a shared VM. Since December one script does both (3.2.2, `evidence/customer_path_2026-12-27.md`).

## 6.2 Limitations

**The evidence**

- **Shared hosts.** Each laptop or Ubuntu VM test colocated the load generator, limiter and Redis.
  The tests characterize their respective setups. Separate-host scaling and real network costs remain
  open, and the single-instance Universal Scalability Law fit cannot validate linear scaling (5.6).
- **Redis time.** On November 1 the WSL2 Redis clock stepped forward by up to 3.7 s and six runs
  exceeded the real-time lease bound. The November Ubuntu baseline verified the clock for its
  latency runs. A stable-clock multi-host bound experiment is still needed (5.4, 5.13.1).
- **Intermittent RPC errors.** All nine gRPC `UNAVAILABLE` errors in the Ubuntu merchant flood
  experiment occurred in one capped repetition. The instrumented follow-up completed 750,000
  tenant B checks without an error. The cause stays open (5.13.2).
- **Synthetic traffic.** Uniform and Zipf keys model traffic, and the evaluation did not replay a
  production trace.

**The design:**
- **One region.**
- **A failover can lose acknowledged increments.** A promoted replica can be missing an increment
  that the failed primary acknowledged, which can undercount the quota and invoice (3.9.6). The
  November trials reconciled all customers, and the gateway and usage logs are independent records
  for auditing that risk in future runs.
- **Plans configured to fail open allow uncounted requests** while Redis cannot answer. The limiter
  marks those decisions `UNVERIFIED`.
- **Burst checks are not deduplicated.** A retry is still traffic.
- **A flood over the burst costs Redis more with more instances.** Each instance keeps its own copy of
  the denied bucket and asks for the calls that copy could admit (3.6.1).
- **Plan reads grow with instances times customers,** and leases are never evicted.

**Merchants:**
- **A flood over one customer's burst cost Redis a call per attempt** in the merchant tests, and slowed
  another merchant's checks until the operator set the flooding merchant's check rate (5.12). Such calls
  are now refused on the instance; the merchant tests were not repeated.
- **The reserve guarantees paying customers its own share, not their whole demand.** Beyond it, their
  calls compete with Free calls for the shared part.
- **The portal shows admitted calls only.** Refusals are not counted per merchant.
- **A merchant's monthly usage is summed per customer** on every request, so its cost grows with the
  merchant's number of customers.
- **Payments are a sandbox,** in one currency. Billed overage is priced by the plan in force at the
  end of the month, though a fee that changed is prorated.

## 6.3 Future work

- **Measure scaling and the lease bound on separate hosts.** Use clock-checked Linux hosts for the
  load generator, each limiter and Redis. Vary the number of limiter hosts (1, 2 and 4) and measure
  leased and full Pay capacity at fixed rates with latency and outcome counts. Repeat the burst
  experiment with the original caps and demand shapes, including steady overload and an idle period
  followed by a burst. Report the rates actually achieved and use them to test the assumptions in the
  1,000,000 checks/s projection. See [the validation procedure](../EVALUATION.md#pending-validation).
- **Trace a recurrence of the capped-flood errors.** Collect gRPC status and details with timestamps,
  limiter and Redis logs, cluster snapshots and TCP connection events in the same run. Correlate the
  records for failed calls and report the error count even if the cause cannot be established.
- **Exercise the billing replication gap.** Compare gateway decisions and the per-request usage logs
  with counters and invoice totals after primary promotion, including a run with measured replica
  lag. Record requests that exhausted retries and `UNVERIFIED` decisions separately. The reconciliation
  should report any missing acknowledged usage by request ID where the logs support it.
- **Lease the burst limit per customer.** Over-burst floods are already refused locally; a lease would
  also move the admitted checks of large plans off Redis.
- **Route each customer to one instance** (consistent hashing in the gateway). Plan reads would fall
  from N × A to A per cache lifetime, and the customer's lease bound from N × C to C.
- **Batch at the gateway.** `CheckBatch` raised one instance's throughput 5.5 times, since gRPC's
  cost per call dominates.
- **Multi-region limits:**
  - each region with its own cluster and a share of the global quota;
  - shares rebalanced asynchronously, at the price of a bound like N × C between regions.
- **Monthly quota pools,** shared across a customer's projects, beside the daily quota.
- **Lease eviction** for long-running instances over many keys.
- **A default check rate for every merchant,** derived from its plan with the platform, so that a burst
  flood is refused locally without the operator's action.
- **Running totals per merchant,** sharded across masters, for the portal's numbers and a live count of
  refusals.
- **A real payment provider** (Stripe's test mode, or VNPay's sandbox with a pay-by-link flow) in place
  of the sandbox, whose webhook and retries are built.
