# Prepaid AI token packs

The business buys inference from an upstream model provider and sells smaller, prepaid credit packs that customers can use through our own JSON API. The customer pays us, gets a balance on our service, and sends HTTPS requests with a gateway API key. We authenticate the request, use our existing rate limiter, reserve credits against both the pack and the daily limit, call OpenAI on our project, and charge credits for the confirmed input and output usage at the published rates.

**Recommendation.** Run an invite-only pilot with independent developers and small teams that already have a text integration. Offer one **10,000,000-credit pack for $4.99** on one supported, low-cost model, with a **Buy for myself** flow and a **Buy as a gift** option. Start with five paid packs total and one initial pack per workspace. Use a default **10M-credit daily ceiling**, with lower workspace caps available. The daily ceiling limits spending from a pack and the balance carries across days. Keep the paid pilot gated on the provider and payment checks below. The public rates and terms in this plan were checked on December 22, 2026.

Sell developers a prepaid AI budget they can activate quickly for one project. After checkout, let them run a working JSON request and see exactly what it cost. At day 30, review activation and remaining balance. Keep unused paid credits available during the pilot and test a small bonus on the next pack for customers who are close to running out. See [the sales and retention plan](#6-sales-and-retention).

## 1. What we buy and sell

| Party | Pays or receives | Controls |
| --- | --- | --- |
| OpenAI | Charges our API organization for actual inference usage | API project access, model prices, upstream spend and rate limits |
| Us | Fund the OpenAI project or pay its usage bill. Collect payment for our packs. | Gateway keys, checkout, gift redemption, customer balances, usage history and support |
| Customer | Pays once and receives 10,000,000 service credits | Their gateway key, workspace, pack balance, daily usage, receipts and request history |
| Gift recipient | Claims a purchased pack into their own workspace | Their own gateway key and the claimed balance |

Treat the proposed $20 upstream purchase as an **inference budget**. OpenAI charges by model and billable usage, so $20 buys different amounts of input and output. An OpenAI prepaid balance belongs to the API organization. ChatGPT subscription billing is separate. Ask about a volume arrangement only after usage warrants it, and price the pilot at published rates until an agreement gives us better ones. [OpenAI API pricing](https://developers.openai.com/api/docs/pricing) · [OpenAI prepaid API billing](https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing) · [ChatGPT and API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)

### Provider and payment approval

OpenAI’s Services Agreement §2.2 allows integrating the API in customer applications made available to end users. §§3.1 and 3.3 restrict resale or lease of account access and third-party transactions involving API keys. The separate Service Credit Terms prohibit selling or transferring OpenAI service credits. Our checkout issues an entitlement to **our gateway’s inference service**. The upstream account, key and credits stay with us. A commercial gateway that forwards general-purpose requests and charges by tokens is close enough to the line that the exact flow needs a written answer from OpenAI before paid launch. Describe the API, packs, gifting, end users, supported countries, usage controls and who owns each key. If the arrangement requires commercial authorization, obtain it or keep the hosted offer closed. [OpenAI Services Agreement](https://openai.com/policies/services-agreement/) · [Service Credit Terms](https://openai.com/policies/service-credit-terms/)

Choose the selling entity, launch country, settlement currency and eligible payment processor before taking payment. Show the model, how tokens count, output limit, total checkout price, refund terms, and gift rules before purchase. Confirm local tax, invoicing, consumer and voucher rules and processor acceptance of the product. The pilot proposal leaves purchased packs without a time expiry while the service operates, subject to the terms reviewed for launch. Use independent branding and allow users only where the provider supports them. [OpenAI supported countries](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories) · [OpenAI brand guidelines](https://openai.com/brand/)

If approval for the operator-funded gateway is unavailable, test selling spend controls and usage reporting as software. In that version the customer runs the inference connector in their own environment and pays the model provider directly. Their upstream credentials stay in their environment.

## 2. Pack design and launch economics

Use **service credits** as the product unit. Credits are usable on this service, and redeemed balances stay in their workspace. A gift is a one-time claim to a pack. Show the cost of input and output at checkout, on the pricing endpoint, and on each request receipt so buyers can tell how far the pack goes.

Proposed pilot model `gpt-6-luna`, subject to availability in our project and usefulness on actual customer workloads. Its Standard short-context rates as checked are **$0.10 per million uncached input tokens**, **$0.01 per million cached input tokens**, and **$0.50 per million output tokens**. Define the credit against the uncached input rate. Keep the pilot text-only on the Standard tier, with a proposed maximum of 8,192 input tokens and 1,024 output tokens per request. The gateway constructs the upstream request and excludes premium service tiers, tools, files and other separately chargeable features. Set explicit-only prompt caching with zero breakpoints to avoid Luna’s default cache writes and verify it in a test project before paid use. [GPT-6 Luna model and rates](https://developers.openai.com/api/docs/models/gpt-6-luna) · [OpenAI API pricing](https://developers.openai.com/api/docs/pricing) · [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)

| Provider usage | Debit at the pilot rate |
| --- | ---: |
| 1 uncached input token | 1 credit |
| 1 confirmed cached input token | 0.1 credit |
| 1 output token, including reasoning tokens reported as output | 5 credits |

Use the upstream-reported counts to settle. Cached input is a subset of total input. Subtract it before applying the uncached rate. Reasoning is included in output where the provider reports it there. Display input, cached input and output separately so customers can audit the charge. Use this same rate table for purchased packs. If adding other models or changing prices, publish a versioned table for new packs and handle existing entitlements according to their purchase terms. [OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting)

### Why the mix matters

| Customer workload | Upstream cost for 10M raw tokens | Raw tokens the same mix gets from 10M credits |
| --- | ---: | ---: |
| 75% uncached input, 25% output | $2.00 | 5.0M raw tokens |
| 25% uncached input, 75% output | $4.00 | 2.5M raw tokens |
| Uncached input only, theoretical bound | $1.00 | 10.0M raw tokens |
| Output only, theoretical bound | $5.00 | 2.0M raw tokens |

The 75/25 and 25/75 workloads consume 20M and 40M credits for 10M raw tokens, respectively. With the weighted pack, **full redemption costs $1.00 in standard metered inference** for either mix, assuming the published rates and full attribution. Provider cost from failures, tests, taxes and other fees sits outside this figure. A $20 supplier budget at those rates could cover the metered inference of 20 fully used packs in theory, and the pilot caps sales at five for room to observe real costs.

### What $4.99 earns at full redemption

The illustrative payment fee is `2.9% × price + $0.30`, or $0.44471 on $4.99. That is a scenario, and the live rate depends on country, currency and payment method. The $0.50 allowance below is a stress-test input for variable support, refunds, fraud and infrastructure per sale. It needs to be replaced with observed cost. Sales taxes collected for remittance and fixed costs are excluded. [Stripe Payments pricing overview](https://stripe.com/payments)

| Fully redeemed pack cost scenario | Inference | Left after inference and fee | Left after $0.50 variable allowance |
| --- | ---: | ---: | ---: |
| Proposed 10M weighted credits at the pilot rate | $1.00 | $3.55 | $3.05 (61.0%) |
| 10M raw tokens, 75% input and 25% output | $2.00 | $2.55 | $2.05 (41.0%) |
| 10M raw tokens, 25% input and 75% output | $4.00 | $0.55 | $0.05 (0.9%) |
| 10M raw tokens charged entirely at output price, theoretical bound | $5.00 | −$0.45 | −$0.95 (−19.1%) |

At your assumed $4.00 inference cost, five packs bring in **$24.95**, leaving **$2.73** after inference and the sample payment fee, before the other costs. Most of that disappears if the extra variable cost is $0.50 per pack. A 30% contribution target under those same assumptions requires a price of at least **$7.16** (`$4.80 / 0.671`, rounded up to cents). That makes a $7.49 test more useful than buying inventory on the original economics. With the Luna offer, $4.99 is an initial experiment. Customers can compare with OpenAI direct billing and OpenRouter’s credit packs, so a healthy markup alone says little about willingness to buy. The [comparison with other sellers](TOKEN_API_COMPARISON.md) covers price, budget control and who should choose us. [OpenAI prepaid billing](https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing) · [OpenRouter pricing](https://openrouter.ai/pricing)

Use `pack price − payment fees − inference − other variable cost` for contribution per pack, and `monthly fixed costs / contribution per fully redeemed pack` for break-even volume. Track payout delays and refund exposure separately from contribution. Maintain cash for sold but unused units and unredeemed gifts plus a refund reserve. Model the case where every pack is redeemed on the same day. Any launch price or larger pack follows observed buying behavior and contribution, with existing purchased terms honored or unused units handled under the purchase terms if the model becomes unavailable.

### Flexible package pricing

The catalog can offer multiple fixed-size packs with independently editable prices. These examples use **weighted service credits** at the existing input and output rates.

| Pack | Price | Retail price per 1M credits | Inference cost at full use |
| --- | ---: | ---: | ---: |
| 500,000 credits | $1.00 | $2.00 | $0.05 |
| 2,000,000 credits | $4.99 | $2.495 | $0.20 |
| 2,000,000 credits, alternative | $3.49 | $1.745 | $0.20 |
| 10,000,000 credits, proposed standard pack | $4.99 | $0.499 | $1.00 |

If the 500K pack is repeatable, four purchases cost $4.00 for the same 2M credits as the $4.99 pack. For a straightforward size discount, price 2M at $3.49 when it is the larger offer. For the original pilot, keep 10M at $4.99 as the standard pack and test 500K at $1 as a one-time trial. The sample `2.9% + $0.30` fee is about $0.33 on each $1 checkout. At full use, the 500K pack leaves about $0.62 after that fee and inference, or $0.12 under the $0.50 variable-cost scenario. Measure actual fees and support before making $1 purchases repeatable.

Store each offer as a stable package ID with a version, credit quantity, price in minor units, currency, credit tariff, publication status and any purchase limit. Support publishing, retiring and replacing versions through an operator command or configuration in Sprint 3. The storefront reads current offers and checkout accepts a package ID and version. The server loads the authoritative catalog entry and copies the amount, currency, credit quantity and tariff onto the order before opening hosted checkout. If the version changed before that point, show the new offer for confirmation. A checkout already created uses its saved terms until it expires. Settlement and gift redemption use the order snapshot, so editing the catalog cannot change the charge or credits that buyer agreed to. Top-ups under the same credit tariff add to the existing workspace balance.

## 3. Storefront and JSON API

### Buy for myself

1. Sign in or create a workspace. Pick a published pack and see its credit quantity, total price, model, daily limit and credit rates for input and output.
2. Pay through hosted checkout. The confirmation page reports `pending` until the server confirms payment. After confirmation, credit the workspace and show the receipt and remaining tokens.
3. Create or reuse a gateway API key. Show a new key once, let the customer revoke it, and provide a ready-to-run JSON request. Grant access as soon as the payment is confirmed and credited. Future purchases add to the same workspace. A delayed payment stays pending until settlement. [Stripe Checkout fulfillment](https://docs.stripe.com/checkout/fulfillment)

### Buy as a gift

1. Offer the same pack as a gift. After confirmed payment, issue a single-use claim link or code scoped to that pack. The buyer can share the claim link with the intended recipient.
2. The recipient signs in and confirms which workspace will receive it. Consume the claim and grant the pack in one transaction. A forwarded claim can be used by whoever holds it until redeemed, so show that behavior before payment. Keep the recipient’s key and usage private from the buyer. A request that merely opens the link does not consume it.
3. Show the buyer `pending`, `ready`, `claimed`, or `refunded`. Support can revoke an unclaimed code and reissue it to the verified buyer. Once claimed, the units stay in the recipient’s workspace. Plan refunds, disputes and reversals for both pre-claim and post-claim cases. Store only a digest of a high-entropy claim code, rate-limit claim attempts, and keep the raw code out of logs and analytics.

### Sample first request

The hostname and interface below describe the proposed product. The dashboard generates the example using the customer’s workspace and their own gateway key.

```bash
curl https://api.your-gateway.example/v1/text \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: product-summary-001' \
  -d '{"input":"Summarize this product description in one sentence.","max_output_tokens":200}'
```

Return a request ID, text, input and output token counts, credits charged, remaining pack balance and daily headroom. Provide `GET /v1/pricing`, `GET /v1/balance`, `GET /v1/usage`, and `GET /v1/requests/{id}` for rates, account state and request status. Usage history and CSV report request IDs, model, time and counts. Start with a small documented JSON contract and text-only responses. Reassess OpenAI SDK compatibility and streaming after the pilot shows a real need for them.

| Client outcome | API behavior |
| --- | --- |
| Valid request and enough balance | `200` with the response and usage when settled |
| Balance below the required reservation | `402` with `insufficient_balance` and the estimated units needed |
| Required reservation exceeds today's daily credits | `429` with `daily_credit_limit`, the required and available credits, and the UTC reset timestamp |
| Workspace rate ceiling reached | `429` with `Retry-After` where the limiter supplies it |
| Same idempotency key with different request data | `409` with `idempotency_conflict` |
| Same request is running or being reconciled | `202` with a status URL |
| Ledger, limiter or upstream unavailable | `503`, with a request ID and whether to poll or retry the same request |

## 4. Reuse the existing gateway and limiter

```text
Developer -> HTTPS JSON gateway -> existing gRPC limiter -> Redis
                                -> PostgreSQL credit ledger and spend controls
                                -> OpenAI Responses API with our project credentials

Storefront -> hosted checkout -> verified payment webhook -> PostgreSQL
Gift claim -> storefront ---------------------------------> PostgreSQL
Dashboard  -> balance and usage read API -----------------> PostgreSQL
```

| Component | Use in the pilot |
| --- | --- |
| [Python gateway example](../examples/gateway-python/gateway.py) and [`Check` RPC](../proto/rate_limiter.proto) | Reuse the HTTP-to-gRPC request pattern and status mapping. Build the production endpoint with FastAPI and real workspace key lookup. The demo forwards to a stub. |
| [Merchant and customer isolation](PRODUCT_PLAN.md) | The gateway acts as the platform’s merchant. Map the bearer key to a workspace and pass the internal workspace identifier to `Check`. Keep limiter check credentials and operator credentials internal. Start with a workspace burst limit, a longer-window request limit, and a fleet-wide concurrency ceiling based on upstream capacity. |
| [Current quota, top-up and payment code](../control/README.md) | Reuse management and portal patterns. The current top-up is scoped to a quota period, the limiter debits a known cost at admission, and the payment implementation is a sandbox. Inference needs a separate prepaid balance with a hold before dispatch and settlement after authoritative usage arrives. |
| PostgreSQL | Authoritative record for orders, paid entitlements, gift claims, reservations, charges, reversals and spend guards. Keep Redis for rate enforcement. Existing testing identified the risk of losing acknowledged increments under asynchronous Redis replication, so the Redis quota counter cannot stand in for the purchased balance. [Failover evidence](thesis/evidence/billing_failover_2026-11-24.md) |

### What hashing the API key means

When a customer creates a gateway key, generate a strong random secret, show it to that customer once, and store its SHA-256 digest with the workspace ID, key label and status. On each call the customer sends the original key in `Authorization: Bearer` over HTTPS. The gateway computes its digest, looks up the active key, then loads the workspace and checks its limits. The digest protects the stored credential and can serve as the lookup value. The authoritative credit balance lives in the workspace ledger. If a key is lost or leaked, issue a replacement and revoke the old one. The workspace keeps its credits and usage history. Our control plane already uses this pattern for merchant check and management keys. [Project key handling](../control/README.md#security) · [Python secure token generation](https://docs.python.org/3/library/secrets.html) · [OWASP REST security](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html)

| Secret | Who uses it | What it does |
| --- | --- | --- |
| Customer’s gateway API key | The customer’s server | Authenticates recurring inference requests to one workspace. One key can spend from multiple packs purchased for that workspace. |
| Gift claim code | The recipient | Redeems the paid pack once into the recipient’s workspace. The recipient then creates or uses their own gateway key. |
| Our upstream OpenAI API key | Our server | Authenticates requests to OpenAI. The gateway loads it from a secret manager for outbound calls. |

Scope gateway keys to inference and the workspace’s allowed read endpoints. Use the signed-in dashboard session for purchases, key creation, revocation and gift claims. Keep original keys out of logs, URLs and receipts. [OWASP secrets management](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)

### Request accounting

1. **Identify and bound the call.** Resolve the gateway key to a workspace. Enforce body size, customer rate and in-flight limits before counting. Validate the fixed model and requested output. Count the normalized request with the provider’s input-count endpoint, including server instructions. Use the same payload and model for generation. Verify model access, agreement between counted and reported input, and any costs or rate effects of the extra API call during the pilot. An unavailable count stops the request until a reliable reservation can be made. [OpenAI token count](https://developers.openai.com/api/docs/guides/token-counting)
2. **Reserve before sending.** For the pilot, reserve `input_count × 1 + max_output_tokens × 5` credits, treating all input as uncached up front. In one database transaction, bind `(workspace_id, idempotency_key)` to a keyed fingerprint of the validated request and hold the credits against **both the workspace pack and its daily allowance**. Also reserve the maximum expected upstream cost against the platform budget. Each check includes existing in-flight holds. Store credits as integer tenths internally, keep payments in minor currency units, and represent upstream cost separately at fixed-point precision. If any hold fails, roll back the others and reject before generation. A retry uses the saved operation instead of reserving twice.
3. **Dispatch once per locally accepted attempt.** Record the dispatch state durably before handing off to the provider. Send `max_output_tokens` to the Responses API and disable automatic retry after an uncertain delivery. Record provider request and response IDs when available. A client retry with the same key retrieves status. In the pilot, saved status and usage can be replayed without persisting the generated text. Document that a client losing the response can recover its status and charge, and has to opt into a new request to regenerate it. [Responses API reference](https://developers.openai.com/api/reference/python/resources/responses/methods/create)
4. **Settle once.** Replace the holds with final wallet and daily debits at the saved credit rates and book the provider cost separately. Verify the charge fits the hold. For example, reserving `1,000 input + 500 × 5 = 3,500` credits and settling `1,000 uncached input + 250 × 5 = 2,250` credits releases **1,250**. Any confirmed input cache hit reduces the charge further. A definitively unsent request releases its holds. Unexpected usage above the bound triggers a stop and review before further dispatch on that adapter. The business absorbs any supplier cost above the supported customer charge.
5. **Handle uncertain outcomes and outages.** A crash or timeout after dispatch may still incur provider cost. Preserve the request record and keep the spend accounted for until reconciled. Set an operational deadline for releasing the customer hold if confirmed usage cannot be attributed. Keep the estimated supplier exposure in the business records and absorb unverified charges. Stop new generation when the ledger is uncertain, or the limiter is down or returns an unverified admission. Use receipts, usage exports and provider cost totals for reconciliation. Provider aggregates check totals by period or project. They may lack enough detail to recover every ambiguous request. [OpenAI organization cost reporting](https://developers.openai.com/api/reference/cli/resources/admin/subresources/organization/subresources/usage/methods/costs)

### The 9.99M daily usage example

With a limit of 10,000,000 credits and 9,990,000 settled today, **10,000 credits remain** if there are no holds. A new request whose maximum charge is 200,000 credits gets `429 daily_credit_limit` before the provider receives a generation request, even if the prepaid wallet has enough. If 200,000 means **raw tokens**, the request is first priced by input and output and still has to satisfy the API’s per-request size limits. The hard-cap decision uses the priced reservation once the request is otherwise valid.

If the counted uncached input is 6,000 tokens, 10,000 credits of headroom can cover at most `floor((10,000 − 6,000) / 5) = 800` output tokens. A request specifying 1,024 output tokens needs 11,120 credits, so the response can show 800 as the largest output cap that fits. If the input itself uses all the headroom, the customer must shorten the prompt, or wait for reset or add pack credits as appropriate. A top-up adds pack balance. The daily cap still applies. The gateway only lowers a requested output cap with explicit client opt-in or a new request.

```json
{
  "error": "daily_credit_limit",
  "credits_required": "11120.0",
  "daily_credits_available": "10000.0",
  "max_output_tokens_allowed": 800,
  "resets_at": "2026-12-23T00:00:00Z"
}
```

Use a UTC day from the database when the reservation is made and keep that day on the request record. A request admitted just before midnight settles against its original day. Until the request settles, its wallet hold still reduces the amount available after midnight. If two 8,000-credit requests race for the last 10,000 daily credits, only one can reserve. The gRPC limiter remains useful for rate controls, and the database transaction enforces the credit ceiling.

### Payments, ledger, and upstream spend

- **Grant once.** Create an order server-side with the package version, price, currency, credits, tariff, buyer, and self-or-gift type. On the payment provider webhook, verify authenticity and confirm the successful amount, currency and order mapping against that order. Under a unique payment or order constraint, atomically grant a pack or mark a gift claimable. Store payment event IDs for reconciliation. Reconcile operator changes, duplicates, retries and out-of-order events with append-only entries. The payment confirmation screen reads persisted state. [Stripe Checkout fulfillment](https://docs.stripe.com/checkout/fulfillment)
- **Account for every credit.** Track `wallet_available = granted − reversed − settled − held` and `daily_available = daily_limit − settled_today − held_today`. Reserve up to the lower headroom. Keep the wallet, daily counters and request state consistent in SQL transactions. Refunds revoke unspent entitlements under the purchase terms and avoid reversing usage that already occurred. Freeze disputes for review and record any loss or receivable separately. Make immutable references for grants, reservations, settlements, releases and refunds, and test backup restoration before holding live customer funds.
- **Cap operating exposure.** Use distinct OpenAI projects and scoped server credentials for sandbox and production. Keep upstream API keys out of browsers, client JSON, source control and logs. Set a provider hard spend limit where available, plus alerts and separate local controls for total and in-flight costs. The OpenAI prepaid balance can be exceeded briefly, and upstream rate limits and spend limits are distinct. The gateway must also reject excess traffic and expose an operator pause for generation and new sales. [OpenAI key management](https://developers.openai.com/api/docs/guides/api-keys) · [OpenAI spend limits](https://developers.openai.com/api/docs/guides/spend-limits) · [OpenAI prepaid API billing](https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing)
- **Protect customer data and acceptable use.** Offer one verified workspace per pilot buyer, with revocable API keys, limits and a report-abuse contact. Disclose that OpenAI processes the submitted text. Log request IDs, model and usage counts, and omit prompts and generated text from application logs by default. Use `store=false` on the pilot’s Responses requests and describe applicable provider retention separately. Set a retention and access policy for account and payment records, and use OpenAI’s usage requirements in the customer terms. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data) · [OpenAI Usage Policies](https://openai.com/policies/usage-policies/)

## 5. Complexity and delivery sprints

The JSON gateway is a moderate project. A paid service is substantially harder because one order or request can touch the payment processor, our database and the model provider. Each has its own failure and retry behavior. The largest risk is issuing credit twice, overspending the wallet or daily limit under concurrency, or losing track of supplier cost when a request times out after dispatch.

| Area | Complexity | What the repo gives us and what we need |
| --- | --- | --- |
| Workspace keys and request limits | Low to moderate | The control plane already hashes merchant keys. The demo gateway tests key-to-customer mapping and calls gRPC `Check`. Build real workspace key management and a verified sign-in flow for the dashboard. Use `Check` for request-rate policy. [Gateway tests](../control/tests/test_gateway.py) · [Control plane](../control/README.md#keys-failed-sign-ins-and-the-audit-log-p5) |
| Text adapter and weighted metering | Moderate | The demo gateway has a stub upstream. Add one text adapter that applies the model settings, counts the normalized request, passes the exact output cap, and uses confirmed provider usage for settlement. The credit conversion itself is straightforward. [Gateway example](../examples/gateway-python/gateway.py) |
| Prepaid ledger, concurrency and reconciliation | High | `Check` consumes a known cost at admission. The existing quota counts and top-ups are period-based. Build a durable wallet with holds for the daily and pack limits, record settled usage after generation, and reconcile supplier cost. This is the critical path. [gRPC contract](../proto/rate_limiter.proto) · [Redis failover evidence](thesis/evidence/billing_failover_2026-11-24.md) |
| Hosted checkout and payment events | Moderate to high | The existing payment implementation is a sandbox for invoices. Add real checkout integration in test mode for one-time packs, then validate confirmed orders, webhook retries, refunds and disputes against the new ledger. [Current billing and payments](../control/README.md#billing-and-payments-p3) |
| Gift claims, bonuses and operations | Moderate after the ledger | Gifts add a single-use entitlement and a refund path after redemption. Bonuses add eligibility and a one-time grant on the next purchase. Operating the pilot adds monitoring, backups and support. |

### Schedule for one developer

The [full sprint plan](TOKEN_API_SPRINTS.md) details work, dependencies and acceptance tests for Sprints 0–6. The [Sprint 0 specification](TOKEN_API_SPRINT_0.md) records the proposed pilot contract and open commercial decisions.

Estimates assume a developer familiar with the repo, one text model, a small catalog of preset packs, one market and payment processor, a simple dashboard, and a deployment environment with managed PostgreSQL. A developer-day is one focused workday. Sprint length can vary with availability. Provider and processor approval lead times, and the 30-day customer observation period, sit outside the engineering estimates. Start the approval conversations in Sprint 0 while building locally or in sandbox.

| Sprint | Effort | Scope | Exit test |
| --- | ---: | --- | --- |
| 0. Confirm the offer and design | 2–3 days | Interview five prospects as scheduling permits. Show the $4.99 pack and gift flow. Confirm launch-market assumptions, send the provider and payment questions, and agree on credit units, API contract and wallet invariants. | A written pack specification, ledger state sketch, and test cases for the 9.99M example, duplicate payment and uncertain upstream response. Record the external decisions still pending. |
| 1. Connect the gateway | 4–6 days | Build the FastAPI text route. Seed test workspaces and keys, store only their digests, and integrate gRPC `Check` with deadlines and status mapping. Use a fake upstream with configurable usage and errors. | A developer can run one JSON request end to end. Unknown or revoked keys, cross-workspace access, rate-limited calls and limiter failures never reach the fake generation endpoint. |
| 2. Build prepaid accounting | 6–8 days | Add SQL migrations, weighted metering, pack and UTC daily holds, request idempotency, settlement, supplier cost limit and reconciliation. Use manual test credit grants. Validate the provider adapter against the fake first, then on a bounded internal test project when available. | A confirmed request deducts the right credits and releases unused holds. Two concurrent requests cannot overspend. A 200,000-credit request with only 10,000 left incurs zero generation calls. Retry, UTC rollover and crash-recovery tests pass. |
| 3. Sell a pack in sandbox | 5–7 days | Build the configurable pack catalog, verified sign-in, self-use checkout, verified payment events, balance, receipt and request history. Provide a copyable JSON example. Exercise delayed payments, refunds and disputes in test mode. | One confirmed sandbox payment creates one grant. Changing a pack price between checkout creation and payment preserves the original price and credits. The buyer sees the matching ledger entry and can make a JSON request. |
| 4. Prepare and launch the private pilot | 4–6 days | Deploy, configure secrets, alerts, live limits and backups, and rehearse incident response. Once provider and payment approvals are in place, invite the first five buyers. Use the $20 upstream pilot envelope and reconcile signups, payments and supplier cost daily. | Restore a backup, verify the separate sales and inference stops, reconcile a staged purchase and use, and complete the live checklist. Start with self-use checkout. |
| 5. Add gift purchases | 4–6 days | Reuse checkout for a gift SKU, create a one-time claim, support recipient redemption and buyer status, and handle refunds and disputes before and after redemption. | Concurrent claims create one recipient grant. A link preview leaves the claim active. Refund and dispute tests reconcile the gift and customer ledgers. The provider and payment approval covers the gift flow before enabling it. |
| 6. Test the repeat-purchase bonus | 2–4 days | Use the day-30 pilot evidence to decide which cohort to test. Offer the 500,000-credit bonus on the next paid pack, with one grant per workspace and a dedicated promo entry in the ledger. | An eligible second purchase grants the bonus once. Refunds and webhook replays reconcile. Track next purchases and contribution against the pilot baseline. |

**Milestones.** Sprints 0–1 give a mocked JSON demo in **6–9 developer-days**. Sprints 0–3 give a sandbox purchase-to-generation flow in **17–24 days**. Sprints 0–4 target paid-pilot readiness in **21–30 days** (about four to six full-time workweeks). The live launch also depends on provider and payment approvals. Gift and bonus work brings the total to **27–40 developer-days**, plus the elapsed time needed to observe the pilot. Keep the first release to text-only requests, one model and self-use purchases.

### Sprint 2 acceptance examples

- **Credit math.** Check uncached input, discounted cached input, and output including reasoning. For 1,000 uncached input tokens and a 500-output-token cap, hold 3,500 credits. A confirmed response with 250 output tokens charges 2,250 and releases 1,250.
- **Hard ceilings.** Check the pack balance, daily balance and platform budget in the same reservation. With 10,000 daily credits available, two concurrent requests reserving 8,000 each admit exactly one. A call holding credits before midnight settles against its original UTC day.
- **Retry and recovery.** Replay the same request ID and body, reject conflicting bodies, and simulate a crash after dispatch. The gateway creates at most one local charge. An uncertain supplier call stays recorded for reconciliation and a client retry can retrieve its status. Include one confirmed failed request that releases its hold.
- **Dependency outage.** If Redis, PostgreSQL or required preflight counting is unavailable, refuse the request before generation. Verify the operator can also stop generation independently of the payment flow.

For an initial go/no-go, aim for at least **three paid activations from five invited buyers**, at least **two who return in a second week or request another pack**, **zero mismatched balance entries**, and **at least 30% contribution** at full redemption under observed fees and a reasonable output-heavy cost stress test. Treat the five-customer result as qualitative evidence. Also track time from confirmed checkout to first successful API call, median and p95 top-up activation delay, support minutes per buyer, actual token mix, average and ceiling costs, payment fees, refund and dispute incidence, and supplier failures. If buyers mainly want lower token prices, test a different offer before increasing acquisition spend. If they value handing coworkers or clients a controlled allowance, prioritize gift delivery and usage reporting.

### Paid launch checklist

On December 28, 2026, items 2 to 5 pass in the sandbox, with the payment simulator and the fake model. In item 6,
restore, export and both pauses also work there. A box stays open until its check passes with the real payment
company and the real model. The [sprint plan](TOKEN_API_SPRINTS.md#what-is-left) lists what is left.

- [ ] Provider and payment approval for the exact service, supported selling geography, checkout terms, privacy disclosure and refund process. Confirm the gift model separately before Sprint 5 release if earlier approval only covered self-use.
- [ ] Payment grants are idempotent under duplicate and concurrent events. Confirmed orders, grants and balances reconcile.
- [ ] Revoking or replacing a gateway key preserves the workspace balance. Only authorized users can read or act on each workspace.
- [ ] Simultaneous requests near the balance or daily cap, a hold crossing midnight, upstream errors with and without usage, client disconnects, crashes during dispatch, and restarts during settlement preserve the ledger invariant.
- [ ] Tests cover the 9.99M scenario, an empty wallet, exact headroom, cached-input discounts, reasoning already included in output, output cap, burst limit, revoked key, cross-workspace reads, ledger and Redis outages, and the platform spend stop. Confirm denied requests create zero generation calls.
- [ ] Test-project usage and provider costs reconcile, backups can be restored, UTC billing records are exportable, and the operator can pause sales or inference independently.

## 6. Sales and retention

### Sell the first five packs

1. Pick one use case, such as developers adding a summary, classification or text extraction feature to a small app. Recruit the first buyers through direct conversations with developers you can reach and through communities that allow a product demo. Ask each prospect to bring an existing API request so you can show what it would cost and how quickly it would run through the gateway. Favor a small group you can onboard personally over paid ads at this price.
2. Show one clear offer. **$4.99 for 10M usage credits, with a hard daily cap, visible usage per request, and access when payment is confirmed.** The product page has a credit calculator, a copyable JSON example, and **Buy for myself** and **Buy as a gift** choices. For a concrete price example, 1,000 uncached input tokens and 200 output tokens use 2,000 credits. At exactly that request size a pack covers **5,000 requests**. Display that assumption alongside the number.
3. Make activation the first milestone after payment or gift redemption. Show three steps in the dashboard: create a key, run the sample, and find the usage record. Help buyers who paid but never made a successful request. When an active buyer has 20% left, show the remaining credits and a top-up link in the dashboard. Existing integrations keep their key.
4. Track invited developer → paid purchase → first successful JSON call → second purchase. Ask gift buyers if the recipient claimed the pack and used it, using aggregate product events for analytics and keeping the recipient’s usage private from the buyer. During the five-pack pilot, use those observations to learn which benefit drove the purchase.

### Offer a bonus on the next purchase

Use day 30 as a **review date** for the pilot. Paid credits stay in the wallet. If someone has a large unused balance, show their balance and help them find a use for it. Once there is capacity for repeat sales, offer **500,000 bonus credits** on the next confirmed $4.99 purchase to workspaces that made a successful call and have **2M credits or less** left. That includes customers who used their whole pack, so there’s no incentive to leave a few credits unused. Limit the reward to one per workspace. The bonus goes to that workspace. A transferable gift remains a separate checkout choice.

| Follow-up offer | What it does | Projected contribution per next pack |
| --- | --- | ---: |
| 500,000 bonus credits | Adds 5% more credits at checkout and costs $0.05 at the pilot’s metered rates if fully used | $3.00 |
| $0.50 off the next purchase | Reduces the checkout price to $4.49 | $2.56 |

Both projections use the inference, payment fee, and $0.50 variable-cost assumptions in Section 2. The offers differ in value to customers. Use the bonus first with customers who are close to needing a top-up. Test the discount later if paying at checkout is the barrier. Issue the bonus as a separate ledger grant tied to the qualifying paid order, with a uniqueness constraint so payment retries cannot issue it twice. No cash value or transfers for bonuses. Reverse unspent bonus credits when the qualifying order is refunded under the sale terms. Track incremental second purchases and contribution, with a comparison group once enough workspaces are active.

If a later offer requires a **paid-credit expiry**, choose the market and verify the terms there before introducing it. Disclose the expiry date, what happens to the balance, and any separate promotion deadline before checkout. Send a balance reminder before expiry. One option for a new expiring SKU is to let buyers carry up to 1M unused credits into the next pack if they refill before expiry. Model and test that separately while honoring terms already sold.

## Decisions for the founder

| Decision | Starting proposal | What would change it |
| --- | --- | --- |
| Who buys first | Developers you can onboard directly who need a capped budget for one app | Agencies or teams consistently ask for a pool they can distribute across clients |
| Model and pack | $4.99 for 10M weighted service credits on the single validated Luna model | Target tasks need higher quality or longer output, or buyers ask for additional models with a published credit rate per model |
| Where to sell | One market and currency where the entity can onboard with a processor, chosen before paid testing | Settlement costs or voucher rules make that market uneconomical |
| Gift priority | Start the pilot with self-use. Enable gifting after the Sprint 5 claim, refund and approval checks pass. | Interviews show that gifting is the main reason buyers would pay, or there is little need to gift |
| Repeat purchase | Keep unused paid credits and offer one 500k-credit bonus on a qualifying second purchase | Activation is the blocker, customers prefer a lower checkout price, or the reward fails to raise repeat purchases |

The first business decision is whether buyers will pay **$4.99 for a 10M-credit budget with instant API access, published rates and a hard daily limit**. The first engineering milestone is an authenticated JSON call through the existing limiter to a fake upstream. The first complete sandbox sale proves that one payment adds one pack, one request settles correctly, and an over-budget request is refused before generation.
