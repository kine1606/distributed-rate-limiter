# Connect your API

You have an API with users. This service counts each user's calls and tells your API when to refuse one: a daily or
monthly quota, a burst limit, and a cap for your whole backend. Connecting takes about 30 lines of code.

You receive three things from us:

| What | Looks like | Where it goes |
| --- | --- | --- |
| Address | `limits.example.com` | your API and your browser |
| Check key | `rl_...` | your API's server only |
| Management key | `rlm_...` | you, for the portal and for creating users |

Keep both keys secret. We store only their hashes, so we cannot show them again. You can replace the management key
yourself (`POST /v1/management-key`). Ask us for a new check key.

## 1. Define a plan

Open `https://<address>/portal`, sign in with the management key and add a plan. Two examples:

| Plan | Quota | Burst | At the quota |
| --- | --- | --- | --- |
| Free | 100 a day | 10 at once, then 5 a second | `hard`: refused until 00:00 UTC |
| Pro | 10,000 a month | 50 at once, then 20 a second | `postpaid`: up to `allowance` more calls, billed |

`grace` is the third choice: some extra calls, free.

## 2. Create a customer for each user

Do this when a user signs up, with your own id for them. Do not use an email address as the id.

```bash
curl -X POST https://<address>/v1/customers -H "Authorization: Bearer rlm_..." \
  -H "Content-Type: application/json" -d '{"id": "user-1", "plan": "free"}'
```

## 3. Ask before each call

[`examples/quickstart/quickstart.py`](../examples/quickstart/quickstart.py) is a complete, tested example. Try it with your keys:

```bash
git clone https://github.com/kine1606/distributed-rate-limiter && cd distributed-rate-limiter
pip install grpcio grpcio-tools httpx
RL_HOST=<address> RL_CHECK_KEY=rl_... RL_MANAGEMENT_KEY=rlm_... python examples/quickstart/quickstart.py
```

It makes a plan of 3 calls a day and asks 5 times. The first run of a day prints `answers: 200 200 200 429 429`.
For another language, generate a gRPC client from [`rate_limiter.proto`](../proto/rate_limiter.proto).

| Answer | Send your user |
| --- | --- |
| `allowed` | the result |
| `RATE_LIMITED`, `QUOTA_EXHAUSTED` | `429`, with `Retry-After` from `retry_after_ms` |
| `SUSPENDED` | `403` |
| `UNAVAILABLE` | `503`: our storage is down, and the plan says to refuse then |

If your API retries a call, send the same `request_id` with it, and the quota counts it once (for 5 minutes).

## 4. Decide what happens without us

- **Set a deadline** on every check. The example uses 0.5 seconds.
- **If we cannot be reached,** the example lets the call through, uncounted, so your API stays up. Refuse instead if
  one call costs you real money.
- **If only our storage is down,** the plan's `failure` decides: `open` lets calls through, `closed` refuses them.

## 5. Watch and bill

- **Portal:** calls this month, each user's usage, plans, invoices and a CSV download.
- **Alerts:** register a webhook, and we call it when a user reaches 80% or 100% of a quota.
- **Invoices:** at the end of a month we write one per user, with the plan's fee and any extra calls. You collect the
  money. We do not take card payments.

## Good to know

- Every check is a trip to our server and back. It is fast when your server is in the same region as ours, and slow
  across the world.
- The counters show allowed calls. Refused calls are not shown yet.
- For daily plans of 100,000 calls or more, the usage shown can be slightly ahead of what was used.
