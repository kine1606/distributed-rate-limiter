# Chapter 3. Design

## 3.1 Requirements

The goals of Section 1.3 say what the service must achieve. This section turns them into
requirements that a test or a measurement can check: what the service does (3.1.1), how well it
must do it (3.1.2), and the product decisions that no technical argument settles (3.1.3).

### 3.1.1 Functional requirements

Figure 3.1 shows who uses the service. A merchant's API gateway asks for a decision before it serves
each call. The merchant manages its plans and customers through the management API or the portal. The
operator runs the platform, and a payment provider charges the invoices.

![Use cases of the service](figures/uml/use_cases.png)

*Figure 3.1: Use cases of the service.*

Table 3.1 lists the functional requirements.

*Table 3.1: Functional requirements.*

| ID | The service must | Designed in |
| --- | --- | --- |
| F1 | answer `Check{key, rule, cost, request_id}` with a decision and the numbers behind it: allowed, reason, limit, remaining, retry and reset times | 3.2 |
| F2 | answer up to 1,000 checks in one `CheckBatch` call, each answer in the position of its request | 3.2 |
| F3 | decide one API call of a customer from one rule, `customer`: suspension, burst limit, then the daily quota under the plan's overage policy | 3.4 |
| F4 | take each customer's numbers from their plan in Redis, so that a plan change applies on the next call, without a restart, and keeps the day's usage | 3.3, 3.4.4 |
| F5 | count a call that carries a request id once within five minutes, and give its retries the first answer | 3.4.3, 3.6 |
| F6 | serve rules not tied to a plan with a token bucket, a fixed window or a sliding window | 3.3 |
| F7 | follow each plan's failure policy when Redis cannot answer, and mark calls admitted without being counted | 3.7 |
| F8 | write usage events per customer and minute | 3.2 |
| F9 | reload its rules file without a restart, and keep the old rules if the new file does not load | 3.2.4 |
| F10 | report its readiness to a load balancer and its metrics to Prometheus | 3.2, 3.7.4 |
| F11 | keep each merchant's customers, plans and keys apart from every other's | 3.9.1, 3.9.2 |
| F12 | let a merchant change plans, limits, boosts, top-ups and its capacity while calls are running, by an API and a web portal | 3.9.3 to 3.9.8 |
| F13 | tell a merchant when a customer nears or reaches its quota | 3.9.5 |
| F14 | close each month into invoices made from the metered usage, and charge them | 3.9.6 |

The API separates two kinds of "no". A decision is an answer: the call succeeds, and a reason says
what was decided. There are seven reasons (`OK`, `RATE_LIMITED`, `QUOTA_EXHAUSTED`, `OVERAGE`,
`SUSPENDED`, `UNAVAILABLE`, `UNVERIFIED`), which the gateway maps to HTTP: 429 [23] for the two limits,
with `Retry-After` [9] in seconds, 403 for a suspended account, 503 for `UNAVAILABLE`. A gRPC error
means that no decision could be made: `INVALID_ARGUMENT` for a malformed request and
`RESOURCE_EXHAUSTED` for an overloaded instance. A Redis outage is deliberately an answer, not an
error: the limiter applies the plan's failure policy and says that it did, so a gateway never has to
invent a policy for a failure it cannot see.

### 3.1.2 Non-functional requirements

Table 3.2 turns the goals of Section 1.3 into requirements and names the test of each.

*Table 3.2: Non-functional requirements.*

| Goal | Requirement | Verified by |
| --- | --- | --- |
| G1 | a quota is never over-admitted, whatever the concurrency | 400 concurrent calls on a quota of 200; four instances under adversarial load (5.2) |
| G2 | a retry with the same request id within five minutes is not counted again | script and gRPC tests; duplicates sent to two instances at once (5.2) |
| G3 | a plan change applies on the next call and keeps the day's usage | a mid-day upgrade on two instances (5.3) |
| G4 | one reset instant, 00:00 UTC by the Redis clock | day-rollover tests of the quota script and the property tests (5.3) |
| G5 | about 1,000,000 checks per second on a cluster | an estimate from per-instance measurements (3.8, 5.11), never reported as a measurement |
| G6 | p50 below 500 µs and p99 below 2 ms per check | latency at fixed arrival rates, measured at the client (5.6, 5.13) |
| G7 | over-admission of a leased limit at most N × C in any window, when Redis time advances with elapsed time | proof (3.5.3), seeded harness (3.5.4) and cluster measurement (5.4) |
| G8 | an over-quota flood is refused locally; an overloaded instance refuses at once | flood test (5.5) |
| G9 | documented behaviour per plan when Redis is slow or down | injected faults and a master killed under load (5.7) |
| G10 to G14 | merchants isolated, changes within 1 s, exact invoices, overage within its cap, capacity with a reserve | the merchant evaluation (5.12, 5.13) |

Two further requirements apply to the code. Nothing on the lease hot path takes a lock, allocates
memory or writes a log line, because each of those would cost more than the compare-and-swap that
serves the check. And no change is called an optimisation without a measurement before and after it.

### 3.1.3 Product decisions

Some requirements are product choices: several answers would be defensible, and the system must pick
one and state why. Table 3.3 lists the six that affect how quotas are counted. Each is enforced in
one place, so changing a decision later changes one component.

*Table 3.3: Product decisions.*

| Question | Decision | Rejected alternative |
| --- | --- | --- |
| When does the day reset? | 00:00 UTC for every customer | midnight in the customer's time zone |
| Does a call that fails with a server error count? | yes | refund the unit on a 5xx response |
| When does a downgrade apply? | at the end of the billing cycle | immediately |
| Is traffic admitted while Redis is unreachable billed? | no: it is marked unverified | billed like counted traffic |
| What if a customer has no plan hash? | treat the customer as Free | deny |
| How large is the grace allowance? | 10% of the daily quota, stored per plan | a fixed amount for every plan |

- **Reset at 00:00 UTC.** The quota script derives the day from the Redis clock as
  ⌊now / 86,400,000 ms⌋, so every instance agrees on the reset (G4) and no job runs at midnight: the
  first call of a new day sees a new day number and starts from zero. Per-customer midnight would need
  a time zone in every plan, and 23- and 25-hour days at daylight-saving changes.
- **Server errors count.** The limiter decides before the call reaches the provider's service and
  never sees its outcome. A refund would need a second message per failed call and brings a new failure
  mode: a lost refund overcharges, a duplicated one undercharges.
- **Downgrades wait for the end of the cycle,** because the customer has paid for the current one. If a
  downgrade does apply on a day whose usage already exceeds the new limit, the script denies with
  `remaining = 0`, never a negative number.
- **Fail-open traffic is not billed.** It was never measured and might exceed the quota. The response
  and the usage events mark it (`UNVERIFIED`), so a billing system can apply its own policy.
- **A missing plan means Free.** Treating the customer as Free gives away at most the cheapest plan,
  while denying would turn a data error into an outage and fail every new customer whose first call
  races the sign-up. A missing or malformed field takes its Free default in the same way.
- **Grace of 10%** is easy to state in a price list and to test: a Pay customer with 2,000 calls a day
  may make 2,200. The amount is stored in the plan, so a plan can carry another allowance without a
  code change.

## 3.2 Architecture

### 3.2.1 Components

Figure 3.2 shows the processes: a merchant's API gateway, N identical limiter instances, one Redis
Cluster and the control plane. Figure 3.3 shows where they run. Only Redis holds state that matters;
everything an instance holds can be lost.

**API gateway.** The gateway is outside the system built here; a small demo gateway plays its part in
the tests. It authenticates the end user, maps the user to a customer id, and asks the limiter before
it forwards the call: one `Check` naming the `customer` rule per API call, or a `CheckBatch` of up to
1,000 checks. The limiter trusts the gateway, sees customer ids only, and is not reachable from the
internet.

**Limiter instances.** Every instance runs the same code and configuration and none talks to another.
What an instance holds is either a copy of Redis data (cached plans, local denials) or tokens Redis
granted it (leases), so adding an instance needs no coordination, and losing one costs at most the
tokens it held, which makes the limiter briefly stricter.

![Components of the service](figures/uml/components.png)

*Figure 3.2: Components. Solid arrows are calls; dashed ones are events.*

A check passes four layers of an instance:

1. The **gRPC service** validates each request at the trust boundary and admits at most 10,000
   checks at once (3.7.4). A check that waits for Redis holds a callback, not a thread.
2. The **engine** decides. `CompositeCore` handles the `customer` rule in the order of 3.4.1;
   `LeasedCore` serves rules not tied to a plan, and the quota of plans of 100,000 calls a day or more,
   from leases (3.5); `StrictCore` sends one script per check.
3. **Shared local state**: the plan cache (3.4.4), the deny cache (3.6.1) and the usage log, which
   sums each customer's outcomes per UTC minute in lock-free rings and appends one JSON line per sum to
   a file every second.
4. **Redis access**: the resilient backend of 3.7.2 (timeouts, retries, breakers) in front of four
   cluster clients, each with its own I/O thread, with keys spread over them by hash.

![Deployment of the service](figures/uml/deployment.png)

*Figure 3.3: Deployment. The development cluster has three masters; the fault tests add a replica to
each.*

**Redis Cluster** is the only shared state and the only source of truth: plans, counters, token buckets
and stored answers. Each script runs atomically on the master that owns its keys, and all the keys of
one customer carry the customer's hash tag, so one script touches one node and needs one round trip.
Scripts read the clock of that node, so every instance agrees on the time and on the UTC day.

**Control plane.** A management API with a portal, a notifier and a billing job (3.9). They and the
command-line admin tool `rlctl` change what the limiters answer only through Redis: they write a
customer's plan hash, then publish the customer's name on the `plan-changes` channel, which every
instance subscribes to.

### 3.2.2 The path of one check

Figure 3.4 follows one `Check` of a customer. The plan comes from the calling thread's own copy (no
lock), else from the shared cache, else from one `HGETALL` that every check of this customer waiting
at that moment shares. The Redis I/O thread that receives the script's reply builds the answer,
finishes the RPC, and records the metrics and a usage event.

A customer's check therefore costs one Redis round trip, plus a plan read every five seconds per
instance and, for a plan whose quota is leased, lease refills. A check of a leased rule costs none when
its lease holds tokens, and is then answered on the gRPC thread itself. Both of a customer's keys live
on one master, which is what lets one script check them.

![Sequence of one customer check](figures/uml/sequence_check.png)

*Figure 3.4: One check of a customer, end to end.*

Until December 2026 burst and quota were two scripts and two round trips. The measurements of Chapter 5
are of that version unless they say otherwise; Section 5.14 measures the change. A check under a
merchant's capacity (3.9.7) still runs them separately, because the capacity is taken between the two.

No thread waits for Redis. Table 3.4 lists the threads of an instance.

*Table 3.4: Threads of a limiter instance.*

| Thread | Count | Work |
| --- | --- | --- |
| gRPC callback threads | gRPC's pool | receive, validate, admit; answer lease hits and local denials inline |
| Redis I/O threads | 4 | send scripts, receive replies, run the engine's callbacks, finish RPCs |
| Retry timer | 1 | sends timed-out calls again after their jittered delay (3.7.2) |
| Plan listener | 1 | the `plan-changes` subscription |
| Usage flush, metrics | 2 | append the usage file once a second; answer `GET /metrics` |
| Main | 1 | signals, readiness, rule reload, shutdown |

### 3.2.3 Rules and plans

A deployment's rules file says which limits exist and how each is decided; a customer's plan in Redis
says how large their limits are. The split follows how often each changes. Plans change whenever a
customer signs up, upgrades or stops paying, so they live in Redis. Rules change when the provider
changes its product, so they live in a file shipped with the deployment.

### 3.2.4 Reloading the rules

On SIGHUP an instance reads its rules file again without a restart. A file that does not load is logged
and changes nothing. Otherwise the main thread builds a new engine from the new rules and switches the
gRPC service to it with one atomic pointer store. Checks from then on use the new engine, while a check
already inside the old one finishes there. One second later the old engine gives its unused leased
tokens back to Redis, and it is kept until the process exits, so no check can ever reach a freed engine.

The whole engine is swapped, rather than the rule table inside it, because every lease refers to the
rule it was made for: a table that changed under them would leave leases serving old rules. In a test
at 10,000 checks per second, nine reloads, three of them of rejected files, failed no call. The p99 rose
from 0.72 to 1.33 ms, because the new engine starts with no leases (`reload_2026-10-22.md`). A replaced
engine keeps about 8 MB, so an instance reloaded hundreds of times should be restarted.

## 3.3 Data model

Three kinds of data decide a check: rules, which are templates in a file; plans, one per customer in
Redis; and counters in Redis, which only the scripts write. Figure 3.5 shows what Redis holds, the
merchants' data of Section 3.9 included.

![Data kept in Redis](figures/uml/data_model.png)

*Figure 3.5: The data kept in Redis, with key names. `<customer>` is the customer's full name,
`<merchant>|<id>`.*

### 3.3.1 Rules

Table 3.5 lists what an operator can set for a rule.

*Table 3.5: Fields of a rule (`config/rules.yaml`).*

| Field | Values | Meaning |
| --- | --- | --- |
| `algorithm` | `token_bucket`, `fixed_window`, `sliding_window`, `quota` | the Lua script that decides |
| `limit` or `limit_from` | a number, or `plan.daily` / `plan.burst` | where the limit comes from: the file, or the customer's plan |
| `refill_per_sec`, `window_ms` | numbers | a token bucket's refill rate; a window's length |
| `strict` | `true` or `false` | one script per check, or served from a lease |
| `lease_chunk_pct` | 1 to 100, default 10 | a leased rule's chunk cap C, in % of the limit: the knob of the bound N × C (3.5.3) |
| `quota_mode` | `strict` or `auto` | `auto`: plans of 100,000 a day or more lease their quota (3.4.5) |
| `failure_policy` | `fail_open` or `fail_closed` | when Redis cannot answer, for a rule not tied to a plan |
| `burst`, `quota` | two rule names | a customer rule: the two rules it combines (3.4.1) |

A file is checked as a whole when it loads, and the first inconsistency names the rule and the field.
An instance with a bad file does not start; on a reload it keeps its old rules.

### 3.3.2 Plans

A plan is a Redis hash, `{cust:42}:plan`, with the fields of Table 3.6. A missing hash, and any missing or malformed field, takes the
Free default (3.1.3), so a broken plan can never give away more than Free. Table 3.7 lists the presets
shipped with the admin tool; they are product choices, kept in one file. Merchants define their own
(3.9.3).

*Table 3.6: Fields of a plan hash.*

| Field | Meaning | Default |
| --- | --- | --- |
| `plan` | the plan's name; `suspended` denies every call | `free` |
| `daily` | daily quota, in cost units | 200 |
| `burst`, `refill` | the burst bucket's capacity and refill per second | 2, 2 |
| `overage`, `extra` | the policy at the quota (`hard`, `grace`, `cap`) and its amount | `hard`, 0 |
| `failure` | when Redis cannot answer: `open` admits as `UNVERIFIED`, anything else denies | closed |

*Table 3.7: Plan presets.*

| Plan | Daily quota | Burst (capacity, refill/s) | At the quota | Redis down |
| --- | --- | --- | --- | --- |
| `free` | 200 | 2, 2 | hard: deny until 00:00 UTC | fail closed |
| `pay` | 2,000 | 20, 20 | grace: 10% more free, then deny | fail open |
| `pay_cap` | 2,000 | 20, 20 | cap: up to 1,000 billed overage | fail open |
| `enterprise` | 1,000,000 | 2,000, 2,000 | cap: up to 100,000; quota leased in chunks of 1,000 | fail open |
| `suspended` | 0 | 0 | always deny, `SUSPENDED` | deny |

### 3.3.3 Counters in Redis

The scripts keep their counters under the keys of Table 3.8.

*Table 3.8: Keys written by the scripts.*

| Key (example) | Type and fields | Expires |
| --- | --- | --- |
| `{cust:42}:daily_quota:q` | hash: `day`, `used`, `overage_used`, the month's billing totals | an hour after the UTC day ends; later while a month waits to be invoiced |
| `{cust:42}:burst:tb` | hash: `tokens` (in thousandths), `last_refill_ms` | 1 s after the bucket would be full |
| `{cust:42}:daily_quota:req:<id>` | string: the stored answer | 5 minutes |
| `{user:42}:login_attempts:sw` | hash: the current and previous windows' counts | with its window |

Five choices shape these keys.

- **The hash tag is the limited entity.** Redis Cluster places a key by the part in braces only, so
  every key of one customer is on one master and one script may touch several of them atomically.
  Gateways send the customer id, never a key, so the key format exists in one place in the code.
- **Rule and algorithm in the name.** Several rules can coexist for a customer, and a rule whose
  algorithm changes starts from fresh state instead of misreading state of another shape.
- **`used`, not `remaining`.** The limit arrives with every call, read from the current plan, so a
  plan change rewrites no counter (3.4.1).
- **Integers.** A bucket holds thousandths of a token, and a refill adds elapsed milliseconds times
  the rate, so millions of refills accumulate no rounding error.
- **The Redis clock and a lifetime on every write.** Instances with skewed clocks cannot disagree about
  the day. A clock can also step back, for example when a replica promoted after a failover runs behind.
  Elapsed time is therefore clamped at zero, and a counter already in the next day or month stays there
  when the clock is up to an hour behind its start.
  Redis memory follows the active customers, not every customer ever seen.

### 3.3.4 State on an instance

Table 3.9 lists what an instance keeps in its memory.

*Table 3.9: What an instance holds, and what losing it costs.*

| State | Size | If the instance crashes |
| --- | --- | --- |
| Lease table | 2^20 slots (8 MB) and a 192-byte lease per (rule, key) seen; never evicted | granted tokens not yet used are lost: stricter, never looser |
| Plan cache | one entry per customer seen recently, plus 256 recent plans per thread | read again from Redis |
| Deny cache | one entry per customer denied and not yet reset | the next call asks Redis, which denies too |
| Usage rings | 16 bounded rings, flushed every second | up to one second of usage events |

Nothing in the table has to be recovered after a crash: each entry is either derived from Redis or a
grant that Redis has already subtracted. The lease table is the one structure that grows with the
number of keys and never shrinks; evicting idle leases needs safe memory reclamation and is future
work.

## 3.4 Quota and overage logic

### 3.4.1 One rule per API call

A gateway asks one question per API call: `Check{key: "cust:42", rule: "customer"}`. The `customer`
rule names two others, a token bucket for the burst limit and a quota for the daily limit. The engine
reads the customer's plan once and decides in a fixed order (Figure 3.6):

1. **Suspended plan:** deny with `SUSPENDED`. No script runs, and waiting does not help.
2. **Local denial:** if this instance recently learned that the customer has no quota left for such a
   call or is over its burst, deny with the same reason and retry time. No script runs (3.4.4, 3.6.1).
3. **Burst:** take a token from the burst bucket. A denial answers `RATE_LIMITED`.
4. **Daily quota:** count the call against the day under the plan's overage policy (3.4.2). If the
   quota denies, the burst token taken in step 3 is given back.

![Decision of one customer check](figures/uml/activity_check.png)

*Figure 3.6: How one call of a customer is decided. Everything after the first question runs in one
script in Redis.*

The order follows from what each answer costs and means. A suspended account and a known denial cost
no Redis call, so they come first. Burst comes before the quota because a call refused for burst must
not consume daily quota: the customer did not get the service. The give-back in step 4 is the mirror
case. Without it, a customer over quota would drain their own burst bucket with denied calls and later
be told `RATE_LIMITED` instead of the true reason, `QUOTA_EXHAUSTED`, which tells the client to wait
for the reset rather than retry in a second.

The quota script stores what was used, not what remains, and receives the limit from the current plan
on every call. An upgrade from 200 to 2,000 a day therefore turns 200 used into 1,800 remaining on the
next call, and no counter is rewritten.

### 3.4.2 Overage policies

What happens at the limit is a product choice, so the plan carries it as a policy and an amount
(`overage` and `extra` in the plan hash):

- **hard** denies at the limit until 00:00 UTC.
- **grace** allows `extra` more units free of charge, then denies.
- **cap** allows up to `extra` units of billed overage and marks each such call `OVERAGE`. The script
  counts overage in a second field, so the plan's own counter never passes the limit and billing reads
  the overage directly. A call that straddles the limit (cost 2 with one unit left) bills only the part
  beyond it.

Request 2,001 of a plan of 2,000 a day shows the difference (Table 3.10).

*Table 3.10: Request 2,001 on three overage policies (2,000 used, plan of 2,000 a day).*

| Policy | Shipped plan | Answer to request 2,001 | State after it |
| --- | --- | --- | --- |
| hard | Free | denied, `QUOTA_EXHAUSTED`, retry at 00:00 UTC | used 2,000 |
| grace, extra 200 | Pay | allowed, `OK`, remaining 0 | used 2,001; denied after 2,200 |
| cap, extra 1,000 | Pay with cap | allowed, `OVERAGE` | used 2,000, overage_used 1; denied after 1,000 more |

Grace answers `OK`, not `OVERAGE`, because the extra units are free: the reason tells the gateway what
to bill, and only cap overage is billed.

### 3.4.3 Retries counted once

A gateway that times out and retries must not charge the customer twice, and must give the client the
same answer as the first attempt. A call may carry a `request_id`. The quota script then stores its
answer for five minutes, in the same atomic step that counts the usage. A retry with the same id gets
the stored answer, denials included, and is not counted again. Storing the answer rather than a "seen"
flag matters: a retry of a denied call must be denied too, even if the customer was upgraded in
between. The answer is marked `replayed`, so the retry produces no second usage event.

Two limits remain. Burst is not deduplicated: a retry is still traffic, and it takes a burst token.
And the local denial of 3.4.4 answers before Redis, so a retry of a call that was allowed, arriving
after the quota ran out on that instance, is denied. It is not counted twice, but its answer differs
from the original.

### 3.4.4 Local denials and plan changes

After a `QUOTA_EXHAUSTED` answer the instance remembers the customer and the cost that was refused until
the reset time Redis returned. Further calls of that cost or more are denied without a Redis call. A
smaller call may still fit what is left, so Redis decides it. Each entry keeps a stamp of the plan's
quota terms. A call under a different plan ignores and drops the entry, so an upgrade lifts the denial
on the next call even if no plan-change message arrives.

Plans themselves are cached on each instance for five seconds. Figure 3.7 shows how a change reaches
every instance before that. A read in flight when the message arrives is discarded and sent again,
because it may have read the old plan. An instance that loses its subscription drops every cached plan
when it reconnects, because Pub/Sub keeps no messages for an absent subscriber. A plan change therefore
applies within the delay of the message, measured at 22 ms from starting the admin tool until two
instances held the new plan, and within five seconds if a message is lost while the connection looks
healthy.

![A plan change applied live](figures/uml/sequence_change.png)

*Figure 3.7: A plan change, applied while calls are running.*

### 3.4.5 Leased quota for large plans

An exact quota costs one Redis call per check, which is the right price for small plans: one chunk of a
200-a-day quota would be a visible share of the day. A plan of 100,000 calls a day or more takes its
daily quota from a lease, with the protocol of 3.5 and a chunk of at most 0.1% of the daily limit, so
C = 1,000 for the enterprise plan of 1,000,000. The lease is refilled by the quota script itself, with
the chunk as the cost and the hard policy, so a lease only ever takes units inside the plan. When the
day's counter has less than a chunk left, the lease takes what is left, and later calls take the exact
path, which applies the overage policy and the request id. Overage, which is billed, is therefore
always counted exactly.

The bound of 3.5.3 applies with no refill during the day. Units leased before midnight and used after
it were counted for the old day, so N instances admit at most limit + N × C in one day: 0.4% of the day
for four instances. Units leased and not used before the reset are an under-admission of at most N × C.
In the acceptance test four instances shared one customer of 100,000 a day, with demand above the
bound. They admitted exactly 100,000 units, with 1,253 quota calls for 12,048 checks. A leased call
does not deduplicate request ids: a retry inside the plan uses up one more unit, though it is never
billed as overage.

## 3.5 Lease protocol and the accuracy bound

### 3.5.1 Why leases

A strict check costs one Redis round trip, and its throughput on one instance is bounded by how many
round trips are in flight: an early baseline served 10,024 checks per second at a p99 of 10.5 ms with
64 concurrent calls. For a customer far below its limit, that round trip only confirms that tokens
remain. A lease removes it: each limiter instance takes a share of a token bucket from Redis in advance
and admits checks against it in its own memory, asking Redis again only when the share runs low. The
cost is accuracy: tokens one instance holds are invisible to the others. This section defines the
protocol, states the invariant it maintains, and derives the bound on the over-admission.

### 3.5.2 The protocol

A *lease* is the set of tokens of one (rule, key) bucket that one instance has already taken from
Redis. Redis remains the owner of the bucket: it refills the bucket over time with `token_bucket.lua`
and grants tokens to leases on request, atomically. Figure 3.8 shows the main steps.

1. **Hit.** A check of cost c takes c tokens from the lease with one compare-and-swap that never lets
   the count fall below zero. It takes no lock, allocates no memory and sends nothing to Redis.
2. **Single-flight refill.** At most one refill per lease is in flight. A check that finds the lease
   empty is parked; when the refill lands, the parked checks are answered in arrival order.
3. **Early refill.** A hit that leaves less than 30% of the current chunk starts a refill, so a key
   under steady load never waits for Redis.
4. **Top-up.** A refill asks Redis for `target − tokens held`, where the target is the chunk (or the
   cost of a parked check, if larger). After it lands, the lease holds at most one chunk.
5. **Large checks.** A check whose cost exceeds the chunk cap C skips the lease and is checked in
   Redis directly, on the same bucket.
6. **Adaptive chunk.** The chunk starts at the cap C = max(1, ⌊limit × p / 100⌋), where p is the rule's
   `lease_chunk_pct`. It doubles when checks found the lease dry while a refill was out, because demand
   outran one chunk within one round trip. It halves when the previous chunk lasted more than ten
   seconds, because its tokens sat unused where no other instance could use them. It never leaves
   [min(8, C), C].
7. **Denial.** When Redis reports the bucket empty, the lease denies locally until the retry time
   Redis returned, so a client hammering an empty bucket costs no further Redis calls.

![Two checks served by one lease refill](figures/uml/sequence_lease.png)

*Figure 3.8: Two checks that find a lease empty cause one refill; later checks need no call to Redis.*

### 3.5.3 Invariant and bound

**Invariant.** At any moment an instance holds at most C tokens of one bucket, apart from the instant
between a refill landing and the parked check that asked for those tokens taking them.

Steps 4 and 5 exist to keep this invariant; 3.5.4 explains how its absence was found.

**Theorem.** Let N instances serve one bucket of capacity `limit` and refill rate r, each holding at
most C tokens. Assume Redis time advances in line with elapsed time, so the bucket accrues at most
r·(b − a) tokens during the real-time interval [a, b]. The tokens admitted satisfy

    admitted(a, b) ≤ limit + r·(b − a) + N·C.

*Proof.* Every token admitted during [a, b] was either held by some instance at time a, or granted
by Redis during [a, b]: leases only hand out tokens that Redis granted. By the invariant, the
instances hold at most N·C tokens at a. Redis executes each grant atomically against the bucket,
which contains at most `limit` tokens at a and gains r·(b − a) during the interval, so it grants at
most limit + r·(b − a). Adding the two bounds gives the result. ∎

An exact token bucket admits at most limit + r·(b − a) over the same interval, so the over-admission
caused by leasing is at most **N × C in any window**. It is temporal, not cumulative: tokens taken
from Redis earlier are spent later, but no token is ever created, so over a whole day the leases
admit no more than Redis granted. The tuning rule follows directly. With four instances and the
default 10% cap, a burst limit of 1,000 may admit up to 400 extra checks in a window; a cap of 1%
reduces that to 40, at the cost of ten times more refills. Section 5.4 measures both.

### 3.5.4 Evidence: a seeded harness

The theorem holds only if the implementation keeps the invariant, which is hard to see in concurrent
code. A deterministic harness checks it. One to four engine instances share a fake Redis that executes
the arithmetic of `token_bucket.lua` at the moment it answers a call. It answers pending calls in an
order drawn from a seeded random generator, fails 2% of them, and runs under a fake clock with
occasional jumps of up to three seconds. Each seed draws a limit between 10 and 2,000, a refill rate,
and checks of cost 1 to 5 on up to three keys, then verifies the theorem over every window of
admissions. A failing seed prints itself and replays exactly.

The harness found two violations in the first version of the protocol:

1. The early refill added a full chunk on top of the up to 30% still in the lease, so an instance
   could hold 1.3 × C. One seed (N = 2, C = 9) admitted 18.79 tokens over the exact bucket in one
   window, against a bound of 18. The top-up rule (step 4) fixed it.
2. A check costing more than C made the lease hold more than C. One seed (N = 2, C = 1, costs up to 5)
   admitted 2.7 over the exact bucket against a bound of 2. Routing such checks to Redis (step 5)
   fixed it.

With both fixes, 100,000 seeds (165 million checks) keep the bound, and the worst window reaches
exactly N × C: the bound is tight, not merely safe. Section 5.4 repeats the test on a real cluster.

### 3.5.5 Alternatives considered

- **No lease (strict checks only).** Exact, but one Redis round trip per check: rejected for leased
  rules by the throughput argument of 3.5.1, kept for the daily quota, where exactness is the product.
- **Adding a full chunk at the watermark.** Simpler, but it breaks the invariant (3.5.4). The top-up
  costs at most 43% more refills in theory. Measured under load, it cost 14.7% more over 10,000 Zipf
  keys and 0.6% more over a million, because nearly every refill then fills an empty lease.
- **`fetch_sub` instead of a compare-and-swap loop.** Measured 2.5 to 2.7 times faster on one shared
  lease under contention, but a failed take must be undone, and while it is undone another thread
  can be denied although tokens exist.
- **Cooperative client-side leases**, as in Doorman [30]. They remove the shared store from the hot
  path but trust clients to respect their grants. Here the lease holders are the limiter instances
  themselves, so the bound holds by construction.
- **Starting chunks at the minimum** (8 tokens) and growing them. Only a dry lease doubles a chunk,
  and with early refills a steadily used lease is never dry, so a moderately busy key would stay near
  the minimum and one check in eight would cost a Redis call.

## 3.6 Deny cache and idempotency

Sections 3.4.3 and 3.4.4 described what the two mechanisms do for a customer. This section describes
how they are built and what they cost, since both sit on the path of every customer check.

### 3.6.1 Deny cache

A customer over quota or over its burst who keeps calling, a client stuck in a retry loop for instance,
must not cost a Redis call per attempt (goal G8).

**Structure.** The cache has 64 shards, each on its own cache line, with a hash map under a mutex and
an atomic count of the map's entries. A lookup hashes the customer id to a shard and first reads that
count. Few customers are over their limits at any moment, so almost every lookup finds an empty shard
and returns after that one atomic load, without the lock.

**Quota denials** hold the instant the denial ends, computed from the reset time Redis returned, the cost
that was refused, and the stamp of the plan (3.4.4).

**Burst denials** need more than a retry time, which depends on the cost that was denied; a plan with a
high refill rate also has a token back before Redis answers. The cache therefore keeps a copy of the
bucket Redis denied, refills it at the plan's rate, and takes from it the tokens of every call it lets
through. The copy only refuses, so it cannot loosen the limit, and a flood costs Redis the calls the
bucket could admit instead of one per attempt. This part was added in December, after the evaluation
had shown that a tenant over its burst slowed its neighbours (5.8, 5.14).

**Cost.** In a microbenchmark on 16 threads, the lookup that finds no denial runs at 2,089 million
lookups per second in total, against 12.2 million when every lookup took the shard's mutex. A flood on
one denied customer contends on one mutex and runs at 9.7 million lookups per second, more than 100
times the gRPC rate of one instance, so the lock stays.

**Correctness.** A denial recorded at the moment of a lookup in the same shard can be missed once;
that check then asks Redis, which denies too, so the cache can make an answer slower but never looser.
Instances do not share denials: N instances cost at most N extra quota calls per customer after the
quota runs out. Expired entries are dropped as a shard grows, so the memory follows the customers
denied today.

**Alternatives.** Asking Redis every time multiplies the cost of the round trip by the rate of the
flood. A deny list shared by the instances would let one denial serve all of them, at the price of
messages between instances, which this design otherwise avoids entirely.

### 3.6.2 Idempotency

**Mechanism.** The quota script stores a call's answer in the same call that counts it. The key carries
the customer's hash tag, so it lives on the same master as the counter: the call is counted and its
answer stored, or neither happens. No moment exists at which a retry could find the call counted but no
answer stored.

**Alternatives rejected.**

- *Recording the id first*, with `SET NX`, then counting: two round trips, and a failure between them
  leaves an id recorded for a call that was never counted, so its retry passes free.
- *Deduplicating in the limiter's memory*: a retry may reach a different instance.
- *Deduplicating in the gateway*: the retry may come from the client behind the gateway, through
  another gateway instance.

**Cost.** One stored answer costs 181 bytes of Redis memory (measured over 100,000 answers), held for
300 seconds: 543 MB at 10,000 such calls per second, 54 GB at 1,000,000. At that scale the price of
counting retries once is memory, not time, and a window of one minute would cut it by five.

**Limits.** Only the exact quota deduplicates; the burst limit and a leased quota (3.4.5) do not. An id
reused for another call within five minutes gets the first call's answer, so the gateway, which
generates the ids, must make them unique per call.

## 3.7 Failure policies and failure modes

### 3.7.1 What the limiter promises when Redis fails

A Redis outage must not become a limiter outage, nor a storm of retries that keeps Redis down. The
limiter therefore answers every check whatever Redis does, and the answer is decided in a fixed
order. A lease that still holds tokens keeps serving, because those tokens were granted before the
failure. When the lease is empty, or for a check that needs Redis directly, the customer's plan
decides: a plan that fails open admits the call as `UNVERIFIED`; a plan that fails closed, and any
customer whose plan was never read, is answered `UNAVAILABLE` with a retry time of one second. The plan
cache keeps answering with the last plan it read while Redis cannot be asked, so a customer keeps their
policy through an outage longer than the cache's five seconds.

Such a call is not counted, and so not billed, with one exception: if its script had already reached
Redis and only the reply was late, Redis has counted it. For a call that was served, that count is right.
A call that was refused can be sent again with the same request id, and gets the stored answer (3.6.2).

### 3.7.2 Detecting a failure: timeouts, retries and breakers

**Timeouts.** Every attempt has a deadline of 50 ms. A 10 ms timeout was tried first; under load it
fired while Redis was healthy, because replies waited tens of milliseconds behind a client's I/O
thread, which also finishes the gRPC calls it answers. With four clients, 50 ms was the smallest value
that raised no false alarm.

The deadline is the limiter's own, because the client library offers only an idle timeout per
connection, re-armed by any reply that arrives. The fault test (5.7) showed the difference: with 80 ms
of extra latency on one master, its connection was never idle for 50 ms, no call timed out, and that
master's customers waited about 250 ms instead of getting their plan's policy. The resilient layer now
answers every attempt at its deadline, whichever comes first of the reply and the deadline, and drops
the late reply. A slow or silent master then gives exactly its third of the customers their policy, at
a p99 under 4 ms, and recovers within a second. Section 4.6 describes the queue that holds the
deadlines.

**Retries.** A call that timed out may still have run, so only calls whose repetition cannot make a
limit looser are sent again: plan reads, and token-bucket scripts, where a repeat at worst takes one
more token. Scripts that count a quota are never retried by the limiter: a repeat would count the call
twice. A retried call waits a random 0.5 to 1.5 times an exponentially growing delay, so calls that
timed out together do not return together, and is sent at most twice.

![States of a circuit breaker](figures/uml/state_breaker.png)

*Figure 3.9: States of a circuit breaker. There is one per group of 256 hash slots.*

**Circuit breakers.** After 20 consecutive failures a breaker stops calls for 500 ms and then lets a
single probe through (Figure 3.9). An answer that is an error from Redis itself, such as a redirect,
does not count: Redis answered. The first version used one breaker for the whole cluster, on the
reasoning that one dead master among healthy ones could never produce 20 failures in a row. The fault
test of 3.7.3 proved the reasoning wrong: when a master dies, every call pending on its connections
fails at the same moment, and the breaker opened for every customer, including those on the two healthy
masters. There is now one breaker per group of 256 of the 16,384 hash slots, so a dead master opens
only the groups of its own slots.

### 3.7.3 Failover

When a master dies, the cluster promotes its replica after the node timeout, and the client must find
the new master. A script that meets a redirect or a lost node is sent once more after the client's slot
map has been refreshed. A quota script whose connection was lost is the exception, since it may already
have run. The cluster itself must be configured for partial service: with its default,
`cluster-require-full-coverage yes`, every node refuses every command from the moment a master is
marked failed until its replica is promoted.
Table 3.11 shows what a cluster set up this way does when a master dies.

*Table 3.11: A master killed under load (3 runs, open loop over 30 s, master killed at 10 s).*

| Stream | Offered | Answers while its slots were without a master | Recovery |
| --- | --- | --- | --- |
| Free customers, `customer` rule | 1,000 checks/s | 1,095 to 1,442 `UNAVAILABLE`, none admitted | 4 to 5 s |
| Pay customers, `customer` rule | 5,000 checks/s | 5,417 to 7,113 `UNVERIFIED`, none denied | 4 to 5 s |
| Leased rule `api_default` | 10,000 checks/s | leases served for 2 s, then 48 to 519 `UNVERIFIED` | 4 to 5 s |

During the outage exactly one third of each stream was affected, the share of the dead master's
slots, and no call failed. The four to five seconds are the node timeout of two seconds, the
promotion, and the first re-routed call.

### 3.7.4 Overload and shutdown

**Backpressure.** At most 10,000 checks may wait for an answer at once; beyond that a call is refused
immediately with `RESOURCE_EXHAUSTED`. This one bound limits the memory a Redis stall can consume. A
second bound proved necessary in the open-loop tests: with gRPC's default of unlimited concurrent calls
per connection, a load beyond capacity piled up thousands of calls per connection and collapsed even
with no limiter in the server. At most 100 concurrent calls per connection turned the collapse into
queueing that drains.

**Readiness.** The gRPC health service reports `NOT_SERVING` while every slot group's breaker is open,
that is while this instance reaches no Redis master, and during shutdown. A single dead master does not
count: every instance sees it, and the plans' failure policies already answer for it.

**Shutdown and crash.** On SIGTERM the server reports `NOT_SERVING`, drains its calls for up to five
seconds, and gives the unused tokens of every token-bucket lease back to Redis before it stops (72,194
tokens from 1,000 leases in 7 ms in a test). A crash loses the leased tokens instead. That makes the
limiter briefly stricter, never looser, and needs no recovery.
Table 3.12 sums up the failure modes.

*Table 3.12: Failure modes.*

| Failure | Detected by | Behaviour | Recovery |
| --- | --- | --- | --- |
| Redis master down | refused calls, 50 ms deadlines, slot-group breakers | leases serve; then the plan decides, for that master's slots only | replica promoted, calls re-routed, breaker probes close |
| Redis slow or silent | a 50 ms deadline per attempt | safe calls retried twice with jitter; then as master down | breaker probes, within 1 s |
| Connections dropped | connection errors | calls in flight at that moment follow the policy | reconnect at once |
| No master reachable | every breaker open | health `NOT_SERVING`; answers from leases and plan policies | first successful probe |
| Missed plan-change message | | old plan until the five-second cache lifetime ends | automatic |
| Limiter overloaded | in-flight count, calls per connection | `RESOURCE_EXHAUSTED`, or queueing on the connection | the client backs off |
| Limiter stopped | SIGTERM | drain, return leased tokens, flush usage events | none needed |
| Limiter crash | | leased tokens lost: stricter, never looser; up to one second of usage events lost | none needed |

## 3.8 Capacity model

Goal G5 asks for about 1,000,000 checks per second across a cluster. No machine available to this
thesis can produce that load, so the design uses a model to size the cluster from the throughput of one
instance and one Redis master. Section 5.11 fills it in with measurements and lists what it assumes.

**Redis masters.** For a rate R of checks per second, the masters needed are R × k / m, where k is the
number of script calls per check and m the calls one master absorbs. The design decides k: about 0.02
for a leased rule on busy keys, one for a customer check whose burst and quota share a script, and two
before December. One customer's keys all live on one master, so a single customer's exact checks can
never exceed what one master does: one reason large plans lease their quota.

**Plan reads** add to that. Each instance reads each active customer's plan once per cache lifetime T
of five seconds, so N instances and A active customers cost N × A / T reads per second. For 100,000
active customers and 50 instances that is 1,000,000 reads a second, as many as the checks themselves.
Two changes would remove most of them. The lifetime only bounds how long a lost plan-change message
goes unnoticed (3.4.4), so a lifetime of one minute would cut the reads by twelve. A gateway that sends
each customer to one instance, by consistent hashing for example, would cut them to A / T, and would
also shrink the lease bound for that customer from N × C to C. Neither is built.

**Limiter instances.** Their number is R divided by the rate one instance sustains at the latency the
operator accepts. For leased rules that rate is set by gRPC's cost per call, not by the limiter
(5.10), so batching checks in one call lowers the number most.

**Memory.** Stored answers dominate if every call carries a request id: 54 GB across the cluster at
1,000,000 calls per second (3.6.2). Plans, counters and buckets grow with the customers, not with the
rate: measured, about 420 bytes per customer active today.

## 3.9 Merchants: one service, many API owners

Sections 3.1 to 3.8 serve one API owner. The service is meant to be sold to many: each API owner (a
**merchant**) has its own customers and plans, and must not see or affect another's. This section adds
that layer. It changes how a call is named, not how it is decided.

### 3.9.1 Who is calling

A call carries its merchant's API key in the gRPC metadata `x-api-key`. The service resolves the key to
a merchant before any engine work, and refuses a call without a known key with `UNAUTHENTICATED`.
- **Keys are stored hashed.** Redis maps the SHA-256 of each key to its merchant, so a copy of Redis
  does not hand out working keys. A new key is shown once.
- **No lock and no round trip per call.** Each instance loads the hashes at start and again on a control
  message. A load that fails is repeated until Redis answers, because the message is sent only once. Each
  gRPC thread keeps the keys it has resolved, and drops them when a new index is published, so a revoked
  key stops at its next call.
- **Encrypted on the way.** Whoever reads a key can use it, so the server runs with TLS when gateways
  reach it over a network the platform does not own.

Rejected alternatives:
- *A merchant field in the request:* any caller could claim to be any merchant.
- *A Redis read per call:* a round trip on every call, the cost leases exist to avoid.
- *A TLS client certificate per merchant:* stronger, but every merchant's gateway would then manage
  certificates. It remains possible later.

### 3.9.2 Isolation by name

The service turns customer `cust:42` of merchant `acme` into the key `acme|cust:42` before the engine
sees it. Every Redis key, plan, lease, cached denial and usage event below the service is built from
that key, so merchants share nothing but capacity. A merchant id cannot contain `|`, so the name is
unambiguous. The hash tag stays per customer (3.3.3), so a merchant's customers spread over all
masters.

Rejected alternatives: *a Redis database per merchant*, because Redis Cluster has only one database;
and *a cluster per merchant*, whose cost would grow with the number of merchants, not with the traffic.

### 3.9.3 Limits that are not fixed

Each customer's plan hash holds its own numbers (3.3.2); a plan is a template copied into it.
- **A catalogue per merchant:** a merchant defines its plans with any numbers; the platform's plans
  remain the defaults.
- **Custom limits:** any field of one customer's plan can be set for that customer alone.
- **Boosts:** extra units until a given time, for example +500 for a day in an emergency.
- **Monthly quotas:** the quota counts per UTC calendar month instead of per day.

Every change is written first, then announced on `plan-changes`, so it applies on the next call on
every instance. The Redis clock decides both when a boost ends and when a month turns, as it decides
the daily reset, so instances never disagree. A lease cannot see that clock, so monthly and boosted
quotas take the exact path; plain daily plans keep the leased path of 3.4.5.

### 3.9.4 A paying customer at the limit in an emergency

A paying customer that runs out in the middle of its busiest hour should not simply be cut off. Table 3.13
lists what it can get instead.

*Table 3.13: What a customer at its quota can get.*

| Answer | Policy | What the customer gets |
| --- | --- | --- |
| Block | `hard` | an outage at the worst moment |
| A bounded grace | `grace`, for example +10% | survives small spikes, free |
| Allow now, bill later | `cap` (`postpaid` in the API): counted as billable overage, up to a spending cap | no outage; pays for the overage |
| A boost | granted by the merchant, until a time | no outage, on the merchant's terms |
| A prepaid top-up | bought by the customer, for this period | no outage; paid in advance |

The recommended default is to block Free plans, and to give paid plans a small grace, then billable
overage up to a spending cap per quota period. The cap is what keeps a faulty client from running up an
unbounded bill.

### 3.9.5 Managing the service

A management API changes what the limiters answer, while the limiters answer checks. The two meet only
in Redis. Every change is one atomic script on the customer's hash, followed by the plan-change message
of 3.4.4. The API's main choices, each against the alternative it rejects:

- **Two credentials per merchant:** a check key for its gateway's calls to the limiter, and a
  management key for the API, both stored as hashes. A gateway that leaks its key cannot change plans.
  The merchant always comes from the credential, never from the URL. *Rejected:* the merchant in the
  path, checked against the key, where a single missing check would open another merchant's customers.
- **Top-ups belong to a period.** The plan hash holds the prepaid units and the period they were bought
  for, and the script adds them only in that period, so they end without a cleanup job. A top-up request
  may carry an idempotency key, so a client retrying after a timeout does not buy twice. *Rejected:* a
  separate counter of prepaid units, which a plan change or a new period would have to reset in a
  second place.
- **Alerts come from the quota script,** the one place that sees a threshold being crossed atomically.
  It publishes the first time in a period that a customer reaches 80% of its limit, reaches the limit,
  goes into billed overage, or is denied. A separate notifier sends each alert, signed, to the
  merchant's webhook, so nothing is added to the request path. The cost is that an alert is lost while
  the notifier is down, because Pub/Sub keeps no messages; the same state stays readable through the
  API. *Rejected:* a scan of counters for crossings, which grows with the number of customers and
  reports late.
- **The platform calls only public addresses.** A webhook URL is chosen by the merchant, so it could
  point the platform at its own internal network. URLs that resolve to private, loopback, link-local or
  reserved addresses are refused, when registered and again before every delivery. A delivery connects
  to the very address that was checked, so a name that answers a public address first and a private one
  next (DNS rebinding) cannot redirect it.
- **Hardening.** Keys are rotated without a gap. After 20 failed authentications in a minute, the
  client's address is refused, before the key is looked at. Every change is in an audit log, with who
  made it, when, and the request with its secrets masked. One middleware writes it, so no endpoint can
  be left out.

### 3.9.6 Metering and invoices

A merchant bills its customers for what the service admitted, so the numbers on an invoice must be the
numbers the quota decided with. The service keeps them where they are made.
- **Counted in the decision.** The quota script also keeps the calendar month's totals in the
  customer's counter, in the same atomic step as the decision: units within the plan, and billed
  overage units. This holds for a daily quota too, since invoices are monthly.
- **Kept until invoiced.** When a new month begins, the script files the last month's totals as a field
  of their own, if it had billed overage, and keeps the counter 35 days past its month, so the billing
  job finds it even if the customer never calls again. A counter with nothing to bill expires after its
  period, so a flood of unknown customer ids costs no more memory than before.
- **One invoice per customer and month** (Figure 3.10): the plan's monthly fee, the billed overage at
  the plan's price, and each top-up at the price recorded when it was bought. Amounts are integers in
  cents, each line rounded half up once. The invoice id names the customer and the month, so closing a
  month again writes nothing twice. A change of fee during the month is recorded with its time, and the
  invoice charges each fee for the part of the month it was in force.
- **Charged without a card number.** The card is typed into the payment provider's form, which returns
  a token. The service keeps only the provider's customer id and charges it when the month closes, with
  the invoice as the idempotency key. A card number sent to the API is refused. The provider here is a
  sandbox that takes a real provider's test tokens.
- **Months from the subscription date,** if the merchant chooses: a customer's month then starts on the
  day it joined. A billing month never moves back, so a filed month is never reopened and overwritten.
- **Persistence.** Redis appends every write to a file and syncs it once a second, so a restarted node
  keeps its counters, less at most the last second. Replication stays asynchronous, so a killed master
  can still lose writes it had not passed on (5.13.3).

![Closing a month into invoices](figures/uml/sequence_billing.png)

*Figure 3.10: Closing a month into invoices.*

Rejected alternatives:
- *Invoices from usage events:* exact enough for reports, but best effort, written per instance and
  dropped when a buffer is full. Reconciling them against the counters is kept as a check.
- *A billing database written on every call:* a second write on the request path, and a second record
  that could disagree with the decision.
- *Waiting for a replica on every quota write (`WAIT`):* closes the failover gap, but adds a replication
  round trip to every exact check.

### 3.9.7 Protecting the merchant's backend

A quota is a count per day or month; a backend fails on calls per second. Quotas can be sold beyond
what a backend takes at once, because not every customer uses its quota at the same moment.
- **A capacity per merchant.** The merchant sets how many calls a second its backend takes from all its
  customers. It is a token bucket keyed by the merchant and served from leases (3.5): one merchant's
  capacity is one hot key, the case leases serve best. N instances admit at most the capacity plus
  N × C. It is taken after the customer's own burst and before its quota, so a call it refuses is never
  counted or billed. While Redis says the capacity is out, a call is refused from the lease alone,
  before any script runs.
- **A reserve for paying customers.** A share of the capacity (for example 20%) is a second bucket,
  which only plans with a fee may use. Under a flood, Free calls exhaust the first bucket and are
  refused, while paying customers still get the reserve.
- **A check rate per merchant.** The platform protects itself too: the operator sets how many checks a
  second it takes from each merchant, so one merchant's flood costs the others little. It is taken
  before any other step, for any rule, at the cost of a lease hit.
- **Endpoint weights** need no new mechanism. A gateway already sends a cost per check (F1), so an
  expensive endpoint takes more of the capacity.

Rejected alternatives:
- *An exact check of the capacity on every call:* one hot key per merchant on one master serialises
  every call of that merchant.
- *A priority queue in the limiter:* queueing would hold calls the limiter must answer at once; the
  reserve gives the same guarantee with a refusal instead of a wait.
- *A reserve taken from the same bucket by a threshold* (Free refused below 20% of tokens): a lease
  cannot see how many tokens the shared bucket holds, so the threshold would leak by N × C.

### 3.9.8 The merchant portal

A merchant runs its business from one web page, served by the management API. The page has no state of
its own: every value it shows is read from the API, and every button is one API call. It shows the
month's admitted calls and billed overage, the customers with their use of the period, and one
customer's terms and invoice so far. It can move a customer to a plan, set limits, grant a boost or a
top-up, suspend and resume, define plans, set the capacity and its reserve, download invoices and set
the webhook.
- **Signed in with the management key,** sent as a bearer token to the same server and kept only in
  the browser tab's session storage.
- **Built against the usual attacks on a web page.** A strict Content Security Policy lets the page load
  scripts, styles and data only from its own server and runs no inline script. Every value from the
  server is written into the page as text, never as markup. A top-up from the page carries a new
  idempotency key, so a double click does not buy twice.

Rejected alternatives: *a separate web application*, a second deployment and a build step for a page
that only calls the API; and *a session cookie*, which the browser would also send on requests that
other sites start, so it would need protection against cross-site request forgery.
