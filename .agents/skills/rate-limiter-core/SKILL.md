---
name: rate-limiter-core
description: Develops and reviews the distributed rate limiter's C++20 core, gRPC Check and CheckBatch service, token leases, and concurrency. Use for request-path changes, RPC deadlines or cancellation, graceful shutdown, and core regression tests.
allowed-tools: Read Edit Bash
---

# Rate limiter core

1. Trace the affected path from `proto/rate_limiter.proto` and `src/server/service.h` into the implementation in `src/core/`. Read the affected module's README and `AGENTS.md` from the repository root. Preserve the dependency injection boundary at `include/ratelimiter/core.h` and keep gRPC and generated protobuf types in the transport layer.
2. When changing gRPC behavior, check both `Check` and `CheckBatch` for consistent application reasons and transport status. Preserve batch order, explicit client deadlines, safe cancellation or late callbacks, and bounded shutdown in `src/server/main.cc`.
3. When changing leases or concurrent state, trace hit, refill, and invalidation paths. Preserve the allocation-free, lock-free lease hit path and check the lease bound with the seeded harness. Read `src/lease/README.md` for the protocol and `src/reliability/README.md` for retries and failure outcomes.
4. Reuse the targeted tests in `tests/service_test.cc`, `tests/composite_core_test.cc`, or `tests/lease_harness_test.cc`. See `tests/README.md` for the right level and sanitizer setup. A release unit run uses `scripts/build.sh release` followed by `ctest --test-dir build/release -L unit --output-on-failure`. For Redis-dependent checks, verify that the relevant cases actually ran.
