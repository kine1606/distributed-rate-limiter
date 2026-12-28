# Control plane: management API and alert notifier

> Phase 2, P2 and P3 (docs/PRODUCT_PLAN.md) · Status: P2 done: `rlcontrol/api.py` (FastAPI),
> `rlcontrol/notifier.py`, the P2 gate end to end in `tests/test_e2e.py`. P3: billing (`rlcontrol/billing.py`)
> and the payment sandbox (`rlcontrol/payments.py`), and the capacity and check-rate settings, done;
> 28 tests (`run_tests.sh`)

The C++ limiter is the data plane: it answers checks. This folder is the control plane, which changes
what the limiter answers. The two meet only in Redis: the API writes plan hashes and announces each
change on `plan-changes`, exactly as `tools/rlctl` does, and every limiter applies it on the next call.

## Running it

```bash
control/setup.sh                      # control/.venv with the pinned packages (requirements.txt)
RL_ADMIN_TOKEN=<at least 16 chars> RL_REDIS=127.0.0.1:7001 \
  control/.venv/bin/uvicorn rlcontrol.api:app --app-dir control --port 8080     # OpenAPI page: /docs
RL_REDIS=127.0.0.1:7001 control/.venv/bin/python -m rlcontrol.notifier          # from control/
RL_TENANCY=merchants build/release/rate_limiter_server 0.0.0.0:50051 config/rules.yaml 127.0.0.1:7001
```

A Redis that requires a password or an ACL user (it should, outside a private network): set
`RL_REDIS_PASSWORD` (and `RL_REDIS_USER`) for the API, the notifier, the billing job and the limiter alike;
`redis-cli` and `tools/rlctl` read `REDISCLI_AUTH`.

## Prepaid text API sandbox

The text gateway connects authenticated JSON requests to the existing C++ limiter and a local fake model.
Run the sandbox on loopback from the repository root after `control/setup.sh`. It uses the system
`grpcio` and `grpcio-tools` packages installed by `scripts/setup.sh`.

For the Sprint 4 deployment, operator controls and restore drill, see the [pilot runbook](../docs/TOKEN_API_PILOT_RUNBOOK.md).

### Try the gateway

Start the development Redis Cluster and build the limiter if needed. Run the limiter in one terminal.

```bash
docker compose -p ratelimiter-dev -f docker/docker-compose.dev.yml up -d
scripts/build.sh release
RL_METRICS_ADDR=off build/release/rate_limiter_server \
  127.0.0.1:50051 config/rules.yaml 127.0.0.1:7001 lua strict
```

In another terminal, issue a key with the local operator command and serve the gateway. Use a single
worker for this demo so all requests share its receipt state. The key store retains only digests.

```bash
export TOKEN_API_KEYS_DB="$(mktemp -d)/keys.db"
export TOKEN_API_LIMITER=127.0.0.1:50051
export TOKEN_API_TRAFFIC_RULE=demo
read -r GATEWAY_KEY_ID GATEWAY_API_KEY < <(
  PYTHONPATH=control control/.venv/bin/python -m rltoken.keys --db "$TOKEN_API_KEYS_DB" issue alice |
    control/.venv/bin/python -c 'import json, sys; key=json.load(sys.stdin); print(key["key_id"], key["api_key"])'
)
control/.venv/bin/uvicorn --app-dir control rltoken.api:create_app \
  --factory --host 127.0.0.1 --port 8091 &
TOKEN_API_GATEWAY_PID=$!
```

Open `http://127.0.0.1:8091/docs` and use **Authorize** with the key, or run the commands below.

```bash
TOKEN_RECEIPT=$(curl -fsS http://127.0.0.1:8091/v1/text \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H 'Idempotency-Key: first-text-demo' \
  -H 'Content-Type: application/json' \
  -d '{"input":"Summarize this product description.","max_output_tokens":32}')
printf '%s\n' "$TOKEN_RECEIPT"

TOKEN_STATUS_URL=$(printf '%s' "$TOKEN_RECEIPT" |
  control/.venv/bin/python -c 'import json, sys; print(json.load(sys.stdin)["status_url"])')
curl -fsS "http://127.0.0.1:8091$TOKEN_STATUS_URL" \
  -H "Authorization: Bearer $GATEWAY_API_KEY"
```

The first response contains synthetic text, mock usage and estimated held and charged credits.
Repeating the same idempotency key and body returns the existing receipt without the text. A
different body under that key returns `409`. The `demo` rule allows five requests in a burst and
refills one per second. Use fresh idempotency keys to exercise the burst. A second key for the same
workspace shares its bucket. A key issued for a different workspace has a separate bucket and
cannot read the first workspace’s receipts.

Revoke an issued key with the command below. Revocation is visible on the next authentication, and
a newly issued key for the same workspace can read its prior receipts and use the same limit.

```bash
PYTHONPATH=control control/.venv/bin/python -m rltoken.keys \
  --db "$TOKEN_API_KEYS_DB" revoke "$GATEWAY_KEY_ID"
kill "$TOKEN_API_GATEWAY_PID"
```

| Setting | Default and behavior |
| --- | --- |
| `TOKEN_API_KEYS_DB` | Path to the local workspace key database. Set it to enable the text route. |
| `TOKEN_API_LIMITER` | `127.0.0.1:50051`, the loopback gRPC address |
| `TOKEN_API_TRAFFIC_RULE` | `demo`, selected by the server |
| `TOKEN_API_LIMITER_KEY` | Optional internal check key for a limiter using merchant tenancy |
| `TOKEN_API_LIMITER_TIMEOUT` | `0.2` seconds per `Check` |
| `TOKEN_API_MAX_IN_FLIGHT` | `4` concurrent request pipelines per process |
| `TOKEN_API_PROVIDER_TIMEOUT` | `2` seconds each for mock count and generation |
| `TOKEN_API_SUPPORT_CONTACT` | None. When set, the storefront shows it for help, refunds and abuse reports. |
| `TOKEN_API_PROVIDER` | `fake`. `openai` sends real requests, see [Check the real model](#check-the-real-model). |
| `TOKEN_API_FAKE_OUTCOME` | `ok`, `count_error`, `failed`, or `uncertain` |
| `TOKEN_API_FAKE_DELAY` | `0` seconds of generation delay. A delay beyond the provider deadline yields an uncertain receipt. |

Without a ledger DSN, this demo returns estimates and keeps up to 4,096 receipts in memory. That
state resets on restart. Pending and uncertain replies use `202` and a status URL. The fake model
counts whitespace-delimited words.

Run `control/run_tests.sh tests.test_token_gateway tests.test_token_api tests.test_gateway` for the
gateway, pricing and earlier example tests.

### Run the prepaid ledger

Create an empty local PostgreSQL database. After provisioning a workspace key and starting the
limiter as above, start a new gateway process with the DSN and a 32-byte fingerprint secret.
Reuse the same secret and key database on restart and across workers for the same ledger. The
ledger binds the secret at startup so a changed secret cannot silently invalidate old retries.

```bash
export TOKEN_API_LEDGER_DSN='postgresql://localhost/token_api_dev'
export TOKEN_API_FINGERPRINT_KEY="$(control/.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
export PYTHONPATH=control
control/.venv/bin/python -m rltoken.ledger_cli init
control/.venv/bin/python -m rltoken.ledger_cli grant alice initial-test-pack 10000000
control/.venv/bin/uvicorn --app-dir control rltoken.api:create_app \
  --factory --host 127.0.0.1 --port 8091
```

Use the key and JSON example above. This mode debits **test credits** using fake-provider usage.
Requests reserve the wallet, UTC day and supplier budget together before dispatch. The receipt
records the charge and releases unused credits. An empty wallet returns `402`. Inadequate daily
headroom returns `429` and can suggest a smaller output cap. PostgreSQL or limiter failures before
dispatch stop generation. A same-key retry can retrieve its receipt after a gateway restart.

| Operation | Command or endpoint |
| --- | --- |
| Read balances and charges | Authenticated `GET /v1/balance`, `GET /v1/usage?limit=50` and `GET /v1/requests/{id}`. Use `next_before` as `before` to page usage backwards. |
| Give test credits | `python -m rltoken.ledger_cli grant <workspace> <unique-reference> <credits>`. Repeating the same grant is idempotent. |
| Change a daily limit | `python -m rltoken.ledger_cli set-daily-limit <workspace> <credits>`. A reduction below committed use takes effect on the next UTC day. The buyer can also change it in the storefront, up to 10M credits, so it does not restrict a workspace against its will. |
| Export a month of billing records | `python -m rltoken.ledger_cli export usage 2026-12` or `export orders 2026-12` prints CSV. Months are in UTC. Usage is listed by billing day and includes the supplier cost. |
| See what needs attention | `python -m rltoken.ledger_cli alerts` lists the open alerts and exits with status 1 when there is one. The [runbook](../docs/TOKEN_API_PILOT_RUNBOOK.md#alerts) explains each. |
| Reconcile projections | `python -m rltoken.ledger_cli audit`. Compares grants, UTC days and supplier exposure with the journal and lists outstanding supplier holds. |
| Recover expired work | The gateway checks automatically. `python -m rltoken.ledger_cli recover` processes an additional batch. |
| Control generation and budget | `pause`, `resume`, and `set-budget <usd-nanos>` via `rltoken.ledger_cli`. The initial test ceiling is 20,000,000,000 USD nanodollars ($20). |
| Resolve supplier-only exposure | `python -m rltoken.ledger_cli reconcile-supplier <workspace> <request-id> <usd-nanos>` after confirming the cost of a released request. This changes supplier totals only. |

An abandoned pre-dispatch hold can expire safely. If generation may have started, the receipt
becomes uncertain and the request is never resubmitted under the same key. After the 24-hour
reconciliation window, the customer receives a no-charge release if usage is unconfirmed. The
supplier hold remains until reconciled. The journal and receipts omit input and generated text.
Requests that were refused before any credits were held are deleted after one day. A later retry with
the same key starts a new request.

`GET /v1/balance` sets `low_balance` when 20% or less of the largest active credit grant is left.

#### Check the real model

The [Responses adapter](rltoken/responses_provider.py) has offline contract tests for matching input,
the output cap, and Standard generation without cache writes or reasoning. No real request has been sent
yet. With the key of an OpenAI test project that has a hard spend limit, run:

```bash
read -rs TOKEN_API_PROVIDER_KEY && export TOKEN_API_PROVIDER_KEY
PYTHONPATH=control control/.venv/bin/python -m rltoken.provider_check --spend
```

It sends three small text requests, which cost less than $0.001 in total at the published rates. It
compares the counted input with the billed input, and checks the tier, cache writes and that each answer
has text. It stops at the first refused or unclear request and exits with status 1 when a check fails.
Compare the reported cost with the project's usage page, and look there for any charge for token counting.

After that, a gateway with a ledger can use the real model with `TOKEN_API_PROVIDER=openai` and
`TOKEN_API_PROVIDER_TIMEOUT=30`. Give a test workspace credits with `grant`. The gateway does not start
with the real model while `TOKEN_API_CHECKOUT_SECRET` is set, because the sandbox checkout gives credits
for simulated payments. [OpenAI token count](https://developers.openai.com/api/docs/guides/token-counting) · [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)

```bash
TOKEN_API_TEST_LEDGER_DSN="$TOKEN_API_LEDGER_DSN" control/run_tests.sh \
  tests.test_token_prepaid tests.test_token_responses tests.test_token_gateway tests.test_token_api
```

Use a disposable test database. The PostgreSQL integration cases create and remove their own schemas.

### Run the sandbox storefront

Use the same PostgreSQL DSN, fingerprint key and workspace key database as the prepaid gateway.
Update the schema before enabling checkout. Set a separate sandbox notice secret, publish the
catalog and issue a workspace sign-in key.

```bash
export TOKEN_API_CHECKOUT_SECRET="$(control/.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
export PYTHONPATH=control
control/.venv/bin/python -m rltoken.ledger_cli init
control/.venv/bin/python -m rltoken.ledger_cli publish-catalog
control/.venv/bin/python -m rltoken.keys --db "$TOKEN_API_KEYS_DB" issue-signin alice
```

Restart the local gateway with those variables and open `http://127.0.0.1:8091/shop`. Sign in with
the workspace sign-in key, open a pack and select **Simulate payment**. The hosted simulator uses no
card details. Follow the link back to the workspace. The order and balance appear together after
fulfillment. Create an API key, copy the JSON request and see the charge in recent usage. An API
key is scoped to inference and reads. The separate sign-in key opens a time-limited workspace
session for checkout and key management.

The page also has a calculator for the cost of a request, the first steps until the first successful
request, a notice with a top-up link when 20% or less of the pack is left, a daily limit that the buyer
can set, and a CSV download of a month's usage.

To change an offer, copy `rltoken/packs.json`, keep the old version unpublished and publish a
new version with the new terms. Run `rltoken.ledger_cli publish-catalog <path>`. The storefront
and pricing API read the same published rows. An open checkout retains its original amount,
currency, credits and tariff. Slots are limited to five for the pilot, with one self-use pack and
one gift per workspace, until the operator changes them with `set-sales-limits`.
An expired unpaid session frees its slot. A delayed payment holds its slot until resolved.

| Scenario | Sandbox operator command |
| --- | --- |
| Resolve a delayed payment | `python -m rltoken.ledger_cli simulate-payment <order-id> paid` or `failed` |
| Freeze a disputed grant, refund it, or restore access after dispute resolution | Run `simulate-payment <order-id>` with `disputed`, `refunded`, or `paid` |
| Replay undelivered notices | `python -m rltoken.ledger_cli replay-checkouts` |
| Review orders and processor state | `python -m rltoken.ledger_cli audit-checkouts` |

Fulfillment verifies signed notices, loads the simulator’s stored payment state, validates the saved
terms, and creates the grant and paid order in one transaction. Refunds reverse unused credits.
Disputes freeze new use of the affected grant. Credits already reserved can settle, and the
unused portion of a refunded hold is reversed when the hold closes.

#### Sell and claim a gift

Gift checkout is off until the operator runs `python -m rltoken.ledger_cli enable-gifts`. The pack then
shows **Buy as a gift**. After payment the buyer opens the order and selects **Create claim link**. The
link is shown once and the ledger stores only its digest. The recipient opens it, signs in to their own
workspace and claims the credits. Opening the link never claims the gift. The code sits after the `#` in
the link, so the browser does not send it to the server and it stays out of access logs.

| Situation | What happens |
| --- | --- |
| Buyer loses the link or sent it to the wrong person | **Replace claim link** on the order issues a new code and the old one stops working |
| Support has to stop an unclaimed link | `python -m rltoken.ledger_cli revoke-gift-code <order-id>`. The buyer can then create a new one. |
| Refund or dispute before the claim | The gift can no longer be claimed. Winning the dispute makes the same link work again. |
| Refund or dispute after the claim | The recipient's unspent credits are reversed or frozen. Credits already used stay charged. |
| `disable-gifts` | Stops new gift checkout. Paid gifts can still be claimed. |

The buyer sees `ready`, `claimed`, `disputed` or `refunded` and never the recipient's workspace or usage.
Unclaimed gifts use a pilot slot and count against the supplier funding until they are claimed or
refunded. `token_order_events` records each payment change, code issue, revocation and claim, and
`pilot-report` counts gifts sold, ready, claimed, used and refunded. Claim attempts are rate limited
per workspace with the server's traffic rule.

#### Offer a bonus on the next purchase

The offer is off until the operator starts a campaign. By default it adds 500,000 bonus credits to the
next `standard` pack a workspace buys for itself. A workspace qualifies when it has at least one
successful request and at most 2,000,000 credits left. Credits on hold or frozen by a dispute count as
left. The storefront shows the offer to workspaces that qualify, and the checkout decides again and saves
the bonus on the order.

| Operator action | Command |
| --- | --- |
| Make room for second purchases | `python -m rltoken.ledger_cli set-sales-limits <slots> <per-workspace>`, and publish a pack version whose `max_purchases_per_workspace` allows them |
| Start the offer | `python -m rltoken.ledger_cli start-bonus <campaign>`, with `--package`, `--credits` and `--max-remaining` for other terms. The terms of a campaign cannot change later. |
| Stop the offer | `python -m rltoken.ledger_cli stop-bonus`. Checkouts that already carry the bonus keep it until they expire. |
| See who qualifies and what it cost | `python -m rltoken.ledger_cli bonus-report <campaign>` |

| Situation | What happens |
| --- | --- |
| Two checkouts at the same time | Only the first carries the bonus. The other buys the pack at its normal terms. |
| The checkout expires or the payment fails | The workspace can get the offer again |
| Refund or dispute | The unused bonus is reversed or frozen with its order. Bonus credits already used stay charged. |
| Purchase after a refund | No second bonus: a workspace gets one per campaign |

Requests use the paid credits before the bonus. The bonus counts against the supplier funding from the
moment of checkout. `bonus-report` lists each workspace with the rule applied to it, the bonus credits
granted, used, reversed and unused, and the revenue and inference cost of paid orders with the bonus,
first orders and other repeat orders. Amounts ending in `_tenths` are tenths of a credit.

This is the local payment emulator. A selected processor’s hosted test checkout and webhook
credentials are needed for the external sandbox verification.

```bash
TOKEN_API_TEST_LEDGER_DSN="$TOKEN_API_LEDGER_DSN" control/run_tests.sh tests.test_token_checkout
```

### Try the pricing and credit previews

The Sprint 0 calculator takes fixture token counts and balances. Use port 8091 if you already started
the gateway above, or start the API by itself as below to run the previews on port 8090 without
Redis or a limiter.

```bash
control/.venv/bin/uvicorn --app-dir control rltoken.api:create_app --factory --host 127.0.0.1 --port 8090
```

```bash
curl -sS http://127.0.0.1:8090/v1/pricing

# 9.99M credits used out of 10M today leaves 100,000 tenths (10,000 credits).
curl -sS -i http://127.0.0.1:8090/sandbox/v1/admission \
  -H 'Content-Type: application/json' \
  -d '{"input_tokens":6000,"max_output_tokens":1024,"wallet_available_tenths":2000000,"daily_available_tenths":100000}'

curl -sS http://127.0.0.1:8090/sandbox/v1/settlement \
  -H 'Content-Type: application/json' \
  -d '{"input_tokens":1000,"max_output_tokens":500,"usage":{"input_tokens":1000,"cached_input_tokens":200,"output_tokens":250}}'
```

The admission preview returns HTTP 429, a required hold of 11,120 credits and a suggested
800-output-token cap. The settlement preview holds 3,500 credits, charges 2,070 and releases 1,430.

For a catalog experiment, copy [packs.json](rltoken/packs.json), set `TOKEN_API_CATALOG` to the copy
and restart. An entry specifies the stable package ID, version, whole credit quantity, price in
currency minor units and whether it is published. Publish the trial or small pack by setting
`published` to `true`. To replace the standard offer, turn off its old version and add a new version
with the new terms. The pricing response lists published versions. Purchase limits and prices become
enforceable when the order, checkout and wallet are implemented.

See the [sprint plan](../docs/TOKEN_API_SPRINTS.md) for durable accounting, checkout, and pilot delivery.

## The API

There are two callers, each with its own bearer credential.

**The operator** (`RL_ADMIN_TOKEN`):

| Method and path | What it does |
| --- | --- |
| `POST /v1/merchants` | creates a merchant; returns its check key (for its gateway, sent to the limiter as `x-api-key`) and its management key, each once |
| `POST`, `DELETE /v1/merchants/{id}/check-keys` | rotates or revokes the merchant's check keys; every limiter drops them at once |
| `PUT`, `GET`, `DELETE /v1/merchants/{id}/check-rate` | how many checks a second the platform takes from the merchant; beyond it every limiter answers `RATE_LIMITED` at once |
| `POST /v1/customers/reindex` | rebuilds every merchant's customer list from the plan hashes (customers made before the list, by `tools/rlctl` before it kept one, or across a crash) |
| `POST /v1/billing/close?month=YYYY-MM` | invoices an ended month and charges the customers with a card (below); `charge=false` only invoices; `merchant=` limits it |

**A merchant** (its management key):

| Method and path | What it does |
| --- | --- |
| `PUT`, `GET`, `DELETE /v1/plans/{name}` | its plan catalogue |
| `POST /v1/customers`, `GET /v1/customers/{id}` | a customer on a plan; its terms, boost, top-up and usage this period, alerts included |
| `GET /v1/customers?after=&limit=` | its customers in id order, a page at a time (up to 200), each as above |
| `GET /v1/usage` | this month's calls admitted and billed overage over all its customers, with Redis's clock: polled twice, the calls a second (refused calls are not counted) |
| `PUT /v1/customers/{id}/plan` | moves the customer to another plan (custom limits and boosts end; a paid top-up stays) |
| `PATCH /v1/customers/{id}/limits` | custom limits for one customer: quota, burst, period, policy, allowance, prices |
| `POST`, `DELETE /v1/customers/{id}/boost` | extra units for some minutes |
| `POST /v1/customers/{id}/topups` | prepaid units for the current period; an `Idempotency-Key` makes a retry buy nothing more |
| `POST /v1/customers/{id}/suspend`, `resume` | suspend without losing the numbers |
| `PUT`, `GET`, `DELETE /v1/capacity` | its backend's capacity in calls a second, from all its customers together, and the percentage `reserve` kept for plans with a fee |
| `PUT`, `GET`, `DELETE /v1/customers/{id}/payment-method` | the card its invoices are charged to, as the payment provider's token |
| `GET /v1/customers/{id}/invoice-preview` | this month's invoice so far |
| `GET /v1/invoices?month=YYYY-MM`, `/v1/invoices.csv?month=YYYY-MM` | its invoices of a month, as JSON or CSV |
| `PUT`, `GET`, `DELETE /v1/webhook` | where alerts go, and the secret they are signed with |

**The three answers at the quota.** A plan's `overage` decides:
- `hard`: blocks at the quota;
- `grace`: admits `allowance` more, free;
- `postpaid`: admits up to `allowance` more as billed overage. That allowance is the spending cap per
  quota period: a monthly plan's bill can never hold more overage than it, and a daily plan's no more
  than it times the days of the month.

Any customer can have its own policy and allowance (`PATCH .../limits`), a boost, or a top-up.

**Prices** are terms of a plan, like its quota, so a customer can have its own (all in cents):
`fee` a month, `overage_price` per 1,000 billed overage calls, `topup_price` per 1,000 top-up calls.

## The merchant portal

`/portal` (open it on the API's address) is a page for one merchant, signed in with its management key:
- **This month:** calls a second now, calls admitted, billed overage, customers (every 5 s).
- **Customers:** a page at a time, with each one's usage bar, billed overage and alerts; adding one.
- **One customer:** its terms, the invoice so far this month, and the actions: move to a plan, custom
  limits, a boost, a top-up (with a fresh idempotency key), suspend (after a confirmation) and resume.
- **Plans** (define, change, delete), **the capacity** and its reserve, **invoices** of a month with a
  CSV download, and **the webhook**.

It reads the API above and nothing else, so it can do exactly what the API allows. The page loads
nothing from other origins, under a strict Content-Security-Policy, and writes every value as text,
never as HTML. The key stays in the browser tab (`sessionStorage`) and is sent only to this server.
Refusals are not shown: the counters hold admitted calls (alerts report a customer's first refusal at
its quota).

`tests/eval/portal_ui.mjs` drives every action in headless Chrome (Node 22, Chrome on Windows by
default, `CHROME=<path>` otherwise) against a running API and a merchant seeded by
`tests/eval/portal_seed.py`; one line per check, exit 1 on a failure.

## Protecting the merchant's backend (P3)

`PUT /v1/capacity {"rate": 1000, "reserve": 20}` (an optional `burst`, default one second's worth):
- **The limit:** the limiter refuses a call beyond it with `RATE_LIMITED` and a retry time. It is taken
  after the customer's own burst and before its quota, so a refused call is never counted or billed.
  While Redis says the capacity is out, calls are refused from the lease before the burst check, so a
  flood over it costs Redis nothing.
- **The reserve:** 20% of it is only for plans with a fee, so a flood of Free calls cannot take it. A
  burst too small to leave a whole call outside the reserve is refused (422), with the least that works.
- **Where it is decided:** leased token buckets keyed by the merchant (`src/core/composite_core.cc`), so
  N limiters admit at most the capacity plus N x one lease chunk.

The operator's check rate (`/v1/merchants/{id}/check-rate`) works the same way but counts every check
of the merchant, before anything else, so that merchant's flood costs the others nothing. Both
settings reach every limiter at once (`!merchants` on `plan-changes`).

## Keys, failed sign-ins and the audit log (P5)

- **Rotating keys.**
  - *A merchant's management key:* `POST /v1/management-key` with the current key returns a new one,
    shown once; the old one stops working at once.
  - *Check keys:* each has an id (the start of its hash, returned when it is made). The operator rotates
    one by adding a key (`POST /v1/merchants/{id}/check-keys`), moving the gateway to it, then revoking
    the old one (`DELETE /v1/merchants/{id}/check-keys/{key id}`). `GET` on the same path lists the ids.
- **Failed authentication is limited:** after 20 failures in a minute from one client address, the API
  answers `429` with `Retry-After`, even for a right key, until the minute is over. Behind a reverse
  proxy, run uvicorn with `--proxy-headers`, or every client shares the proxy's address.
- **The audit log:** every change that succeeds goes to the merchant's stream `{rl:m:<id>}:audit`, about
  the last 10,000 kept.
  - *What is recorded:* who made the change (the merchant, the operator, or `tools/rlctl`), the method
    and path, and the request body, with fields named like a secret, token, key or card masked.
  - *Reading it:* `GET /v1/audit?after=<id>&limit=` gives the merchant its own log, oldest first.
  - *The gap:* an entry is written just after the change, so a crash between them loses the entry,
    not the change.

## Billing and payments (P3)

`rlcontrol/billing.py` writes one invoice per customer and calendar month:
- **What it bills:** the plan's fee, the month's billed overage at the plan's price, and each top-up
  bought that month at the price it was bought at. Each line is rounded half up to the cent, once.
- **Where the numbers come from:** the quota counter, never the usage events. `lua/quota.lua` keeps the
  month's totals in it atomically with every decision, and files a finished month that had billed
  overage until it is invoiced (kept 35 days past it).
- **Once:** an invoice's id names the customer and month, so closing a month again writes nothing
  twice; a customer with nothing to bill gets no invoice.
- **When:** after the month ends by Redis's clock, from cron or the operator's endpoint:
  `python -m rlcontrol.billing close [--month YYYY-MM]` (from `control/`; `export` and `reconcile` too).
  Run it daily: a customer billed from its subscription date is closed once its own month has ended.
- **From the subscription date (P5):** `PUT /v1/billing {"periods": "subscription"}` makes the months of
  customers created from then on start on the day each was created (the 29th to 31st on the 28th): its
  monthly quota, its billing month and its invoice. The default, `calendar`, is the calendar month. A
  plan change keeps the customer's day (`billing_day` in `GET /v1/customers/{id}`).
- **Proration (P5):** a change of a customer's fee during the month (a plan change, or `PATCH .../limits`
  with a fee; by the API or `tools/rlctl`) is recorded with its time, and the invoice's fee line charges
  each fee for the part of the month it was in force. Billed overage is priced by the plan in force at
  close. A customer created mid-month pays the whole first fee.

**Payments.** The platform never holds a card number; one sent to the API is refused. The card goes
into the payment provider's form, which returns a token; the platform keeps only the provider's
customer id, and at close charges each open invoice, with the invoice as the idempotency key:
- **Paid:** the invoice is marked paid.
- **Declined (P5: retries):** the invoice is marked `retrying` and charged again after 1, 3 and 7 days
  (`python -m rlcontrol.billing retry`, daily), each attempt with its own idempotency key. When the last
  one fails it is marked `payment_failed` and the customer suspended.
- **Settled later (P5: payment webhooks):** a charge the provider cannot decide at once (a bank transfer,
  a card asking for 3-D Secure) leaves the invoice `pending`. The provider then calls
  `POST /v1/payments/webhook` with `charge.succeeded` or `charge.failed`, signed with the secret it shares
  with the platform (`RL_PAYMENT_WEBHOOK_SECRET`; header `X-Payment-Signature: t=<seconds>,v1=<HMAC-SHA256
  of "<t>.<body>">`). An unsigned call, or one signed more than 5 minutes ago, is refused; an event already
  handled is acknowledged and not acted on twice. A failed settlement is retried as a decline is.
- **No card:** the invoice stays open, for the merchant to collect.

`rlcontrol/payments.py` has the provider: `SandboxProvider` stands in for a test mode (Stripe test
mode or a VNPay sandbox are still to settle) and takes Stripe's test tokens, `tok_visa` and
`tok_mastercard` paying, `tok_chargeDeclined` declined, plus its own `tok_pending`, which settles later
by webhook (`SandboxProvider.settle` builds the provider's signed call).

**Reconciliation.** `python -m rlcontrol.billing reconcile --month YYYY-MM <usage files>` compares each
customer's usage events (`RL_USAGE_FILE` of every limiter) with its counter and reports every
difference; it corrects none.

## Alerts

`lua/quota.lua` publishes one JSON message on `rl-alerts` the first time in a period that a customer:
- reaches 80% of its limit in force;
- reaches the limit;
- goes into billed overage;
- is denied.

The notifier posts it to the merchant's webhook with these headers:
- `X-RL-Event`;
- `X-RL-Delivery`, a stable id for dropping duplicates;
- `X-RL-Signature: t=<seconds>,v1=<HMAC-SHA256 of "<t>.<body>">` (check it with `webhooks.verify`).

Delivery is retried with backoff on errors, but not on a refusal (4xx). It is at most once while the
notifier is down, because Redis Pub/Sub keeps no messages. The same state is always readable from
`GET /v1/customers/{id}` (`usage.alerts`).

## Security

- **Keys:** only their SHA-256 hashes are stored (`{rl:merchants}:keys`, `{rl:merchants}:admin`).
- **Isolation:** the merchant comes from the credential, never from the URL, so no request can reach
  another merchant's customers.
- **Webhooks:** URLs that resolve to private, loopback, link-local or reserved addresses are refused,
  when registered and again before every delivery, and redirects are not followed. A delivery
  connects to the address it checked, never to a second lookup of the name, so DNS rebinding cannot
  turn it inward. This keeps a merchant from pointing the platform at its own internal network. `RL_ALLOW_PRIVATE_WEBHOOKS=1` lifts
  it for a demo on one machine.
- **Webhook secrets:** stored in Redis, since the notifier needs them to sign.

## Tests

`control/run_tests.sh`; each test skips when what it needs is not running.

| File | What it checks | Needs |
| --- | --- | --- |
| `test_periods.py` | period names and resets against `quota.lua` | the test Redis, 6380 |
| `test_api.py` | credentials, isolation, validation, plans, customers, custom limits, boosts, idempotent top-ups, suspension, webhook addresses, usage against the script, capacity and check rate | the dev cluster |
| `test_notifier.py` | delivery, signature, retries, refusals, private addresses | the dev cluster |
| `test_billing.py` | invoices from the counters, once; charges once, a decline retried then suspending; a pending charge settled by the signed webhook; no card numbers; this month's preview with the real script; months from the subscription date; proration; CSV; reconciliation | the dev cluster |
| `test_e2e.py` | the P2 gate end to end (below); P3's capacity and reserve, and the check rate, through the real limiter | the dev cluster and `build/release/rate_limiter_server` |

The P2 gate (`test_e2e.py`), with the real limiter:
1. The three answers through gRPC.
2. Each changed live per customer, past the limiter's local denial.
3. The 11 alerts that follows, delivered and signed.
4. Another merchant's customer of the same id untouched.
5. A revoked key locked out.
