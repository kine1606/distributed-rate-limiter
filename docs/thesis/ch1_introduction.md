# Chapter 1. Introduction

## 1.1 Context and motivation

A growing share of software is sold not as a product to install but as an API that customers call over
the network. Large language models, one-time-password messages, maps, payments and market data are all
sold in the same way: a customer signs up, receives an API key, chooses a plan, and pays for a quantity of
calls. A free plan might allow 200 calls a day, a paid plan 2,000, an enterprise contract a million. Most
plans also limit how fast calls may arrive, for example 2 calls a second on the free plan, to protect the
provider's backend and to stop one customer's burst from slowing down the others.

Every call therefore raises a question that must be answered in real time, before the call is served: has
this customer already used what they paid for? The component that answers it is a rate limiter, or more
precisely a quota service: it holds each customer's usage, compares it with the plan, and returns allow or
deny. Its answer must be correct, because the quota is the thing being sold. It must also be cheap,
because it is paid on every call, including the great majority that come from customers nowhere near
their limit. These two demands pull in opposite directions, and this is what makes the topic worth a
thesis.

Most API owners do not want to build this component, so it can itself be sold as a service. Three parties
then meet in it:

- **The platform** runs the service and admits API owners.
- **A merchant** is an API owner that buys the service. It defines its own plans with its own prices, signs
  up its own customers, and asks the service for a decision from its API gateway before serving each call.
- **A customer** is one of the merchant's users, known by an id the merchant chooses. It never calls the
  service directly.

## 1.2 Problem

**Correctness.** A quota is a promise in both directions. A limiter that admits more calls than the plan
allows gives away the product; one that admits fewer blocks a customer who has paid. Exactness is harder
than it looks once the service runs as several instances behind a load balancer. Two instances that each
read "199 used" and each admit one more call have admitted 201. A client that retries after a timeout must
not be charged twice. A customer who upgrades at noon expects the higher limit on the next call. And every
instance must agree on when "today" ends, or a customer is reset twice or not at all.

Widely used gateways do not promise exactness. Amazon API Gateway documents that "usage plan throttling
and quotas are not hard limits, and are applied on a best-effort basis. In some cases, clients can exceed
the quotas that you set" [4]. Kong's rate limiting plugin offers a `local` policy whose counters diverge
between nodes, and a `redis` policy that is accurate only when it synchronises on every request [20].
Approximation is reasonable for protecting a backend from overload. It is not a reasonable way to enforce
a plan that a customer pays for.

**Throughput.** The obvious way to be exact is one counter per customer in a shared store, updated
atomically on every call. Every check then costs a network round trip, and the store sees every API call
of every customer. At a large API platform, with something like a million checks a second, that round trip
dominates both the latency added to each call and the cost of running the limiter. The customers who make
most of the traffic, those far below their limits, pay for an exactness that most of their calls do not
need.

**Many merchants.** Selling the limiter to many API owners adds four demands. One merchant must not see,
change or slow down another's customers, though they share the cluster. A merchant changes limits while its
customers are calling: an upgrade, a temporary boost, a suspension. The numbers on its invoices must be the
numbers the limiter decided with, also when a Redis master fails. And its backend has a capacity of its
own: quotas sold per day can all arrive in the same second, and the merchant would then rather turn away
its free users than its paying ones.

The problem this thesis addresses is how to be **exact where it matters, the quota, and fast where it
matters, the high-volume rate check**, with the price of the speed, a bounded inaccuracy, stated and
measured. Then it is how to offer that limiter to many merchants, isolated from each other, with invoices
that equal the metered usage.

## 1.3 Goals

Table 1.1 lists the goals. The later chapters refer to them by number.

*Table 1.1: The goals of this thesis.*

| Goal | Statement |
| --- | --- |
| G1 | A daily quota is never over-admitted, under concurrent calls to any number of limiter instances. |
| G2 | A retried call (same request id within five minutes) is counted once. |
| G3 | A plan change applies on the customer's next call and keeps the day's usage. |
| G4 | One reset moment for every customer and instance: 00:00 UTC by the Redis clock. |
| G5 | About 1,000,000 checks per second on a cluster, reached by adding instances and Redis masters. |
| G6 | Latency per check: p50 below 500 µs, p99 below 2 ms. |
| G7 | Over-admission of a leased limit is at most N × C (N instances, lease chunk C), and measured. |
| G8 | Floods over a limit are refused locally; an overloaded instance sheds load explicitly. |
| G9 | Behaviour is documented per plan for when Redis is slow or unavailable. |
| G10 | One merchant cannot read, change or slow another's limits. |
| G11 | A limit change or a boost applies on every instance within 1 s. |
| G12 | An invoice equals the metered usage exactly, retries included. |
| G13 | Billed overage never exceeds the customer's spending cap. |
| G14 | A merchant's backend never receives more than its capacity plus N × C, and paying customers keep their reserve under a flood of Free calls. |

G1 to G9 come from the limiter itself, G10 to G14 from selling it to many merchants. G5 is a figure for a
cluster that one laptop cannot produce. It is estimated from measurements of one instance and one Redis
master with every assumption stated (5.11), and never reported as a measurement.

## 1.4 Object and scope

The object of study is the decision a rate limiter makes for one API call, and the state behind it: how the
state is kept exact when many instances share it, how often it must be consulted, and what happens when it
cannot be reached.

In scope are the limiter, its Redis scripts, the management API and merchant portal, invoices made from
metered usage, and charging them through a payment provider's sandbox. Out of scope are:

- **a payment business:** taxes, refunds and collecting debts;
- **more than one region:** all instances and Redis masters are in one data centre;
- **identifying the end user:** the merchant's gateway authenticates its users and passes on a customer id.

The performance tests ran on single machines, a laptop and cloud VMs. How the service scales over
several hosts is therefore estimated, not measured (5.15).

## 1.5 Approach

The thesis builds a quota and rate limiting service in C++20, gRPC and Redis Cluster, and treats the two
kinds of limit differently.

**The daily quota is checked strictly.** Every call runs one Lua script in Redis that reads the customer's
usage for the current UTC day, compares it with the limit of the customer's plan, and increments it. Redis
runs a script to completion before any other command [26], so two instances can never both take the last
unit. All keys of one customer share a hash tag and so live on one master [25]: each check is one round
trip to one node, while the cluster as a whole scales out.

**A rate limit is served from local leases.** Each instance takes a chunk of a token bucket from Redis and
hands it out from its own memory with atomic operations. A check that finds a token costs one
compare-and-swap and no network round trip. The price is that tokens held by one instance are invisible to
the others: with N instances and chunk size C, at most N × C tokens are outside Redis, which bounds the
over-admission. Handing out rights for a limited time goes back to Gray and Cheriton's leases for cache
consistency [11], and YouTube's Doorman applied it to rate limits [30]. This thesis applies it to a
server-side token bucket, and derives and measures the bound.

**One call of a customer** meets both. Suspended customers, and those known to be over their burst or their
quota, are refused from the instance's memory. For the others, one script decides the burst limit and the
quota in one round trip, and a call refused by the burst limit does not use the quota.

**Merchants** are a layer around this core. A call carries its merchant's API key; the service resolves it in
memory and names the customer `<merchant>|<customer>`, so every key, lease and cached denial is the
merchant's own. A control plane writes merchants' changes to Redis and announces them to every instance.
The quota script keeps each month's billable totals in the same atomic step as the decision, and invoices
are made from them. A merchant's capacity is one more token bucket served from leases, with a reserve for
plans with a fee.

## 1.6 Contributions

1. **A quota design that is exact under concurrency, retries and plan changes.** Daily counters use the UTC
   day of the Redis clock and store what was used, not what remains, so a plan change rewrites nothing. With
   them go deduplication by request id and three overage policies. Quotas were exact in 20 of 20
   adversarial runs on four instances (5.2).
2. **A lease-based fast path with a derived and measured accuracy bound.** Leases live in a lock-free table
   with single-flight refills. The bound N × C is proved in Chapter 3. On four instances the worst case
   came close to it and never passed it while the clock was steady, as a model of the protocol predicts to
   within 0.4 tokens (5.4).
3. **A multi-tenant service with metering inside the decision.** Merchants are isolated by name on a shared
   cluster, limits change while calls are running, invoices are made from totals that the quota script keeps
   atomically, and a merchant's capacity has a reserve for paying customers. Each is tested on the real
   limiter (5.12, 5.13).
4. **An evaluation that others can repeat.** It tests correctness and cost separately, removes each mechanism
   in turn, injects faults, and plants bugs to see whether the tests catch them. Scripts and dated records
   are published with the code, including the results that went against the design: a burst flood that
   reached Redis on every call led to a change that was then measured (5.14).

## 1.7 Structure of the thesis

Chapter 2 introduces the algorithms, Redis, gRPC and related systems. Chapter 3 presents the design:
requirements, architecture, data model, quota logic, the lease protocol with the derivation of its bound,
failure policies, a capacity model, and merchants. Chapter 4 describes the implementation and the test
approach. Chapter 5 evaluates the service against each goal. Chapter 6 concludes with the results, the
limitations and future work.
