# Slug API: our own first customer

A very small paid API that uses our rate limiter the way an outside company would. It turns text into the
part of a web address: `Xin chào Việt Nam` becomes `xin-chao-viet-nam`.

`app.py` may use only what any customer is given: the limiter's address and check key, the management API's
address and management key, and `proto/rate_limiter.proto`. It imports nothing else from this repository.

## Run it

Needs Docker, curl and Python 3. The first start builds the images.

```bash
examples/slug-api/start.sh                  # Redis, the limiter, the management API, the slug API
examples/slug-api/check.py                  # uses it as its users and its owner do, about a minute
examples/slug-api/check.py soak 60          # an hour of steady traffic, then compares the counts
docker compose -p slug-api stop             # start.sh starts it again with the same users
```

| Address | Who uses it |
| --- | --- |
| http://127.0.0.1:8095/docs | the slug API's users: sign up, get a slug, see their usage |
| http://127.0.0.1:8096/portal | the slug API's owner, in our product: users, plans, usage, invoices |

Sign in to the portal with `RL_MANAGEMENT_KEY` from `~/.local/state/slug-api.env`. Everything listens on this
machine only.

```bash
curl -X POST http://127.0.0.1:8095/signup
curl -G http://127.0.0.1:8095/v1/slug -H "X-Api-Key: <the key>" --data-urlencode "text=Xin chào Việt Nam"
```

| Plan | Calls | At once | At the limit |
| --- | --- | --- | --- |
| Free | 100 a day | 20, then 10 a second | refused until 00:00 UTC |
| Pro, $5 a month | 10,000 a month | 100, then 50 a second | 5,000 more at $0.50 per 1,000, then refused |

## How to connect a product to the limiter

1. The operator creates the merchant (`POST /v1/merchants`) and hands over two keys, shown once.
2. The merchant defines its plans, and creates a customer for each user that signs up (`start.sh`, `signup`).
3. Before each unit of work, ask: `Check(key=<user id>, rule="customer")` with the check key in `x-api-key`.
   Refused means `429` with `Retry-After`.
4. **Decide what happens without us.** `allow()` in `app.py` serves the call uncounted when the limiter cannot be
   reached, and only then: a wrong key is an error, never free calls.
5. **Set a deadline on every call** (200 ms here). It is what a frozen limiter costs each call.
6. **Cap gRPC's reconnect delay** (`grpc.max_reconnect_backoff_ms`), or a client can take minutes to notice that
   the limiter is back.

## What being our own customer showed

Measured on one laptop; the [record](../../docs/thesis/evidence/slug_api_2026-12-28.md) has the numbers.

**It works for a small product.** Eight racing clients of a user with 100 calls a day got exactly 100. Plan
changes worked on the next call, the invoice billed exactly the extra calls, and the slug API kept answering while
the limiter or Redis was down.

**It runs steadily.** In an hour at 20 calls a second the slug API served 36,300 calls and refused 35,700, without an
error. Our product had counted exactly the 36,300, and no part's memory kept growing.

**Fixed on the way:**
- No Docker file in the repository ran the limiter, the management API and Redis together. `docker-compose.yml`
  here does.
- After an outage of two minutes a client needed 38 more seconds to notice that the limiter was back. Now under a
  second (step 6 above).

**Still open, worst first:**
- *The owner cannot see refused calls,* nor how many were served uncounted while the limiter or Redis was down.
- *There is no ready client library.* `app.py` generates one from the proto, about ten lines.
- *The limiter needs Redis in cluster mode,* even for one node.
- *Usage of plans of 100,000 calls a day or more* also counts units that an instance has reserved but not used yet.
