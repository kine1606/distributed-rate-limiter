# Project guide for coding agents

This repository contains a graduation-thesis prototype for multi-tenant API quotas and rate
limiting. The request path uses C++20, gRPC and Redis Cluster. The management API uses
Python and FastAPI. Read the affected module's `README.md` before changing its code. Commands
and paths shown in code spans are relative to the repository root.

## Where to start

- [Design](../docs/DESIGN.md) covers the request path, leases and failure policies. [Customer
  plans](../docs/CUSTOMER_PLANS.md) describes quota and overage policies.
- [Roadmap](../docs/ROADMAP.md) tracks the core project. [Product plan](../docs/PRODUCT_PLAN.md)
  tracks merchant isolation, administration, billing and the portal.
- [Thesis outline](../docs/thesis/OUTLINE.md), [evaluation](../docs/thesis/ch5_evaluation.md)
  and [conclusion](../docs/thesis/ch6_conclusion.md) describe the thesis claims. Check the dated
  [evidence](../docs/thesis/evidence/) for measurements and later corrections. Benchmark and
  evaluation scripts write raw output to `results/`, which Git ignores. `tools/*.py` generates
  the tables. The source chapters are in `docs/thesis/`.

## Engineering rules

1. **Strict layer decoupling.** Keep rate-limiting algorithms in `include/` and `src/` as
   implementations of `ratelimiter::RateLimiterCore`. Keep gRPC and generated protobuf headers
   out of the core. Inject a `std::shared_ptr<RateLimiterCore>` into `RateLimiterServiceImpl`.
2. **Modern C++ and ownership.** Use C++17 or C++20 features such as `std::string_view`,
   `std::chrono` and `std::atomic`. Use smart pointers for ownership transfer and RAII for
   locks and resources.
3. **RPC resilience.** Set explicit deadlines on gRPC clients. Handle client cancellation
   through `context->IsCancelled()`. On `SIGINT` or `SIGTERM`, drain in-flight requests with
   `server->Shutdown(deadline)`.
4. **Concurrency and performance.** Keep algorithms thread-safe. Prefer fine-grained locking
   or atomics to a global lock. Keep the local lease hit path free of locks, heap allocations
   and per-request logging.

## Implementation contracts

- `src/server/service.h` validates requests and applies backpressure in the gRPC callback
  service. With `RL_TENANCY=merchants`, it resolves `x-api-key` against `src/server/merchants.h`
  and namespaces the customer as `<merchant>|<customer>`.
- `CompositeCore` applies the merchant's check limit, customer suspension and cached denial,
  burst, merchant capacity and quota in that order. Burst and quota share one script
  (`lua/customer.lua`) unless a capacity or a leased quota comes in. `DenyCache` also refuses a
  customer over its burst from a local copy of the bucket. The capacity reserve is for plans with a
  fee. `StrictCore` checks Redis directly and `LeasedCore` refills local tokens in chunks with
  a bounded over-admission of N × C for leased rules under the stated clock assumptions. Large
  plain daily quotas can use leases. Monthly, boosted and topped-up plans use the exact path.
- `src/redis/redis_backend.h` exposes `Eval`, `EvalCustomer`, `Return` and `HGetAll`. The production stack uses
  the resilient backend for deadlines, retries and circuit breakers, then the optional batcher,
  sharded clients and the redis-plus-plus backend.
- Keep `src/redis/keys.h`, `src/plan/plan.h` and `control/rlcontrol/store.py` aligned. Related
  customer keys share a Redis hash slot. Plans are stored in `{customer}:plan`, with missing
  fields defaulting to Free. `PlanStore` caches plans. `plan-changes` invalidates cached plans
  and denials, `!merchants` reloads check keys, and `SIGHUP` reloads `config/rules.yaml`.
- `lua/quota.lua` uses Redis `TIME` for periods and records billing totals atomically with the
  quota decision. It handles request-ID deduplication, boosts, top-ups and the `hard`, `grace`
  and `cap` policies (`postpaid` in the API). It publishes alerts on `rl-alerts`. For quota-rule
  changes, update both the script transcription (`ScriptRedis::Quota`) and independent reference
  model (`Model`) in `tests/property_test.cc`. Verify that a targeted fault makes the relevant
  test fail.
- `control/rlcontrol/api.py` changes plans atomically in Lua and publishes `plan-changes`,
  following the same contract as `tools/rlctl`. `notifier.py` sends alerts to merchant webhooks.
  `billing.py` invoices the calendar-month totals. `payments.py` uses a payment sandbox and
  stores the provider customer ID.

## Build and verify

| Task | Command |
| --- | --- |
| Start development Redis | `docker compose -p ratelimiter-dev -f docker/docker-compose.dev.yml up -d` |
| Build | `scripts/build.sh release` (also `debug`, `asan`, `tsan`, `coverage`) |
| Build and run tests | `scripts/test.sh release` (also `asan` and `tsan`) |
| Run a test tier or case | `ctest --test-dir build/release -L unit` (also `redis` and `integration`) or `ctest --test-dir build/release -R 'LuaTest.ABoost'` |
| Run quota property tests | `RL_PROPERTY_SEEDS=2000 build/release/tests/rl_unit_tests --gtest_filter='Property.*'`. Replay with `RL_PROPERTY_SEED=<n>`. |
| Coverage | `scripts/coverage.sh` |
| Control plane | `control/setup.sh` once, then `control/run_tests.sh`. See [setup and API](../control/README.md). |
| Start the limiter | `build/release/rate_limiter_server` defaults to `127.0.0.1:50051`, the development cluster and leased mode. See `src/server/main.cc` for arguments and environment variables. |
| Seed plans and manage customers | `tools/seed_plans.sh <n>` and `tools/rlctl` |
| Run a demo | `scripts/demo.sh` for the gateway, `scripts/live_demo.sh` for the live dashboard or `control/.venv/bin/python scripts/demo_v2.py` for merchants. `KEEP=1` keeps the merchant portal up. |
| Evaluate merchants | `control/.venv/bin/python tests/eval/tenancy_eval.py`, `tests/eval/billing_gate.py` and `tests/eval/portal_ui.mjs`. See the [control-plane guide](../control/README.md) for prerequisites. |
| Reproduce the evaluation | `scripts/reproduce.sh`. `--rerun` repeats the benchmarks, which takes hours. |
| Export the thesis | `docs/thesis/build.sh` uses Pandoc for DOCX and can use Word on Windows to fill the contents and export PDF. |

The development Redis Cluster uses ports 7001–7003. Lua tests use standalone Redis on 6380.
Redis-dependent tests can skip if Redis is unreachable. The gRPC tests skip under TSan on Ubuntu
because the system gRPC library lacks instrumentation. The TSan runner uses `setarch -R`.
The server warns when it binds to a non-loopback address without client authentication.

Run scripts that flush or fault Redis only against disposable development or test instances. For
performance work, profile or benchmark first. Alternate before and after runs under the same
workload, record the environment and check the latest evidence for clock anomalies. Label
extrapolations separately from measurements. On WSL checkouts with `core.fileMode=false`, check
the executable bit in Git when adding runnable scripts. Set it with
`git update-index --chmod=+x <file>` if needed.

## Agent skills

Use `.agents/skills/<skill-name>/SKILL.md` and the quality criteria adopted from
[VoltAgent/awesome-agent-skills](https://github.com/VoltAgent/awesome-agent-skills).

| Area | Rule |
| --- | --- |
| Description | Write in third person. State what the skill does and when to use it, with precise matching keywords. |
| Progressive disclosure | Keep frontmatter under 100 tokens and `SKILL.md` at 500 lines or fewer. Put heavy references, schemas and benchmarks in supporting folders such as `references/` or `examples/` and load them on demand. |
| Paths | Use repository-relative paths or portable variables. |
| Tools | Declare the specific tool dependencies and request only those required. |

Use `references/`, `examples/` and `scripts/` within a skill for optional resources.

## Optional Claude Code subagents

If you have the local profiles in `.agents/agents/`, Claude Code can load `cpp-pro` and
`performance-engineer` from `.claude/agents/`. Copy the two profile files there to enable them.
The attribution file is `.agents/agents/NOTICE.md`.
