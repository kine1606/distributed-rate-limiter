# Chapter 2. Background and related work

This chapter introduces what the design in Chapter 3 builds on: the algorithms used to limit request
rates (2.1), the properties of Redis that make an exact distributed counter possible (2.2), and the gRPC
stack that carries every check (2.3). It then compares the existing systems and research (2.4), and states
what they leave open (2.5).

## 2.1 Rate limiting algorithms

A rate limiter decides, for each request of a client, whether it fits within a limit of the form "at most
L units per period T". The algorithms differ in what they remember, and therefore in how they behave at
the edges of a period.

### 2.1.1 Fixed window counter

Time is cut into windows of length T, and each client has one counter per window. A request is admitted if
the counter is below L, and increments it. The state is one integer per client, which expires with its
window.

The cost of this simplicity is the window edge. A client that sends L requests at the end of one window
and L more at the start of the next has had 2L requests admitted within a few milliseconds. A script test
of this project shows it: with a limit of 10 a second, the fixed window admits 20 requests within about
170 ms across a boundary, the sliding window at most 11.

### 2.1.2 Sliding window

A sliding window log stores the time of every admitted request, and admits a new one if fewer than L of
them fall within the last T. It is exact, but its memory grows with L.

The sliding window counter approximates the log with two fixed-window counters, the current and the
previous one. It estimates the requests of the last T as the current count plus the previous count,
weighted by the part of the previous window that still overlaps. Cloudflare uses this approximation. It
assumes a constant rate during the previous window, "but in practice it proved to be good enough"
[7]. The state is two integers per client, and the edge burst disappears.

### 2.1.3 Token bucket

A token bucket has a capacity b and a refill rate r. It starts full. A request of cost c takes c tokens if
they are present and is denied otherwise, and tokens are added at rate r up to the capacity. Over any
interval of length t the bucket admits at most b + r·t units: a burst of size b after a quiet period, and
the rate r after that. The same structure is used in network traffic conditioning, where RFC 2697 defines
a marker based on token buckets [19], and Amazon API Gateway describes its throttling in the same terms
[3].

A token bucket needs two numbers per client, the token count and the time of the last refill, because the
tokens due since then can be computed when the next request arrives. Two details matter for a distributed
limiter and return in Chapter 3. "Now" must come from one clock for every instance, or two instances
compute different refills for the same bucket. And repeated fractional refills accumulate floating-point
error unless the state is kept in integers, for example in thousandths of a token.

The leaky bucket, in which requests drain from a queue at a fixed rate, smooths traffic instead of
allowing a burst. That suits traffic shaping more than API quotas, where a burst within the allowance
should be served at once.

### 2.1.4 Why a quota and a token bucket together

A daily quota is a fixed window of one day that starts at midnight in an agreed time zone. It is the unit
customers buy, easy to state in a price list and to reconcile with a bill. The edge burst of 2.1.1 is
acceptable for it, because the customer pays for the count per day and not for the shape of the traffic.

The two limits answer different questions and tolerate different errors. The **quota** asks whether the
customer has used what they paid for. It is small for most customers, it is money, and it must be exact.
The **burst limit** asks whether the customer is calling too fast right now. It protects the backend, it is
checked at the full request rate, and an error of a few tokens is harmless as long as it is bounded. A
token bucket is the natural burst limit, because its state is constant and it allows the short bursts that
real clients produce. Using the two together lets a design spend exactness only where it is needed, which
is the central decision of Chapter 3.

## 2.2 Redis

Redis is an in-memory data store. Four of its properties carry the design: commands run on a single
thread, Lua scripts are atomic, a cluster partitions keys by hash slot, and replication is asynchronous.

### 2.2.1 Atomic scripts

Redis executes commands one at a time on one thread, so every command is atomic with respect to every
other. A check that reads a counter, compares it with a limit and writes it back is not one command,
though, and sent as separate commands it would let two clients read the same value and both write an
increment.

Lua scripts close that gap. "Redis guarantees the script's atomic execution. While executing the script,
all server activities are blocked during its entire runtime" [26]. A read, compare and write in one script
is therefore one indivisible operation, however many limiter instances call it. The same blocking is a
constraint: a slow script blocks every client of that node, so scripts must do constant work.

Three rules of the scripting model shape the client.

- **The script cache is volatile.** A client calls a cached script by the SHA1 digest of its source
  (`EVALSHA`). The cache may be cleared by a restart or a failover, and the call then fails with `NOSCRIPT`
  [26]. The client must be ready to send the source again.
- **Keys must be declared.** "All names of keys that a script accesses must be explicitly provided as input
  key arguments" [26], because a cluster routes the call by them.
- **A script may read the clock.** Since Redis 7.0, scripts are always replicated by the writes they
  produce, so a script may call `TIME` before it writes [26]. Taking the time from the node that owns the
  key gives every limiter instance the same clock for that key.

**Pipelining.** A client may send several commands without waiting for each reply, so throughput is not
bound to one round trip per call. An early test of this project reached about 290,000 script calls a
second from one sending thread with one connection per master, on a cluster of three masters on one laptop.

### 2.2.2 Redis Cluster

Redis Cluster splits the key space into 16,384 hash slots. A key's slot is `CRC16(key) mod 16384`, and each
master owns some of the slots [25]. A client that asks the wrong master receives a `MOVED` reply that names
the owner, and updates its map.

A script that touches several keys works only if they are all in one slot. Hash tags make that
controllable: if a key contains a part in braces, only that part is hashed [25]. Keys such as
`{cust:42}:plan` and `{cust:42}:daily_quota:q` all hash `cust:42`, so one customer's state lives on one
master, and one script can update all of it atomically. Different customers still spread over the masters.
The cost is that one very hot customer cannot be spread over several masters. Chapter 3 addresses that case
with leases.

### 2.2.3 Replication and failover

Each master can have replicas that receive its writes asynchronously. If a master fails, the cluster
promotes a replica after the node timeout. The specification states the consequence: there are "small
windows where acknowledged writes can be lost" [25]. For a quota counter this means that a failover can lose
a few increments. Chapter 3 treats this as a limitation, and Chapter 5 tests it.

Without a replica, an early test showed what a client must handle. When one of three masters stopped, calls
for its slots failed at once. After the node timeout every master, the two healthy ones included, answered
`CLUSTERDOWN`, which is the default behaviour. After the restart the node had lost its script cache and
answered `NOSCRIPT`.

## 2.3 gRPC and Protocol Buffers

API gateways call the limiter over gRPC, a remote procedure call framework that carries Protocol Buffers
messages over HTTP/2.

**HTTP/2** multiplexes many concurrent requests over one TCP connection [27]. A gateway can keep thousands of
checks in flight without thousands of connections, and a slow check does not block those behind it. A lost
TCP packet still delays every request on the connection [27].

**Protocol Buffers** define the messages in a schema that is compiled into any client language. Two of its
properties shape the API of Chapter 3. A field is identified on the wire by its number, so numbers must
never be reused [10]. And a field that was never set reads as zero, so an enumeration whose zero value meant
"allowed" would turn a server bug into an apparent success. The zero value is therefore reserved for
"unspecified".

**Status codes, deadlines and retries.** A call ends with a status code such as `OK`, `INVALID_ARGUMENT`,
`RESOURCE_EXHAUSTED` or `UNAVAILABLE` [15]. A client sets a deadline per call, after which the call fails instead
of waiting; without one, gRPC waits without limit [13]. A client can also be told to repeat calls that failed
with certain codes [14], and `UNAVAILABLE` is the usual one. This matters for the API: if the limiter reported
"Redis is down" as `UNAVAILABLE`, clients would repeat the call against a store that is already struggling.
The API therefore reports such a decision inside an `OK` response.

**The callback API** of gRPC's C++ server lets a handler return at once and finish the call later, from any
thread. A check that waits for Redis occupies no server thread, and a check served from a local lease
finishes at once.

## 2.4 Related work

### 2.4.1 Research

The problem of several limiters that must act as one was studied for network traffic before it was studied
for APIs. Raghavan et al. present "distributed rate limiters, which work together to enforce a global rate
limit across traffic aggregates at multiple sites" [24]. Their limiters exchange estimates of the local
demand by gossip. They then emulate one central token bucket, drop packets in proportion to the excess, or
split the limit in proportion to the flows at each site. Operators choose between communication cost and
accuracy. The
result suits bandwidth, where an error drops or delays packets that will be sent again. A quota that is
billed cannot be estimated in this way.

Gray and Cheriton introduced the lease, "a contract that gives its holder specified rights over property
for a limited period of time" [11], so that cached copies of files stay consistent. The time limit means that a
failed host costs performance and not correctness. Doorman, developed at YouTube, applied the idea to rate
limits [30]: clients receive a share of the capacity as a lease, refresh it, and limit themselves within it.
This removes the shared store from the path of a request, but relies on every client to respect its lease.

Guan describes a limiter on Redis Cluster that keeps the time of each request in a sorted set, and updates
it in one Lua script [16]. The design is exact as long as Redis is, pays one call to Redis for every check, and
accepts that a failover loses counts. It does not treat quotas that are billed, or what the limiter answers
while Redis is down.

In Vietnamese there are engineering articles on how to limit requests with one counter in Redis [1],
[2]. They cover a single application and do not discuss several limiter instances or paid quotas. A web
search in December 2026 found no academic publication from Vietnam on this topic.

### 2.4.2 Existing systems

Table 2.1 compares systems in use by three properties: whether a limit is enforced exactly across
instances, what a check costs, and in what form the system is offered.

*Table 2.1: Rate limiting systems compared (from their documentation, October 2026).*

| System | Exact across instances? | Cost of a check | Form |
| --- | --- | --- | --- |
| Amazon API Gateway [3], [4] | no: "applied on a best-effort basis" | inside the gateway | managed service |
| Kong rate limiting plugin [20], [21] | `local`: no; `cluster`: yes; `redis`: only if synchronised on every request | local memory, a datastore, or Redis | plugin of the Kong gateway, open source |
| Envoy ratelimit [8] | yes, per Redis counter | one gRPC call and one Redis update; denials from a local cache | Go service, open source |
| Unkey [28] | converges within seconds (vendor's statement) | a check in the nearest region | managed service, open source |
| Upstash Ratelimit [29] | yes, per Redis counter in one region | one call to Redis | client library, open source |
| Doorman [30] | if every client respects its lease | local | open source Go service, archived in 2024 |
| Gubernator [17] | yes, at the peer that owns the limit; `GLOBAL` mode: no | a batched call to the owner; `GLOBAL`: local | Go service without Redis, open source |
| Bucket4j [5] | yes; with the `delaying` option: no | a remote store, or local up to a threshold | Java library, open source |
| This thesis | quota: yes; leased limits: within N × C, measured | quota: one Redis round trip; leased limits: one atomic operation | C++ service with Redis Cluster |

**Gateways.** Amazon advises its customers: "Don't rely on usage plan quotas or throttling to control costs
or block access to an API" [4]. It is the clearest statement of the gap this thesis addresses. Kong makes the
trade-off explicit in three counter policies [20]: counters in each node's memory are fast but diverge as nodes
are added, counters in its datastore are accurate but have the largest cost, and counters in Redis are
accurate only when synchronised on every request. Kong chooses one policy per plugin, while this thesis
uses the exact path and the fast path for different limits of the same call.

**Envoy's ratelimit** is the closest in form: a separate gRPC service that keeps its counters in Redis [8]. Two
of its features have counterparts here, a local cache of keys already over their limit and a statistic for
clients near it. Every admitted request costs a Redis update. On the same laptop with the same load
generator it answered 38,167 checks a second, against 75,652 for this thesis's leased path
(`ceiling_and_envoy_2026-10-19.md`).

**Unkey and Upstash** are aimed at API businesses, as this thesis is. Unkey decides in the region nearest
to the caller and converges globally within seconds [28], so a small overshoot across regions is possible. Upstash
offers the three algorithms of 2.1 as a library over its Redis service [29]. Neither separates an exact quota from
an approximate burst limit.

**Gubernator and Bucket4j** serve checks locally and synchronise later. Gubernator's `GLOBAL` mode "allows
for greater scale but at the cost of consistency" [17]. Bucket4j can serve requests locally until a number of
unsynchronised tokens is reached [5]. That threshold has the same form as the bound N × C of Chapter 3, but the
documentation does not state what it means for the total across nodes.

## 2.5 What remains open

These systems and papers each sit at one point between exactness and cost. Managed gateways and services
over several regions accept approximate quotas. The exact ones pay a round trip to a store on every
request. Those that decide locally do not say how far off they can be. Four questions remain for a service
that sells quotas:

1. Can one check combine an exact, billed quota with a rate limit that is mostly decided locally?
2. How large is the error of the local decisions, as a proven bound and as measured?
3. What does the limiter answer, plan by plan, while the shared store is slow or down?
4. Can many API owners share such a limiter, with the metering for their invoices inside the decision?

The following chapters answer them with a design, an implementation and an evaluation.
