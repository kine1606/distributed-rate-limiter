# Evidence: a last review of the limiter (2026-12-29)

Before: commit d0c71c2. After: the commit that adds this file. The code that decides a call was read once
more, end to end: `lua/`, the engines, the deny cache, the Redis backends, the plan cache, merchants' keys,
and the billing job. Three faults were found. Each was reproduced on a real Redis before it was changed.

## The faults

**1. A refused large call refused the customer's smaller ones** (`src/lease/deny_cache.h`). The instance
remembered "out of quota" without the cost that was refused. One limiter, a plan of 200 a day:

| Call | Before | After |
| --- | --- | --- |
| cost 195 | allowed, 5 left | allowed, 5 left |
| cost 10 | refused, 5 left | refused, 5 left |
| cost 1 | **refused until midnight** | allowed, 4 left |

Calls of cost 1 only, as in most of the evaluation, never met it. No quota was ever exceeded by it: the
customer got less than the plan, not more. An entry now keeps the refused cost and answers only calls as
large.

**2. A clock stepping back over the end of a period reopened it** (`lua/quota.lua`). A counter from another
day was reset, also when that day was tomorrow. The script was run with its `TIME` call replaced, plan of
200 a day:

| Redis time | Call | Before | After |
| --- | --- | --- | --- |
| 23:59:50 | cost 200 | allowed | allowed |
| 00:00:01 | cost 1 | allowed, new day | allowed, new day |
| 23:59:55 (stepped back) | cost 200 | **allowed: the finished day again** | refused, still the new day |
| 00:00:02 | cost 200 | **allowed: the new day again** | refused |

The counter now stays in the next period when that period starts within an hour. A step back of more than an
hour is taken as a clock that was wrong before, and starts a new count as earlier, so that no customer
waits a day or a month for the clock to catch up. Billing months already had such a guard.

**3. A failed reload of merchants' keys was not repeated** (`src/server/merchants.h`, `main.cc`). A change of
keys is announced once. If Redis did not answer the reload, the instance kept its old keys until the next
change, a lost subscription or a restart. A key was revoked while the master holding the keys was paused for
1.5 s (`CLIENT PAUSE`), and tried again 5 s later: **accepted in 3 of 3 runs before, refused in 3 of 3 after.**
The server now repeats a failed reload every 100 ms until it succeeds.

## Why the tests had missed them

- The reference model of the property tests made the same assumption as the engine about the first fault.
- Their clock only moved forward. Redis's clock now steps on its own, by up to a minute either way, and
  sometimes back over the last midnight.
- A unit test held that a failed reload keeps the old keys in use, which is right, but nothing asked for the
  next reload.

`tests/eval/planted_bugs.py` had also drifted since December 27: five of its ten bugs no longer matched the
code or the path the tests use. All are repaired, and the first two faults above were added: 12 of 12 caught.

## Tests after the changes

| Check | Result |
| --- | --- |
| Release build | 364 of 364: 294 unit and property, 47 script, 22 integration, 1 Python tool suite |
| Property tests, 20,000 histories in each of 4 configurations | 22,589,028 checks, all equal to the model; 156,802 clock steps and 51,621 day rollovers per configuration |
| Leased quota, 20,000 histories | 80,490 days, never beyond the plan |
| AddressSanitizer | all 363 C++ tests pass, no report |
| ThreadSanitizer | 341 C++ tests pass, no report; the 22 that start a gRPC server are skipped (4.8) |
| Management API, billing, notifier, TLS, gateway example | 48 of 48 |

`quota.lua` costs the same: a median of 31.63 µs per call before and after (40 alternating rounds of 5,000
calls in pipelines of 500, quartiles 28.5 to 39.3 and 27.9 to 38.5). The throughput measurements of Chapter 5
were not repeated.
