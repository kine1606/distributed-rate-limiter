---
name: rate-limiter-benchmarks
description: Designs and interprets distributed rate limiter benchmarks. Use for open-loop throughput, p50 and p99 latency, lease bounds, Redis failover evaluation, benchmark regressions, or multi-host scaling claims.
allowed-tools: Read Edit Bash
---

# Rate limiter benchmarks

1. Choose the smallest experiment that answers the question. Read `bench/README.md` for benchmark commands, `docs/EVALUATION.md` for the relevant workload, and `results/README.md` for outputs. Use the appropriate existing harness in `bench/` or `tests/eval/`.
2. Check the clock before timing runs, especially on WSL2. Read `docs/thesis/evidence/remeasure_2026-11-01.md` for the Redis wall-clock steps and load generator clock drift. Use a disposable Redis environment for scripts that flush data or inject faults.
3. For a comparison, alternate before and after runs in the same session with the same offered load, engine, topology, dataset, and measurement window. Record achieved throughput, p50 and p99, errors, and unverified results as applicable. Save the command and raw output in `results/`.
4. Tie conclusions to the actual workload and environment. The full customer check and the leased burst path have different costs. Report the lease bound with its stated clock assumption and label the one-million-checks-per-second cluster figure as an extrapolation until it is measured.
