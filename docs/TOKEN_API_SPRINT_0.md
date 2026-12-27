# Sprint 0 — prepaid inference pilot

**Status.** The local pricing and credit calculator is implemented. Five prospect interviews, the selling market, provider confirmation, and processor eligibility remain open. See the [business plan](TOKEN_API_BUSINESS_PLAN.md) for the pilot assumptions and the [full sprint plan](TOKEN_API_SPRINTS.md) for delivery.

## Runnable sandbox

The [local sandbox](../control/README.md#prepaid-text-api-sandbox) publishes editable, versioned packs at `GET /v1/pricing` and previews the credit rules with fixture balances and counts. The [Sprint 1 gateway](../control/README.md#try-the-gateway) connects authenticated JSON and gRPC to a fake model. With the [Sprint 2 PostgreSQL ledger](../control/README.md#run-the-prepaid-ledger), real transactions enforce simulated wallet, daily and supplier limits and persist receipts across restarts.

## Pilot offer and pricing

| Item | Pilot proposal |
| --- | --- |
| Customer | Independent developers with an existing text feature who want one project budget and predictable API spend |
| Standard pack | 10,000,000 weighted service credits for USD $4.99, with visible rates and access after confirmed payment |
| Alternate offers | Show 500,000 credits for $1 as a one-time trial in interviews. Keep it disabled initially. If testing 2M as the larger pack alongside a repeatable $1 trial, show $3.49. Four repeatable 500K purchases at $1 already give 2M credits for $4.00. |
| Launch size | Five paid packs across five invited workspaces, with one initial pack per workspace and a $20 internal supplier budget |
| Model | One text-only Standard model, initially `gpt-6-luna` pending project access and metering checks. Cap the full normalized input at 8,192 tokens and requested output at 1,024 tokens. |
| Customer limits | Default 10M credits per workspace per UTC day. Unused paid credits carry forward during the pilot under the published terms. |
| Gifts and follow-up | Test gift interest in interviews. Deliver self-use checkout first. A later gift is a one-time claim to our service in the recipient’s workspace. Review remaining balances after 30 days. The proposed 500K repeat-purchase bonus is a separate grant, once per eligible workspace. |

At the published Standard short-context rates, 10M fully used weighted credits cost $1 in metered inference, and five packs cost $5. At $4.99 and an illustrative fee of 2.9% + $0.30, the standard pack leaves $3.05 after inference and a $0.50 variable-cost allowance. The $1 trial leaves $0.12 under the same assumptions. These figures exclude tax and fixed costs. Measure payment fees, support, refunds, counting and reconciliation costs against the business plan’s 30% contribution target at full redemption before expanding. [OpenAI model rates](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Business plan assumptions](TOKEN_API_BUSINESS_PLAN.md#what-499-earns-at-full-redemption)

Store immutable catalog versions with package ID, version, credit quantity, amount in minor units, currency, tariff ID and purchase limit. Track which versions are published. Publish a new version to change price or quantity. At checkout creation, read the published version and save its terms to the order in one transaction. A stale version gets an updated quote for explicit confirmation. A checkout already issued uses its saved terms until it expires. Fulfillment and gift claims read the order snapshot. The pilot uses one tariff for all packages. A future tariff or model change needs explicit handling for credits sold under prior terms.

## JSON API and limiter

Provide authenticated HTTPS `POST /v1/text` with `Authorization: Bearer …` and an opaque `Idempotency-Key` of 1–128 printable ASCII characters without spaces. The JSON body contains nonempty `input` text and integer `max_output_tokens` from 16 to 1,024. Reject unknown fields. The gateway selects the model, server instructions, and tier. Apply a transport body-size cap before parsing and a model-token cap after counting. Measure body sizes, request rates, in-flight limits and deadlines with the Sprint 1 mock before selecting deployment settings. [Responses API reference](https://developers.openai.com/api/reference/python/resources/responses/methods/create)

```json
{"input":"Summarize this product description in one sentence.","max_output_tokens":200}
```

Generate workspace API keys from 32 random bytes and show the bearer value once. Store its SHA-256 digest, workspace, label and active status. Derive workspace identity from the active key and scope all lookups to that workspace. A replacement key can retrieve requests and spend the same balance. The OpenAI credential belongs to the gateway’s server project. Dashboard sessions authorize purchases, key management and gift claims. Redact credentials and omit input and output text from request logs and the credit ledger. [Existing control-plane key pattern](../control/README.md#security)

Reuse the [gateway example](../examples/gateway-python/gateway.py) and [gRPC Check contract](../proto/rate_limiter.proto). Send `cost=1`, the internal workspace ID, a server-selected traffic rule and a stable server request ID. Use an explicit gRPC deadline. The traffic rule limits request count and burst. Proceed only on gRPC OK with `allowed=true` and `reason=REASON_OK`. Traffic or request-quota denials map to HTTP 429, suspension to 403, and missing or unverified decisions to 503. PostgreSQL owns the exact paid-credit limits because an asynchronous Redis failover can lose acknowledged increments. [Redis failover evaluation](thesis/evidence/billing_failover_2026-11-24.md)

Count the same model, text and instructions the gateway sends for generation. Put authenticated rate and in-flight checks ahead of counting. Check the cost, throttling and counted-versus-billed input of the token-count endpoint in a bounded test project. If counting incurs supplier charges, include them in a separately reserved preflight allowance before making that call. Keep tools, files, streaming and separately priced features disabled. Send `max_output_tokens`, `store=false` and `service_tier=default` on generation. Luna can write to cache by default at a higher input rate. Set `prompt_cache_options.mode=explicit` with zero breakpoints and verify zero cache writes in the test project. The cached-read weight remains in the usage calculator for confirmed cached input and its mock tests. Document provider retention separately. [OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting) · [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

| Outcome | HTTP contract |
| --- | --- |
| Success | `200` after settlement commits, with request ID, text, usage counts, credits charged, wallet balance and daily headroom |
| Same key and same body | `202` with a status URL while pending or reconciling. After settlement, `200` with the stored usage and receipt, with `text_available=false` to indicate the text is unavailable. |
| Same key and different body | `409 idempotency_conflict` |
| Missing or revoked key, invalid JSON, or input too large | `401`, `400`, or `413` respectively. A cross-workspace request lookup returns `404`. |
| Insufficient pack credits | `402 insufficient_balance` with required and available credits |
| Insufficient daily credits | `429 daily_credit_limit` with required and available credits, UTC reset time and the maximum output cap that fits when at least 16 tokens fit |
| Traffic limit or suspension | `429 rate_limited` with `Retry-After` when known, or `403 workspace_suspended` |
| Dependency or platform budget unavailable before dispatch | `503` with retry guidance. If generation may have started, use the pending receipt and status endpoint. |

`GET /v1/requests/{id}` returns the workspace’s request state and receipt, including any final failure. `GET /v1/pricing` publishes the model, tariff and active offers. Authenticated `GET /v1/balance` and `GET /v1/usage` expose balances and usage for that workspace. Credit amounts are decimal strings with one fractional digit. Report wallet and daily headroom separately, since a purchase replenishes the wallet and the daily limit resets at midnight UTC. When both limits would deny a request, return the wallet error first and include both balances. Clients can send a new request with a smaller output cap.

## Credit accounting and request states

- Store credits as integer tenths. For authoritative usage with `input`, `cached` and `output` counts, compute `10 × (input − cached) + cached + 50 × output` tenths. Require nonnegative counts and `cached ≤ input`. Output includes billed reasoning tokens. Reserve `10 × counted_input + 50 × max_output_tokens` tenths, budgeting all input at the uncached rate.
- The wallet’s spendable balance is granted credits minus reversed credits, settled debits and active holds. Daily headroom is the workspace day limit minus settled debits and active holds attributed to that day. Determine the UTC day from the database at reservation. Settlement and release always use that day. The same unresolved hold continues to reduce the wallet balance across midnight.
- In one PostgreSQL transaction, serialize mutations to the affected wallet, workspace day and platform budget, in a consistent lock order. Check both credit balances, workspace status and the supplier budget, then save the holds and the rate and day snapshots together. A denied reservation writes zero holds and dispatches zero generation calls. Serialize operator reductions in the daily cap with reservation, and make reductions below existing settled use plus holds effective the next UTC day.
- Keep supplier costs in fixed-point USD units and payment amounts in currency minor units. Include settled supplier cost, active reservations and unresolved exposure in the $20 operating envelope. Keep generation and sales pause controls independent. Count confirmed charges for failed requests in supplier costs. Reconcile daily against the provider project’s aggregates and available request evidence. [OpenAI prepaid API billing](https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing)
- Keep append-only accounting events with references to orders, grants, reservations and supplier attempts. Allocate holds to specific pack grants, oldest eligible grants first, so refunds identify the unspent units of the affected purchase. Update the journal and balance projections atomically. Verify that a restored database reproduces balances and open obligations before live sales.

Bind a unique `(workspace_id, idempotency_key)` row to a fingerprint of the validated client fields using a server-held HMAC key. Pin the model, tier and instructions version with the reservation. Keep the binding throughout the pilot. An exact retry reads that request. A retryable pre-dispatch denial can reenter preflight with the same body under an atomic owner claim. A stale worker loses authority to reserve or dispatch after its claim is replaced. The same request can cross the dispatch boundary only once.

| Durable state | Transition and accounting |
| --- | --- |
| `preflight` | Validate and count. A single active owner may attempt reservation. A retryable denial leaves zero generation holds. |
| `reserved` | Credit and supplier holds exist. An atomic claim moves to `dispatching` before the outbound call. Recovery can release a stale undispatched hold only by atomically invalidating that claim. |
| `dispatching` | The caller may have reached the provider. Disable automatic generation retries. Record provider request and response IDs when received. Finish accounting independently of a client disconnect. |
| `settled` | One transaction replaces holds with confirmed debits and releases any remainder. Save usage and receipt durably before returning success. A partial completion with confirmed usage can be settled once under the same bounds. |
| `released` | Release all holds on a conclusively unsubmitted call or a confirmed zero-usage outcome. A failure with unresolved usage follows the uncertain path. |
| `uncertain` | After a dispatch timeout, crash or missing usage, preserve both holds and surface the status. Settle attributable usage promptly if it arrives. After a proposed 24-hour reconciliation window, release the customer hold with a terminal no-charge receipt if usage remains unverified. Keep the supplier estimate reserved or book it as a loss until reconciled. Late findings after customer release affect supplier records only. |

If reported input or output exceeds the request’s admitted bound, usage fields contradict one another, or a separately priced feature appears in the response, pause the adapter, record the discrepancy and release the customer hold with a no-charge receipt. Keep the supplier exposure accounted for. A database crash after supplier submission can lead to a missing response and an `uncertain` receipt even if the provider finished the call.

## Orders and gifts

1. Create checkout from a server-owned order snapshot and reserve a pilot sale slot. Reuse the same order when retrying checkout creation. Reclaim a slot when the processor confirms checkout is expired and unpaid. If an unexpected extra payment arrives for a closed order, reconcile it for refund before granting credits.
2. Authenticate payment events and check the processor’s authoritative state, payment ID, order mapping, amount and currency. Add unique constraints for event IDs and fulfilled payment and order IDs. Confirmed self-use payment and its grant commit together. A confirmed gift payment creates one claimable entitlement. Pending or delayed payments leave the order pending. Treat a browser redirect as a status view. [Hosted checkout fulfillment](https://docs.stripe.com/checkout/fulfillment.md?ui=full-page)
3. Reconcile refunds and disputes against provider state so an older payment event cannot reactivate a refunded order. Freeze affected entitlements while reviewing an open dispute. Record credits already used and adjust remaining units according to the published refund terms. Keep credits allocated to an active hold frozen until that request settles or releases. Reverse only available units and book any unrecovered amount as a business loss or receivable. [Payment event ordering](https://docs.stripe.com/webhooks#event-ordering)
4. In Sprint 5, create a separate high-entropy gift claim code and store its digest. Require an explicit authenticated redemption, with the claim state change and recipient grant in the same transaction. A link preview leaves the gift claimable. Apply pre-claim refunds to the gift entitlement and post-claim refunds to the associated recipient grant under the reviewed terms. The buyer sees claim status. Recipient request history stays private.

## Acceptance cases

These are expected outcomes. Sprints 1–3 and 5 implement the corresponding integration tests.

| Case | Fixture | Expected outcome |
| --- | --- | --- |
| Daily ceiling at 9.99M | 10M/day, 9.99M settled, wallet can cover a proposed 200K-credit hold | Reservation denies with 10K available and zero generation calls. This is a ledger fixture. |
| Valid request near the same cap | 6,000 counted input, requested 1,024 output | 11,120 credits required. API returns `429 daily_credit_limit`, suggests 800 output, makes zero generation calls. A new request at 800 fits exactly. |
| Daily headroom race | Two concurrent 8,000-credit holds, one workspace, 10,000 daily credits left | One commits and the other is denied. Repeat with 10,000 wallet credits and ample daily headroom to exercise the wallet lock. |
| Confirmed and cached usage | Hold 3,500 for 1,000 input and 500 output. Settle 1,000 total input, 200 cached and 250 output including reasoning. | Charge 2,070 credits and release 1,430. Without the cache hit, charge 2,250 and release 1,250. |
| Midnight boundary | Hold 8,000 from a 10,000-credit wallet just before midnight and settle 6,000 after midnight | New day starts with fresh daily headroom and only 2,000 spendable wallet credits until settlement. The prior day settles 6,000 credits and the new day settles zero. The wallet ends at 4,000. |
| Limiter or ledger outage | Inject an unverified gRPC allow, gRPC timeout, or database failure during reservation | `503`, zero generation calls and zero committed holds. A gRPC suspension returns `403`. |
| Supplier stop | The platform has $0.001 of uncommitted budget and needs $0.001112 for this admission | The request fails before generation. Prior unresolved supplier exposure still counts against the cap. |
| Provider cache charges | Send long, eligible prompts in the pilot configuration and check the provider’s usage and cost records | Zero cache writes and Standard rates. A fake response with a cache write pauses the adapter and produces a no-charge receipt while the supplier cost stays recorded. |
| Concurrent client retry | Send the same key and body twice, then vary the output cap under that key | One generation attempt and one charge. The changed body returns `409`. Another workspace’s key cannot read the receipt. |
| Crash before dispatch | Stop the worker after committing a hold but before claiming dispatch | Recovery invalidates the abandoned claim and releases the hold once. The old worker cannot enter dispatch. |
| Crash after dispatch | Drop response after the fake provider accepts. Restart and retry the same key. | Zero additional dispatches. Status is `uncertain` until accounted for. If it times out, customer charge is zero and supplier exposure remains. Late usage updates supplier accounting only. |
| Duplicate confirmed payment | Deliver the same payment in two events, concurrently, after a pending redirect | One self-use order grant for 10M. A confirmed mismatch in charge amount or currency creates zero grants. |
| Out-of-order refund | Report a fully refunded payment before its older success event | Zero redeemable credits for the payment. Resending either event leaves the balances unchanged. |
| Catalog revision | Open checkout at $4.99 for 10M, then publish new price or quantity before confirmation | Existing checkout settles under its saved terms. A new checkout at a stale version must re-quote. |
| Gift race | Prefetch link, then submit two authenticated claims | Preview creates zero grants. Only one workspace claims the purchased quantity, once. |

## Discovery and approval

Use [the pilot offer above](#pilot-offer-and-pricing) for a 15-minute interview with each of five independent developers. Ask for a representative text workload and their current provider and spend range. Show the 1,000-input/200-output example and ask them to estimate its cost and explain the daily ceiling. Then show the result of 2,000 credits per request, or 5,000 requests from the proposed pack. Ask whether they would buy the $4.99 offer for their current project, where they would hesitate during checkout and whether they would buy a gift for a specific person. Show the $1 trial after recording the reaction to the main offer. End by asking if they want a pilot invitation. Keep interviews free.

Record a prospect alias, workload, typical usage, current alternative, offer preference, likely buyer and recipient, activation friction and permission to follow up. Capture objections in the prospect’s own words. Use the five interviews to choose one first use case and reaffirm or revise the pack. Check willingness to pay against the later pilot goal of three paid activations from five invitees. **0 of 5 interviews complete.**

### Draft interview invitation

> I’m testing a prepaid text API with a hard daily spending cap and a usage receipt for each request. Do you have 15 minutes to walk through one text feature you are building and tell me whether this would help? A redacted example is plenty. This is product feedback and there is no purchase involved.

### Draft provider inquiry

> We are building a text inference service for independent developers in [end-user market]. It exposes our own HTTPS JSON API for text input and bounded output. Our business pays for OpenAI usage in its own API project. Developers receive our workspace API key. Our project access, OpenAI keys and OpenAI credits stay with our business. End users buy a prepaid pack redeemable for text generation through our service. We meter this in our own weighted credits, limit spend by workspace and check acceptable use. A later gift would let a recipient claim a pack of our service in their own workspace. Please confirm whether the self-use offer and the gift offer are permitted under our agreement, whether either requires separate commercial authorization, and any end-user, use-case or geographic restrictions you would require for this launch.

OpenAI’s Services Agreement §2.2 addresses customer applications, §3.1 restricts resale or lease of account access, and §3.3 restricts third-party transactions involving provider API keys. The Service Credit Terms §6 address sales, transfers and gifts of OpenAI service credits. The inquiry seeks an answer about our specific hosted service under these terms. [OpenAI Services Agreement](https://openai.com/policies/services-agreement/) · [OpenAI Service Credit Terms](https://openai.com/policies/service-credit-terms/)

### Draft payment processor inquiry

> We plan to sell a one-time prepaid pack for our hosted text inference service from [selling entity and country] to [buyer market] using [checkout currency]. Pack credits are usable only on our service. We are evaluating a $4.99 pack and a $1 one-time trial. Our first version grants the pack to the buyer. A later version would let buyers purchase a one-time gift that the recipient claims into their own workspace. Can you confirm eligibility for both versions, supported settlement and fees at these prices, any minimum charge or restrictions on gifts and prepaid digital goods, and the procedures for refunds, disputes and payment holds?

| Open item | Evidence needed |
| --- | --- |
| Pilot market and seller | Founder chooses the selling entity and country, buyer market and checkout currency. Then verify supported geography, tax, invoicing, consumer terms and vouchers in that market. |
| Provider permission | Written answer covering the exact self-use offer. Confirm gift coverage before gifts go live. Draft prepared pending market details and authorization to send. |
| Payment acceptance | Processor’s eligibility answer and real fee terms. Check country, product, refunds, payout timing and chargeback procedures. Draft prepared pending market details, processor selection and authorization to send. |
| Buyer evidence | Five interview notes and offer decision. Prospects and outreach channel are pending. |
| Inference fit | Confirm model availability and acceptable output on target workloads, bound count and generation usage, validate tier and cost assumptions, and reconcile a small internal test project before paid launch. |

The Sprint 1 entry point is local work on authenticated `POST /v1/text`, the existing limiter and a fake provider. Start with successful usage, rate denial and unverified limiter response. Sprint 2 adds credit accounting and crash cases. Sprint 3 adds the sandbox catalog and checkout cases. Paid sales depend on the open commercial and provider decisions and the [paid launch checklist](TOKEN_API_BUSINESS_PLAN.md#paid-launch-checklist). Sprint 0 can run locally without AWS setup.
