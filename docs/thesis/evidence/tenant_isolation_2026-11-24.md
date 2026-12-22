# P1 tenant isolation under load (2026-11-24)

Checkout `47cc4fb`, using the fresh release limiter and load generator from the regression run.
The test used one limiter, Redis 7.4.11 with three primaries, and an isolated Docker Compose
project on loopback ports 17601–17603. Docker Engine was 28.5.1 on WSL2, with the limiter on
logical CPUs 0–5 and the load generators on CPUs 6–11. The temporary project was removed afterward.

## Data and permission isolation

All **9/9 checks passed**. Tenant A exhausted its own quota while tenant B's customer with the
same ID could still make a call. Usage stayed separate. The API rejected cross-tenant reads and
updates and rejected a check key used for management. The limiter rejected unknown and revoked
check keys.

## Isolation under competing load

The test reused [the tenancy harness](../../../tests/eval/tenancy_eval.py). Tenant B scheduled
5,000 checks/s across 1,000 Pay customers, with one second of warm-up and 10 seconds of measurement.
Tenant A scheduled 20,000 checks/s to one customer, whose own rate limit was 20/s with a burst of 20.
The two flood cases shared the same plan and traffic settings. The capped case added a tenant-wide
check limit of 100/s with a burst of 100. Each scenario ran three times. Its position within the
sequence rotated across the repetitions.

| Scenario | B verified allows | B gRPC errors / timeouts | B unverified / skipped / unanswered | Median Redis commands |
| --- | ---: | ---: | ---: | ---: |
| No flood | 150,000 / 150,000 | 0 / 0 | 0 / 0 / 0 | 112,866 |
| Flood without a tenant cap | 150,000 / 150,000 | 0 / 0 | 0 / 0 / 0 | 335,732 |
| Flood with a tenant cap | 150,000 / 150,000 | 0 / 0 | 0 / 0 / 0 | 114,753 |

With the cap, the median Redis command count fell **65.8%** under the same offered flood. These
counts sum `EVALSHA`, `EVAL`, and `HGETALL` on all three primaries over B's load window, including
warm-up. Tenant B received all requested decisions in all nine runs. The
[WSL clock checks](remeasure_2026-11-01.md#wsl-clock-source-checks-2026-11-24) motivated
a [separate Ubuntu repeat and error trace](stable_linux_2026-11-24.md).

Raw artifacts are in `results/2026-11-24_p1_tenant_isolation_dmkwd0u2/`. They contain the
temporary Compose configuration, the local harness adapter, exact invocation and binary hashes,
`isolation.json`, `noisy.json`, and `audited-summary.json`.
