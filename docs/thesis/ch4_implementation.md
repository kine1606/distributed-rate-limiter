# Chapter 4. Implementation

The limiter is about 5,000 lines of C++20, with 409 lines of Lua for the Redis scripts and 7,800 lines
of tests. The control plane for merchants (4.7) adds about 1,650 lines of Python, 629 lines of the
portal's page, script and style sheet, and 1,340 lines of tests. This chapter shows how the parts that
carry the thesis claims are built, with short excerpts and the measurements that decided them. The full
code, every script that produced a number, and the records of every run are in the repository
(https://github.com/kine1606/distributed-rate-limiter).

## 4.1 Project structure and build

The code is split into layers that depend only on the interfaces below them (Figure 4.1). The engines
implement `RateLimiterCore` and see Redis through `RedisBackend`, which runs a rule's script, decides a
customer's burst and quota in one call, gives tokens back, and reads a plan hash. The production
backend is a chain of three classes with that same interface: `ResilientBackend` adds deadlines,
retries and breakers, `ShardedBackend` spreads keys over four clients, and `RedisPPBackend` is one
client. A test can put a fake Redis, a transcription of the scripts on a fake clock, or the real
cluster behind the same engine.

The build uses CMake with five presets: `release` (`-O3 -march=native`), `debug`, `asan`, `tsan`
and `coverage`. The libraries are Ubuntu 24.04 packages, except redis-plus-plus, which is built from
source: gRPC 1.51.1 and Protocol Buffers 3.21.12 for the service, redis-plus-plus over hiredis 1.2.0
for the asynchronous Redis Cluster client, yaml-cpp 0.8.0 for the rules file, spdlog 1.12.0, OpenSSL 3
for hashes and TLS, and GoogleTest and Google Benchmark for the tests.

![Main classes of the limiter](figures/uml/classes.png)

*Figure 4.1: Main classes of the limiter.*

Table 4.1 lists the directories.

*Table 4.1: Source layout.*

| Directory | Contents |
| --- | --- |
| `include/ratelimiter/` | the public interface: `RateLimiterCore`, `Rule`, `CheckRequest`, `CheckResult` |
| `src/core/`, `src/lease/`, `src/plan/` | the engines; the lease table and the deny cache; plans and the plan cache |
| `src/redis/`, `src/reliability/` | the Redis clients, key names and the plan-change listener; deadlines, retries, breakers |
| `src/server/`, `src/metrics/`, `src/usage/`, `src/config/` | the gRPC service and `main`, Prometheus text, usage events, the rules file |
| `lua/` | the rule scripts, the customer script and the token return |
| `control/` | the management API, portal, notifier and billing job |
| `tests/`, `bench/`, `tools/` | tests, load generators and benchmarks, admin and report tools |

## 4.2 Lua scripts

Each rule's decision runs as one Lua script in Redis. Redis runs a script to completion before any
other command, so the read, the decision and the write are atomic, and two limiter instances can
never both take the last token (2.2.1). Three choices recur in every script: time comes from Redis's
`TIME` on the node that owns the key; state is kept in integers, thousandths of a token for a bucket;
and every write sets a lifetime (3.3.3).
Listing 4.1 shows the decision of the token bucket.

*Listing 4.1: The decision of `lua/token_bucket.lua` (milli-tokens).*

```lua
tokens = math.min(cap_m, tokens + elapsed * rate)
local need = requested * 1000
if need <= tokens then
  tokens = tokens - need
  allowed = 1
elseif need <= cap_m and rate > 0 then
  retry_after = math.ceil((need - tokens) / rate)
end
```

`requested` is 1 for a direct check and a whole chunk for a lease refill, so one script serves both.
Listing 4.2 shows the core of the quota script.

*Listing 4.2: Request ids and the overage policies in `lua/quota.lua` (shortened).*

```lua
if KEYS[2] then  -- a request already decided gets the stored answer
  local stored = redis.call('GET', KEYS[2])
  if stored then return stored_answer(stored) end
end
-- ... a new period starts the counters at zero ...
if used + cost <= limit then used = used + cost; allowed = 1
elseif policy == 'grace' then ...  -- up to limit + extra, free
elseif policy == 'cap' then ...    -- beyond the limit, billed, up to extra
end
redis.call('SET', KEYS[2], allowed .. ',' .. used .. ',' .. remaining ..
  ',' .. overage, 'PX', 300000)
```

*Listing 4.3: One API call of a customer, `lua/customer.lua`.*

```lua
local burst = token_bucket({ KEYS[1] }, { ARGV[1], ARGV[2], ARGV[3], ARGV[4] })
if burst[1] == 0 then return burst end
local answer = quota({ KEYS[2], KEYS[3] }, { unpack(ARGV, 5) })
if answer[1] == 0 then return_lease({ KEYS[1] }, { ARGV[1], ARGV[3] }) end
return answer
```

Listing 4.3 calls the other scripts as functions: the client puts each file in front of this one as a
local function, so every rule stays written once. A test runs the combined script beside the separate
ones on random calls and compares every answer and the state left in Redis.

The client sends `EVALSHA` with a SHA1 computed locally, so no `SCRIPT LOAD` round trip is needed. A
node that does not know the script, after a restart or a failover, answers `NOSCRIPT`, and the call is
sent once more as `EVAL` with the source.

## 4.3 Redis client and batching

**Client choice.** The backend uses redis-plus-plus's `AsyncRedisCluster`. An early spike reached
290,000 script calls a second from one thread on one connection per master, and about 360,000 on
three masters, where each master used about one core. Pipelining came free: calls issued without
waiting leave together on the connection. The library's cluster client offers callbacks for ordinary
commands but only futures for `EVALSHA`, so scripts go through a handle to the node that owns the key's
slot, which has callbacks but does not follow a failover by itself. A script that meets `MOVED` or a
lost node is therefore sent once more after a routed command refreshes the slot map (3.7.3).

**Several clients.** One redis-plus-plus client has one I/O thread, and that thread also runs every
callback, finishing the gRPC calls it answers. At 192 calls in flight on the exact path it was the
limit: 8,896 checks per second. `ShardedBackend` spreads keys over four clients by hash, so a key's
calls stay in order on one connection, and the exact path reached 36,283 (`reliability_2026-10-21.md`).
Eight clients did worse than four on 12 hardware threads.

**The batcher, measured and left off.** A batcher that collects calls and sends them together, on a
timer or adaptively, gained nothing: at 192 calls in flight, 11,625 checks per second without it
against 11,402 with a 200 µs timer and 11,147 adaptively. Calls issued together already leave in one
write, and throughput was bound by round-trip time, not by writes. It stays available for the ablation
of Chapter 5.

## 4.4 The lease table

**Layout.** A lease is one or more whole cache lines (`alignas(64)`), so two hot leases used from
different cores never share a line. The fields touched by every check come first and are atomics; the
slow path's fields follow.
Listing 4.4 shows the structure.

*Listing 4.4: A lease (`src/lease/lease_table.h`).*

```cpp
struct alignas(64) Lease {
  std::atomic<std::int64_t> tokens{0};
  std::atomic<std::int64_t> deny_until_ns{0};  // Redis said no until then
  std::atomic<bool> refill_in_flight{false};   // one refill per lease at a time
  std::atomic<std::uint32_t> chunk;            // written by the refill's owner
  const std::uint64_t id;                      // hash of (rule, key)
  const Rule& rule;
  const std::string key;
  std::mutex mu;                               // slow path: parked checks
  std::vector<Waiter> waiters;
};
```

The table is open addressing over a fixed array of atomic pointers. A slot goes from empty to a lease
exactly once, by compare-and-swap, and is never cleared or moved, so a lease pointer stays valid for
the table's life and lookups take no lock. The price is that leases are never evicted: one instance
used 224 MB for about 650,000 leases.

**The hit.** A check that finds tokens takes them with one compare-and-swap that never lets the count
go below zero.
Listing 4.5 shows the loop.

*Listing 4.5: `TryTake`, the hot path of a leased check.*

```cpp
inline std::int64_t TryTake(Lease& l, std::uint32_t cost) {
  std::int64_t t = l.tokens.load(std::memory_order_relaxed);
  while (t >= cost) {
    if (l.tokens.compare_exchange_weak(t, t - cost, std::memory_order_relaxed))
      return t - cost;
  }
  return -1;
}
```

Relaxed ordering suffices because the counter is the only data a hit reads; nothing else is published
through it. The tokens a refill adds are published under the lease's mutex, which a check that found
the lease empty takes too. Measured on the whole engine, a hit over 10,000 keys runs at 23.9 million
checks a second on one thread and 151.9 million on 16, with no allocation. `alignas(64)` alone made
per-thread counters 14 times faster at 16 threads.

**Single flight.** A check that finds the lease empty parks under the mutex and calls `StartRefill`,
which sends a refill only if it wins the compare-and-swap of `refill_in_flight`. Five hundred
concurrent misses on one key cause one refill (tested). A refill asks for the chunk minus what the
lease still holds, so an instance never holds more than one chunk, which the bound N × C requires.
When the refill lands, the parked checks are answered in arrival order outside the lock, because their
callbacks finish gRPC calls.

## 4.5 The gRPC server

**Callback API.** A handler starts the engine and returns at once, and whichever thread answers (a gRPC
thread on a lease hit, a Redis I/O thread otherwise) calls the reactor's `Finish`, exactly once per
call. A `CheckBatch` finishes from the callback of the last of its checks to answer: a shared state
counts the checks still pending with an atomic counter, and each answer lands in its own response slot.

**At the trust boundary**, before any engine work, the service rejects with `INVALID_ARGUMENT` an empty
key or rule, a key or request id longer than 128 bytes, and a batch of more than 1,000 checks.
Backpressure is one atomic counter of checks in flight (3.7.4).

**Engine swap and shutdown.** The service holds the engine through an atomic pointer, which a rules
reload stores once (3.2.4). Shutdown follows a fixed order: set health to `NOT_SERVING`; drain calls
for up to 5 s; return unused leased tokens; answer the attempts still waiting; and stop the Redis
clients while the engine is still alive, since an early refill may still be in flight.

**A one-line speed-up.** A profile of the server under load showed abseil's mutex deadlock detection at
work in gRPC's own threads. Ubuntu's abseil library checks every lock for cycles.
`main` now switches the check off, which raised the leased rule from 72,097 to 89,743 checks per second
and the customer rule from 36,469 to 41,654 (5.10).

## 4.6 Reliability

**Circuit breaker.** The breaker of Figure 3.9 is a lock-free state machine: the state in one atomic,
an atomic failure count and an atomic opening time. While closed, a success only reads the count, so a
healthy breaker writes no shared state per call. When 500 ms have passed, one compare-and-swap from
open to half-open lets exactly one probe through. A late success from before the opening cannot close
it. The slot group is computed from each key with Redis's own CRC16 and hash-tag rule.

**Deadlines.** Every Redis call registers a deadline (3.7.2), so the structure that holds them is on a
busy path. A first version guarded by a mutex cost 448 ns a call and serialised the threads. The final
version is Vyukov's intrusive multi-producer, single-consumer queue [31], which a timer thread empties.
Listing 4.6 shows how an attempt is added.

*Listing 4.6: Adding an attempt to the deadline queue: one atomic exchange.*

```cpp
void ResilientBackend::Push(Pending* p) {
  p->next.store(nullptr, std::memory_order_relaxed);
  Pending* prev = head_.exchange(p, std::memory_order_seq_cst);
  prev->next.store(p, std::memory_order_release);
}
```

- **The exchange** makes the attempt the new head. Linking the previous head to it publishes the
  attempt to the timer thread, which reads `next` with acquire.
- **Why the exchange is sequentially consistent.** When the timer has nothing to watch, it sets an
  `idle` flag and re-checks the queue before sleeping. A producer adds its attempt, then reads the
  flag. With both sides sequentially consistent, either the producer sees the flag and wakes the
  timer, or the timer's re-check sees the attempt.
- **Answering exactly once.** The attempt carries an atomic flag claimed by whichever comes first,
  the reply or the deadline.
- **Results.** The queue made a call 214 ns and gave 11 times the throughput at 12 threads. A stress
  test of 24,000 attempts from 8 threads, answered at once, late or never, gets each answered exactly
  once, clean under ThreadSanitizer.

**Metrics** are Prometheus text written by the server itself. Counters are striped over 16 cache lines,
so adding to one is an uncontended atomic, and histograms have fixed bounds from 50 µs to 1 s. Their
overhead was within noise.

## 4.7 Merchants and the control plane

On the limiter, merchants are a layer in the service and two steps in the composite engine. Beside it,
a control plane in Python manages merchants, customers and invoices through Redis alone.

**Resolving the API key.** The common case costs a hash-map lookup: each gRPC thread keeps the keys it
has resolved in a `thread_local` map, valid while a generation counter is unchanged. A key the thread
has not seen is hashed with SHA-256 and looked up in a shared, immutable index. A reload builds the next
index off the request path, swaps it in and bumps the counter, so a revoked key stops at its next call.
A wrong key is not remembered, so a stream of random keys cannot fill a thread's map.

**The merchant's limits.** A merchant's capacity, its reserve and the operator's check rate become
token-bucket rules that `CompositeCore` takes through the lease table, keyed by the merchant. A flood
over the capacity is refused early: the engine reads, without taking a token, whether Redis said
recently that the bucket is empty, and refuses the call before the burst script. When Redis cannot
answer for a merchant's bucket, the bucket admits; the customer's own limits, checked around it, still
apply with their failure policy.

**The control plane** is a separate process that shares nothing with the limiter but Redis and its
channels.
Table 4.2 lists its modules.

*Table 4.2: The control plane.*

| Module | Lines | Does |
| --- | --- | --- |
| `store.py` | 227 | every key name and plan field the Python side uses, and the atomic scripts that change a customer |
| `api.py` | 733 | the management API (FastAPI): operators create merchants and keys; merchants manage everything of 3.9 |
| `billing.py`, `periods.py` | 393 | closing a month into invoices, previews, CSV export, reconciliation with the usage events |
| `payments.py` | 101 | a payment sandbox: provider tokens only; a card number is refused |
| `notifier.py`, `webhooks.py` | 197 | alerts to the merchants' webhooks, signed with HMAC-SHA256, to checked public addresses only |
| `portal/` | 629 | the merchant portal: one HTML page, its script and its style sheet |

- *One write per change:* every change to a customer is one Lua script on its plan hash, then its
  name on `plan-changes`, the same contract as the admin tool. A script refuses to create a customer
  that exists or to change one that does not, so two operators cannot interleave.
- *A spreadsheet cannot be attacked through the CSV export:* a cell starting with `=`, `+`, `-` or `@`
  is escaped.
- *Dependencies are pinned* to exact versions, and the installer to a SHA-256.

**The portal** (Figure 4.2) is three static files, served under a Content Security Policy that allows
nothing but its own server. The script, without a framework or a build step, writes every value with
`textContent`. A test in headless Chrome signs in, uses every action, checks what the page then shows,
and fails on any script error.

![The merchant portal](figures/portal.png)

*Figure 4.2: The merchant portal with test data: the month and the customers (top), one customer's terms and
actions (bottom).*

## 4.8 Testing

Table 4.3 lists the tests by what they run against.

*Table 4.3: Tests by kind.*

| Kind | Count | Against | Examples |
| --- | --- | --- | --- |
| Unit and property | 290 | fakes on a fake clock | each branch of the composite engine, lease protocol, plan cache races, breaker states, deadlines, merchant limits |
| Script | 46 | a real Redis | each algorithm's limits, request ids, overage, clock jumps, day rollover, billing totals |
| Integration | 22 | the three-master cluster | exactly 200 of 400 concurrent calls; plan changes reaching two instances; merchants end to end |
| Control plane (Python) | 48 | the cluster and the real limiter | isolation, idempotency, invoices, signed webhooks, TLS, the gateway example |

All pass in the release build, and the C++ tests under AddressSanitizer too. ThreadSanitizer reports
nothing; it skips the 22 tests that start a gRPC server, because Ubuntu's gRPC library is not
instrumented for it. Some tests do more than check examples:

- **A seeded harness for the bound** (3.5.4) checks the theorem over every window. It found two
  violations in the first protocol, and now passes 100,000 seeds.
- **Property tests against a reference model.** Random histories of checks, retries, plan changes,
  Redis outages, clock jumps and UTC rollovers run through the real engine on a transcription of the
  scripts. Every answer and every usage event must equal a separate model of Chapter 3's rules. 20,000
  seeds per configuration produced 22.6 million matching checks.
- **Planted bugs.** A test is only trusted once it has failed for the right reason: ten bugs planted in
  the engine, one at a time, were all caught (`property_tests_2026-10-23.md`), and ten more in December,
  in the scripts and the engine.
- **Coverage** of `src/` and `include/` was 97% of lines when it was last measured, in October. The
  uncovered lines are defensive checks the scripts never trigger, and paths reachable only by a race
  between threads.
- **Evaluation scripts.** Each claim of Chapter 5 has a script that writes its raw output, from which
  the tables are generated.
