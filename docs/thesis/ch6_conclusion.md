# Chapter 6. Conclusion

This thesis set out to show that a multi-tenant rate limiter can keep quotas exact while answering
most checks without a round trip to shared storage. The design splits the two kinds of limit:
- **Daily quotas, which are billed, are decided in Redis by atomic Lua scripts:** exact, deduplicated
  by request id, and reset once by Redis's clock.
- **Rate limits are served from leases:** tokens an instance takes from Redis in chunks and hands out
  with one atomic operation. When Redis time advances in line with elapsed time, their over-admission
  is at most N × C, the number of instances times the chunk cap.

Around the two sit a deny cache, which refuses customers over a limit locally, a plan cache kept fresh
by Redis Pub/Sub, and a policy per plan for when Redis fails.

The limiter then became a service for many API owners, without changing how a check is decided. Each
merchant's customers are named apart by an API key resolved in memory. Changes are made through a
management API and a portal, and announced to every instance. The quota script keeps the billing totals in
the same atomic step as the decision, and invoices are made from them. A merchant's capacity is one more
leased bucket, with a reserve for paying customers.

## 6.1 Results against the goals

Table 6.1 goes through the goals one by one.

*Table 6.1: The goals of Section 1.3 and what the evaluation found.*

| Goal | Result | Status |
| --- | --- | --- |
| G1 quota never over-admitted | four instances, 20 of 20 adversarial runs exact; 22.6 million checks equal to a reference model (5.2) | met |
| G2 retries not counted twice | 9,608 duplicates sent at once to two instances, each counted once (5.2) | met |
| G3 plan changes apply at once | an upgrade reached two instances 22 ms after the admin tool started; usage kept (5.3) | met |
| G4 one reset instant | 34,425 simulated rollovers, and two instances meeting a full counter from yesterday at once (5.3) | met |
| G5 about 1,000,000 checks/s on a cluster | projection: 15 to 50 instances for leased rules, depending on the latency target, and at most 17 Redis masters for customer checks (5.11) | estimated, not measured |
| G6 p50 < 500 µs, p99 < 2 ms | leased 0.140 / 0.215 ms at 20,000 checks/s, full Pay check 0.332 / 0.490 ms at 5,000 checks/s, on one VM (5.13.1) | met at both rates |
| G7 over-admission at most N × C | proved under the clock assumption; measured 34.7, 189.0 and 381.4 tokens against bounds of 40, 200 and 400 (5.4) | met on a shared host with a steady clock |
| G8 floods refused locally | 74,881 denials a second cost Redis 2 calls in 10 s (5.5); a flood over the burst, 35 scripts a second instead of 17,047 (5.14.1) | met |
| G9 documented behaviour when Redis fails | the affected slots' customers got their plan's policy in every injected fault, and no call failed (5.7) | met |
| G10 merchants isolated | 9 of 9 access checks passed twice; a cap on a flooding merchant cut the other's median p99 by 56.1%; nine unexplained gRPC errors in one run (5.12, 5.13.2) | met, with one open question |
| G11 a change applies everywhere within 1 s | on two instances within 6.6 ms of the API's answer (5.12) | met |
| G12 invoices equal metered usage | four records agreed for all 40 customers in three trials, two of them with a failover (5.13.3) | met in the tested trials |
| G13 overage within the spending cap | every answer equal to a model; a planted cap bug caught at seed 2 (5.12) | met |
| G14 capacity plus N × C, reserve kept | at most 1,003.2/s against 1,000/s; paid calls kept the reserve (5.12) | met |

**One intermediate target was not met.** A leased instance at four times the strict baseline would be
101,204 checks/s. On the laptop, gRPC with no limiter at all runs at 82,700 to 91,200, so no limiter
can reach that on one instance with one check per call. With 10 checks per call, one instance reached
400,187 (5.10).

**What the numbers say about the design.** Leases pay where keys repeat: 1.7 times strict on Zipf keys,
5.2 times on one hot key, and nothing when keys are spread so thin that each is seen once (5.6). For a
customer check the cost is the round trip and the work in Redis, so merging two scripts into one was
worth more than any change inside the engine (5.14.1).

## 6.2 Limitations

**The evidence**
- **Shared hosts.** Every performance test placed the load generator, the limiter and Redis on one
  machine. Scaling over several hosts and real network costs remain unmeasured.
- **Redis time.** When the clock of a Redis host steps forward, buckets refill early, and the bound
  N × C no longer holds in real time (5.4). A step back of up to an hour over the end of a day or month
  does not reopen it; a longer one gives that period's quota again.
- **Synthetic traffic.** The evaluation did not replay a production trace.

**The design**
- **One region.**
- **A failover can lose acknowledged increments,** which can undercount a quota and an invoice (3.9.6).
- **Plans that fail open allow uncounted calls** while Redis cannot answer. They are marked.
- **The burst limit and leased quotas do not deduplicate retries.** The quota of small plans does.
- **Plan reads grow with instances times customers,** and leases are never evicted, so the memory of a
  long-running instance grows with the number of keys it has seen.

**Merchants**
- **The reserve guarantees paying customers its own share, not their whole demand.** Beyond it, their
  calls compete with Free calls.
- **The portal shows admitted calls only.** Refusals are not counted per merchant.
- **Payments are a sandbox,** in one currency. Billed overage is priced by the plan in force at the
  end of the month.

## 6.3 Future work

- **Measure scaling and the lease bound on separate hosts:** 1, 2 and 4 limiter hosts at fixed rates,
  with logged clocks, then the burst experiment with its original caps and demands. The kit that starts
  the machines exists (`aws/` in the repository).
- **Lease the burst limit per customer.** Floods are already refused locally; a lease would also move
  the admitted checks of large plans off Redis.
- **Route each customer to one instance** by consistent hashing in the gateway. Plan reads would fall
  from N × A to A per cache lifetime, and the customer's lease bound from N × C to C.
- **Batch at the gateway,** since gRPC's cost per call dominates. Ten checks per call raised one
  instance's throughput 5.5 times.
- **Multi-region limits:** each region with its own cluster and a share of the global quota, rebalanced
  asynchronously, at the price of a bound like N × C between regions.
- **Lease eviction** with safe memory reclamation, for instances that see many keys.
- **Refusals per merchant,** counted without adding a write to every refused call, so that the portal can
  show them.
- **A real payment provider** in place of the sandbox, whose webhook and retries are built.
- **Exercise the replication gap in billing** with a measured replica lag, and report any missing
  acknowledged usage by request id.
