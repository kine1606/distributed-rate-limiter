# P1 billing reconciliation during Redis failover (2026-11-24)

This reruns the [P4 billing gate](p4_merchants_2026-10-28.md#4-billing-exactness-g12) on
checkout `47cc4fb`. Each case used a fresh Docker Compose project on loopback ports 17401–17406.
The cluster ran Redis 7.4.11 with three primaries, one replica each, and AOF set to fsync every
second. The release limiter binary matched the SHA-256 of the fresh build that passed the
345-test regression run. The host was the i5-12450H laptop with WSL2 and Docker 28.5.1.

## Test scenario

One merchant and 40 postpaid customers sent requests through two limiters. The harness scheduled
1,500 calls per second for 20 seconds and used a plan with a fail-closed Redis policy
(`failure=closed`). Each call carried a distinct request ID. The simulated gateway reused that
ID for up to six attempts. Both fault cases killed a primary at the scheduled eight-second mark.
Redis cluster snapshots confirmed that the replica for the failed primary's slots was promoted.

For each customer, the audit compared final gateway decisions, quota counters, and usage logs.
It also compared the invoice preview's overage units and total in cents with the expected amount
from the plan and the gateway's billable decisions.

## Results

| Run | Primary → promoted replica (port) | Requests | In plan | Billed overage | No decision after six attempts | Customers with differences | Invoice total |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Control | — | 29,997 | 6,000 | 23,997 | 0 | 0 | $772.02 |
| Seed primary stopped | 17401 → 17406 | 29,992 | 6,000 | 23,110 | 882 | 0 | $771.57 |
| Other primary stopped | 17402 → 17406 | 29,992 | 6,000 | 23,681 | 311 | 0 | $771.85 |

All four records agreed for every customer in the three trials. The two fault cases produced
12,488 and 8,106 intermediate `UNAVAILABLE` answers. In those cases, 1,998 and 1,690 request IDs
received a decision after retrying. Across the fault cases, 1,193 requests exhausted their retries.
There were zero `UNVERIFIED` decisions with the configured policy.

These are accounting and recovery outcomes for the tested workload. Asynchronous Redis
replication can still lose an update acknowledged by a failed primary. The reconciled per-customer
totals show no such discrepancy in these trials. See the [WSL clock checks](remeasure_2026-11-01.md#wsl-clock-source-checks-2026-11-24)
for the limitation on timing comparisons.

Raw artifacts are in `results/2026-11-24_p1_billing_failover_ri7n7oqj/`. They include the Compose
configuration, the local adapter for `tests/eval/billing_gate.py`, exact commands and seeds, the
gateway decisions and usage logs, the cluster snapshots, and `audited-summary.json`. Each test
project was removed after its run.
