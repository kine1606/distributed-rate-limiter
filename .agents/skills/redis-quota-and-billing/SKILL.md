---
name: redis-quota-and-billing
description: Changes and verifies Redis Cluster quota and billing behavior. Use for Lua quota scripts, Redis key layouts, request ID deduplication, plan updates, merchant isolation, overage, or reconciliation after Redis failover.
allowed-tools: Read Edit Bash
---

# Redis quota and billing

1. Trace the operation across `lua/quota.lua`, `src/redis/keys.h`, `src/plan/plan.h`, and `control/rlcontrol/store.py`. If it changes quota fields or keys, check every reader and writer, including the management API and `tools/rlctl`. Preserve merchant namespaces, shared Redis hash tags for keys used by one script, and lookup of existing records.
2. Keep the quota decision and associated billing-counter updates atomic. Check Redis TIME, period rollover, and how retries with the same request ID affect counters and usage events. For plan changes, trace `plan-changes` invalidation of plan and denial caches. For Lua behavior and policy details, read `lua/README.md`, `docs/CUSTOMER_PLANS.md`, and the related section of `control/README.md`.
3. For failover or billing investigations, compare gateway outcomes and request IDs, Redis counters, usage events, and invoice totals. Track unverified admissions separately in the comparison. Use the documented limits in `docs/thesis/ch6_conclusion.md` and the recorded scenario in `docs/thesis/evidence/p4_merchants_2026-10-28.md`.
4. Choose the applicable checks from `tests/lua_scripts_test.cc`, `tests/property_test.cc`, and `control/tests/`. For changes to quota semantics, review both the script-faithful fake and the independent model in the property tests. CTest's `redis` and `integration` tiers need their respective development Redis endpoints. Check for skips before reporting a result.
