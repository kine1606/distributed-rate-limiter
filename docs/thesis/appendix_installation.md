# Appendix A. Installing and using the service

## A.1 Installation

A machine with Docker, curl and Python 3 is enough for a small installation. The example application of
5.14.2 starts all of it: one Redis node, one limiter, the management API with its portal, and the
application itself. The first start builds the images.

```bash
git clone https://github.com/kine1606/distributed-rate-limiter
cd distributed-rate-limiter
examples/slug-api/start.sh   # starts it all, creates a merchant and its plans
examples/slug-api/check.py   # uses it as its users and its owner do
```

The portal is then at `http://127.0.0.1:8096/portal`, and the script prints where the keys are kept. An
installation for real customers needs more: at least three Redis masters with one replica each, two or
more limiters behind a load balancer that reads their health service, TLS for the gateways, and a password
for Redis. For the first few merchants, `scripts/merchants.sh` runs the service on one rented server behind
one HTTPS address, with a daily billing job, backup and restore (`docs/SELLING.md`). One server has no
failover: while it is down, each merchant's gateway decides what to do.

To build from source on Ubuntu 24.04, `scripts/setup.sh` installs the libraries, `scripts/build.sh release`
builds the limiter, and `scripts/test.sh release` runs its tests.

## A.2 Settings of the limiter

The server takes its address, the rules file, a Redis node, the folder of the scripts and the engine as
arguments. Table A.1 lists the environment variables an operator is most likely to change.

*Table A.1: Settings of the limiter.*

| Variable | Default | Meaning |
| --- | --- | --- |
| `RL_TENANCY` | unset | `merchants`: every call must carry a merchant's check key |
| `RL_TLS_CERT`, `RL_TLS_KEY` | unset | certificate and key files: TLS for every call |
| `RL_REDIS_USER`, `RL_REDIS_PASSWORD` | unset | the account the limiter uses in Redis |
| `RL_REDIS_TIMEOUT_MS` | 50 | deadline of each Redis call |
| `RL_PLAN_TTL_MS` | 5,000 | how long a plan is cached |
| `RL_MAX_IN_FLIGHT` | 10,000 | checks that may wait at once |
| `RL_METRICS_ADDR` | 127.0.0.1:9100 | where Prometheus reads the metrics |
| `RL_USAGE_FILE` | unset | the file for usage events |

## A.3 Connecting a product

1. The operator creates the merchant, who receives two keys, shown once: a check key for its gateway and a
   management key for the API and the portal.
2. The merchant defines its plans, and creates a customer for each user that signs up.
3. Before each unit of work, the merchant's gateway asks for a decision, as in Listing A.1.

*Listing A.1: A check in Python, with the client generated from `proto/rate_limiter.proto`.*

```python
reconnect = ("grpc.max_reconnect_backoff_ms", 1000)
channel = grpc.insecure_channel("limiter:50051", options=[reconnect])
limiter = rpc.RateLimiterStub(channel)

def allow(customer):
    try:
        request = pb.CheckRequest(key=customer, rule="customer")
        answer = limiter.Check(request, metadata=[("x-api-key", CHECK_KEY)],
                               timeout=0.2)
    except grpc.RpcError as error:
        if error.code() in LIMITER_IS_AWAY:  # unavailable, deadline, overloaded
            return True                      # our choice: serve it uncounted
        raise                                # a wrong key, for example
    return answer.allowed
```

Three details matter, and all three were learned in 5.14.2. The timeout is what a frozen limiter costs
each call. The cap on the reconnect delay lets a client find a restarted limiter within about a second. And
the merchant must decide what happens while the limiter is away: this one serves the call, but never when
its own key is wrong.

## A.4 The management API

The API describes itself at `/docs`. A request carries the management key as a bearer token. The two
endpoints for the operator need the operator's token instead.
Table A.2 lists the main ones.

*Table A.2: Main endpoints of the management API.*

| Endpoint | Does |
| --- | --- |
| `POST /v1/merchants` | operator: creates a merchant and returns its two keys |
| `POST /v1/billing/close` | operator: closes a month into invoices and charges them |
| `PUT /v1/plans/{name}` | defines or changes a plan of the merchant |
| `POST /v1/customers`, `PUT /v1/customers/{id}/plan` | signs up a customer; moves it to another plan |
| `PATCH /v1/customers/{id}/limits` | gives one customer its own limits |
| `POST /v1/customers/{id}/boost`, `/topups` | more units until a given time; prepaid units for this period |
| `POST /v1/customers/{id}/suspend`, `/resume` | stops a customer; lets it call again |
| `GET /v1/customers/{id}`, `GET /v1/usage` | a customer's terms and usage; the merchant's month |
| `PUT /v1/capacity` | the capacity of the merchant's backend and its reserve |
| `PUT /v1/webhook` | where alerts are sent |
| `GET /v1/invoices` | the invoices of a month |
