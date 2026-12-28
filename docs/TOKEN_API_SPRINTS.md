# Prepaid AI API sprint plan

**Current stage.** The code of all seven sprints works in the sandbox. [What is left](#what-is-left) needs the founder. Sprint 6 adds the repeat-purchase bonus to the gift packs of Sprint 5 and the [staging stack and pilot runbook](TOKEN_API_PILOT_RUNBOOK.md) of Sprint 4. Every purchase flow uses a payment simulator and test credits, and gifts and the bonus are off by default. External processor sandbox verification, bounded live provider validation, the launch market, commercial approvals, evidence of gift demand and the day-30 usage of real buyers remain open. See the [business plan](TOKEN_API_BUSINESS_PLAN.md) and [Sprint 0 specification](TOKEN_API_SPRINT_0.md).

## Schedule and release stages

| Sprint | Effort | Cumulative | Demonstrable result |
| --- | ---: | ---: | --- |
| [0. Define the pilot](#sprint-0--define-the-pilot) | 2–3 days | 2–3 days | Pack, API and ledger decisions with discovery materials and open launch dependencies |
| [1. Connect the gateway](#sprint-1--connect-the-gateway) | 4–6 days | 6–9 days | An authenticated JSON request through the existing limiter to a fake upstream |
| [2. Build prepaid accounting](#sprint-2--build-prepaid-accounting) | 6–8 days | 12–17 days | A test-credit request reserves, generates and settles with exact wallet and daily limits |
| [3. Sell a pack in sandbox](#sprint-3--sell-a-pack-in-sandbox) | 5–7 days | 17–24 days | A sandbox payment unlocks a working API key and one purchased credit grant |
| [4. Launch the private self-use pilot](#sprint-4--launch-the-private-self-use-pilot) | 4–6 days | 21–30 days | A production rehearsal, then up to five paid packs once the launch gates pass |
| [5. Add gift packs](#sprint-5--add-gift-packs) | 4–6 days | 25–36 days | One payment funds one claim that a verified recipient redeems into their workspace |
| [6. Test the repeat-purchase bonus](#sprint-6--test-the-repeat-purchase-bonus) | 2–4 days | 27–40 days | Eligible repeat buyers receive one bonus and the pilot records its effect and cost |

Estimates are focused developer-days for one developer familiar with the repository. They cover one text model, a small storefront, one launch market and one payment processor. External approvals, customer recruiting and the 30-day observation period can extend calendar time. Sprint 1 can start its mock work while Sprint 0 commercial checks are open. Sprint 3 needs a processor sandbox or an emulator for early fulfillment work. Sprint 4 needs production hosting and the commercial decisions. Sprint 5 needs demand and gift-specific clearance to go live. Sprint 6 needs day-30 usage and enough budget for repeat sales. Gift engineering and promotion engineering share checkout and ledger code, but neither requires the other feature to be live.

### Product and system decisions

- **First offer.** Propose 10M weighted credits for $4.99 in the pilot model. Use one active pack version, with a one-time 500K/$1 trial available as a future catalog option. Test a 2M offer independently. With a repeatable 500K/$1 pack, 2M already costs $4.00. Existing orders retain their saved price, quantity, currency and credit tariff.
- **Credit rules.** An uncached input token costs 1 credit, a confirmed cached input token 0.1 and an output token 5, including any reasoning already counted as output. Store credits in integer tenths. Paid credits carry across UTC days. The proposed limit is 10M credits per workspace per day, in addition to its available pack balance. The customer sees both amounts.
- **Ownership.** FastAPI owns JSON requests, workspaces, keys, orders and receipts. The existing C++ gRPC service applies request-rate rules using Redis. PostgreSQL owns purchased credits, UTC holds, settlements, payment state and spend controls. The generation adapter holds the business’s upstream credential. A customer authenticates with a revocable gateway key. [Gateway example](../examples/gateway-python/gateway.py) · [gRPC contract](../proto/rate_limiter.proto) · [Existing control plane](../control/README.md)
- **Pilot architecture.** Use one region, one Standard text model, one bounded output and synchronous JSON. The first paid release sells self-use packs. Streaming, OpenAI SDK compatibility, multiple models, public signup and larger sales volumes each need a separate scope decision.

## Sprint 0 — define the pilot

**Goal.** Choose an offer that a buyer can understand and a gateway can enforce. Identify the external decisions while development can still proceed locally.

1. **Validate the purchase.** Interview five developers with a real text task. Record current spend, workload, willingness to pay $4.99, need for a hard cap and interest in gifts. Ask them to explain the difference between raw tokens and weighted credits after seeing a sample. Record trial-pack feedback separately from reactions to the main offer.
2. **Select the selling market.** Record the selling entity, buyer geography, checkout and settlement currencies, proposed terms and refund handling. Get an answer on eligibility and fees for prepaid inference and one-time gifts. Keep the processor choice open until those details are known.
3. **Confirm the upstream arrangement.** Use the inquiry in the Sprint 0 specification to describe the operator-funded JSON gateway, customer keys, per-workspace controls and gift flow. Record the response and any conditions for each offer before enabling it.
4. **Review the contract.** Agree on tariff, request shape, model limits, preflight and dispatch states, UTC accounting and payment identity. Review the 9.99M example, simultaneous reservations, duplicate payment, catalog change and ambiguous upstream cases. Decide who reviews exceptions and customer releases in the pilot.
5. **Run the contract locally.** Load catalog experiments from a file and verify weighted-credit fixtures before wiring them into a live ledger. Use the sandbox to demonstrate the 9.99M example, exact fit, cache weighting and changing price and quantity independently. The previews calculate against supplied balances so the cap and credit arithmetic can be checked without external dependencies.

**Exit evidence.** A reviewed offer and contract, five interview notes or a dated record of outstanding interviews, the launch decision register, and a written list of cases for the implementation sprints. Start Sprint 1 from the draft values where decisions are reversible. Record incomplete commercial validation as pending. [Sprint 0 specification, test cases and outreach drafts](TOKEN_API_SPRINT_0.md)

## Sprint 1 — connect the gateway

**Goal.** A developer with a seeded workspace key can make a JSON call through the existing limiter and receive a response from a local fake model.

1. **Extend the FastAPI entry point.** Add `POST /v1/text` to the prepaid API and keep fixture previews local. Validate body size, permitted fields, input text, output bounds and idempotency header according to the Sprint 0 contract. Add a server-generated request ID and deterministic error bodies.
2. **Seed workspace keys.** Use the existing digest lookup pattern for own-service keys. Provision local workspaces, issue a high-entropy key once, and exercise revoke and replacement. Test one workspace with two keys and a second workspace with its own independent limits. Add the account UI in Sprint 3.
3. **Call the limiter.** Select the traffic rule server-side and use the authenticated workspace ID for `Check`, with `cost=1` and a deadline. Proceed only on a verified allow. Map traffic exhaustion, suspension, unverified allowance and transport failure to the documented HTTP responses. Protect the fake adapter with a bounded in-flight limit and add request outcomes and timing without logging bearer keys or customer text.
4. **Build the fake provider and smoke flow.** Implement configurable count and generate responses, usage details, call counters, delay, definite failure and an ambiguous response after acceptance. Provide a copyable curl request, seeded-key setup and a normal success receipt with mock usage. Make the local demo runnable without a model credential.

| Acceptance case | Expected result |
| --- | --- |
| Valid key, text and verified `Check` | One mock generation and an HTTP 200 receipt |
| Unknown or revoked key, bad body or oversized request | Rejection before generation |
| Replacement key and separate workspace | Replacement preserves identity. A second workspace has independent rate enforcement and any workspace-owned reads stay scoped. |
| Rate denial, suspension, unverified allow or gRPC timeout | Documented HTTP status and zero generation calls |

**Exit evidence.** A fresh checkout can run the seeded demo. Gateway tests cover request validation, key scope and status mapping against scripted outcomes. An integration smoke verifies the actual gRPC call with the local limiter and Redis. Exercise the relevant repository tests where reused code changes. [Development commands](../.agents/PROJECT_GUIDE.md#build-and-verify) · [Gateway tests](../control/tests/test_gateway.py)

**Implementation.** The local operator provisions and revokes gateway keys in SQLite. Each text request uses the workspace implied by the key for traffic control. A single process holds bounded receipt and idempotency state and returns estimates from the fake model. The OpenAPI page and curl walkthrough exercise the same endpoints. Sprint 2 replaces that in-memory state with durable accounting. [Run the gateway](../control/README.md#try-the-gateway) · [Sprint 1 tests](../control/tests/test_token_gateway.py)

**Verified locally.** A Uvicorn gateway called the C++ limiter in merchant mode with a disposable Redis Cluster. The run exercised successful generation, receipt replay, a burst refusal, separate workspace buckets, key replacement with the original workspace bucket, receipt isolation and a refusal after Redis stopped.

## Sprint 2 — build prepaid accounting

**Goal.** A manually funded test workspace can complete an exact prepaid request. Concurrent requests, retries and failures preserve both credit limits and the supplier budget.

1. **Create the durable ledger.** Add PostgreSQL migrations for workspaces and key records as needed, credit grants and allocations, workspace UTC days, request and attempt records, immutable accounting events and supplier cost. Add a test-credit grant operation with a unique reference and expose authenticated balance, usage and request status. Reconcile projections against the event journal.
2. **Meter, hold and dispatch.** Count the normalized input. Budget it as uncached and include the maximum output at 5 credits per token. Atomically reserve wallet, daily limit and supplier exposure under consistent locking. Save the request’s tariff, model, instructions version and UTC day. Dispatch only after a durable state change. Settle with authoritative usage, release unused holds and save the receipt before returning success.
3. **Handle retries and partial failures.** Bind idempotency to workspace, key and validated body. Allow a fresh preflight for a retryable pre-dispatch rejection. Once dispatch is possible, a retry reads the existing request. Recover stale reservations, capture provider request IDs when available and account for uncertain supplier cost. Exercise the proposed 24-hour customer reconciliation window. Preserve supplier exposure after any customer hold release.
4. **Validate the real model adapter.** Start with the fake. When a bounded internal project is available, check access, model quality, count-versus-billed alignment, visible and reasoning output, tier, price and any count endpoint fees. Explicitly use the Standard tier, bounded output, no cache breakpoints and `store=false`. Verify zero billable cache writes and reconcile the observed cost. If the provider adapter check is still pending, keep the fake available for sandbox work and keep paid generation gated.

| Acceptance case | Expected result |
| --- | --- |
| 9.99M spent out of 10M, 200K-credit hold requested | 10K daily credits available and zero generation calls |
| 6,000 input tokens and 1,024 output cap with 10K daily headroom | Hold would be 11,120 credits. Return `429` and suggest 800 output tokens when wallet headroom permits. |
| 1,000 input tokens, 500 maximum output, 250 actual output | Hold 3,500 credits, charge 2,250 and release 1,250 without a cache hit |
| Two 8,000-credit reservations with 10,000 available | Only one succeeds. Run separately against wallet, daily and platform-budget headroom. |
| Hold crosses midnight | Original UTC day takes the charge. The hold still reduces wallet balance after midnight until settlement. |
| Same key and body, changed body, crash during dispatch | At most one dispatch and one charge per operation. Changed body returns `409`. Ambiguous usage remains in the reconciliation queue. |
| PostgreSQL or token count unavailable, or reported usage exceeds the bound | Stop generation when preflight fails. After a bound violation, stop the adapter, preserve supplier exposure and issue the documented no-charge receipt. |

**Exit evidence.** Run PostgreSQL integration tests with concurrent sessions and the fake model’s generation counter. Replay duplicates and restart around reservation, dispatch and settlement. Compare the event journal, balances, daily rows and supplier records. A real test-project cost report is required before Sprint 4 paid use. [Sprint 0 accounting cases](TOKEN_API_SPRINT_0.md#acceptance-cases)

**Implementation.** PostgreSQL persists idempotency, usage receipts, per-grant allocations, day
limits and supplier holds. Recovery fences old workers before dispatch and preserves supplier
exposure after an ambiguous submission. The operator can grant test credits, audit the projections,
and pause generation. The Responses adapter is covered offline. Actual model access, count billing
and invoice reconciliation still need a bounded provider project. [Run the ledger](../control/README.md#run-the-prepaid-ledger) · [PostgreSQL tests](../control/tests/test_token_prepaid.py)

**Verified locally.** The Uvicorn gateway with the C++ limiter, Redis and PostgreSQL rejected an
empty wallet, settled a funded request, replayed it after a gateway restart, rejected another request
when the limiter stopped, and produced a clean journal audit.

## Sprint 3 — sell a pack in sandbox

**Goal.** A buyer can sign in, pay for a self-use pack in a hosted test checkout, see the confirmed balance and use it through JSON.

1. **Publish the pack catalog.** Add versioned entries with stable package ID, credit quantity, amount in minor units, currency, tariff, publication status and purchase limit. Build an operator command or configuration workflow to publish and retire versions. Give the storefront and pricing API the same published source. Support the proposed 10M/$4.99 and optional 500K/$1 or 2M variants without gateway code changes.
2. **Snapshot and open checkout.** Create the order from the server’s current version inside a transaction. Save price, currency, quantity, tariff, buyer workspace and checkout type. Prevent duplicate checkout sessions on client retries using the order reference. Handle a stale offer with a replacement quote. Enforce the pilot purchase limit using paid orders and active checkout slots. Keep terms frozen for checkouts already issued.
3. **Verify payment and fulfill.** Verify event authenticity, fetch authoritative payment state as needed, and match the order, captured amount and currency. Commit payment confirmation and one credit grant atomically with unique constraints on payment and order. Make delayed checkout visibly pending. Record mismatch, refund and dispute events, and reconcile event ordering so an older success cannot revive a refunded order. Handle money received after order closure through reconciliation and refund review.
4. **Complete the activation path.** Add verified sign-in, workspace access, checkout confirmation, receipt, wallet and daily balances, key create and revoke, request history and copyable JSON. Show charges and status without exposing prompt text. Add a basic operator view or export for pending payments, credited orders, refunds, and exceptions.

| Acceptance case | Expected result |
| --- | --- |
| Successful sandbox purchase | One matching order and grant; buyer creates a key and spends against the new balance |
| Pending link or delayed payment | Status stays pending until verified success |
| Repeated, concurrent or out-of-order events | At most one grant for a payment; old success cannot override a refund |
| Price changes during checkout | Saved $4.99/10M terms still settle that order. New checkouts read the new version. Stale selections require confirmation. |
| Amount or currency mismatch, failed checkout, refund or dispute | Exceptions are visible to the operator. Unspent credit reversals and freezes follow the purchase terms and preserve settled usage. |
| User views another workspace’s order or key, or one workspace pays twice during the initial pilot | Cross-workspace access is denied. The duplicate checkout does not create a second initial pack. |

**Exit evidence.** Record one complete purchase-to-usage demo in the sandbox. Exercise the actual processor test webhook once the processor is selected, with replay and reconciliation fixtures saved locally. Reconcile payment ID, saved order, wallet grant and receipt without manual customer-facing balance edits. [Business plan checkout flow](TOKEN_API_BUSINESS_PLAN.md#buy-for-myself)

**Implementation.** The local storefront uses operator-issued workspace credentials and a separate
inference key. PostgreSQL stores immutable pack versions, checkout snapshots and payment notices.
The signed simulator flow grants credits once. Disputes freeze unused credits, and refunds reverse
unused units while preserving settled usage. [Run the storefront](../control/README.md#run-the-sandbox-storefront) · [Checkout tests](../control/tests/test_token_checkout.py)

**Verified locally.** A Chrome session signed in, completed hosted simulator checkout, saw the
wallet grant, created a key and made a charged JSON request. It then showed the usage receipt.
The operator audit matched that order and charge, and the storefront fit a 390-pixel viewport.

## Sprint 4 — launch the private self-use pilot

**Goal.** Operate and reconcile up to five paid packs, with a bounded supplier budget, visible customer balances and a tested stop for new sales and generation.

1. **Choose and deploy one environment.** Use one public HTTPS application and private limiter, Redis and persistent PostgreSQL services. Evaluate a simple managed deployment and AWS against actual cost, restore process and operating effort. Provision the chosen environment here. Sprints 0–3 can use local containers and sandbox credentials. Create separate staging and production projects and credentials, configure backups and restore access, and test health, readiness, timeouts and graceful shutdown.
2. **Rehearse the operating controls.** Verify a staged purchase, JSON call, settlement, receipt and refund. Restore a backup in an isolated environment, compare ledger, payment and supplier records, and rehearse reconciling payments after the recovery point before reopening. Pause new checkout and generation independently. Continue reconciling authorized in-flight work and verified payments while sales are paused.
3. **Configure commercial terms and limits.** Record the written provider answer, processor acceptance, supported launch geography, terms, support contact, privacy and retention disclosures, refund process and actual fees. Set the five-pack limit, per-workspace daily cap, provider rate limits, alerts and aggregate supplier envelope. Track settled cost, active reservations and unresolved exposure within the proposed $20 inference budget. Check that unspent sold credits fit the remaining funding assumptions before accepting another order.
4. **Invite buyers and operate daily.** Invite the first buyer, confirm payment-to-first-call works, then bring in the rest of the five-person group. Review orders, entitlements, wallet totals, supplier usage, uncertain requests, refunds, chargebacks and support daily. Track alerts for checkout-to-grant delay, failed or unverified limiter decisions, provider errors, pending reconciliations, budget headroom and backup failures. Measure end-to-end latency with and without generation and report the measured environment and sample counts.

| Release check | Evidence |
| --- | --- |
| Payments and provider approval | Approved self-use flow for the selected market, with customer terms and support process |
| Restore and reconcile | Isolated restoration, payment and supplier comparison, and a documented reopen decision |
| Operational stops | Sales pause blocks new checkout while existing payments still reconcile. Generation pause blocks new submissions while existing receipts remain available. |
| Guardrails | Near-limit race, low supplier budget, dependency outage, provider timeout and duplicate payment exercised in staging |
| First paid activation | Matching payment, grant, first request receipt and supplier usage record |

**Pilot review.** Track invited → paid → first successful JSON call → second week or repeat purchase. Target at least **three paid activations from five invitations**, **two second-week users or repeat buyers**, **zero ledger mismatches**, and **at least 30% contribution at full redemption** using observed fees and a reasonable stress case. Include time to first call, checkout-to-grant latency, support time, actual input and output mix, refunds and cost per pack. Treat five buyers as qualitative evidence. Continue at the same size, adjust the offer, or pause based on the recorded results. [Paid launch checklist](TOKEN_API_BUSINESS_PLAN.md#paid-launch-checklist)

**Implementation.** The staging stack exposes verified localhost HTTPS, with PostgreSQL, Redis
and the limiter on private networks. Sales and generation can be paused independently. The
checkout admission check includes unspent entitlements, open orders and supplier exposure.
The recovery rehearsal tests payment reconciliation after a database snapshot. [Staging and recovery runbook](TOKEN_API_PILOT_RUNBOOK.md)

## Sprint 5 — add gift packs

**Goal.** A buyer can pay for a one-time gift. Its recipient can redeem the purchased credits into a verified workspace and make an API call.

1. **Offer a gift checkout.** Reuse the order snapshot and hosted checkout. Show the included credits, compatible model, claim terms and refund process. A successful gift payment creates one claimable entitlement. Issuance, delivery retry and order lookup share the same gift record.
2. **Implement claim and recipient activation.** Generate a high-entropy claim secret, store its digest, and keep it out of logs and analytics. Offer a claim link or code to the buyer. Link visits show the claim screen. An authenticated explicit redemption locks the gift, marks it claimed and grants the credits in the recipient workspace in one transaction. Show the buyer paid/claimable/claimed/refunded status and keep the recipient’s usage private.
3. **Support refund and dispute paths.** On a pre-claim refund, revoke the claim. After redemption, locate the specific funded grant and reconcile its unspent credits, active holds and settled usage. Prevent claim and refund from both succeeding against the same entitlement. Audit support interventions and make any reissued claim invalidate the prior code.
4. **Validate demand and rollout.** Review gift feedback from the interviews and pilot. Confirm provider, processor and local terms cover the recipient flow before enabling live sales. Include gift orders and unredeemed obligations within the approved pilot funding. Track gift checkout, claim, first request, support and refund events.

| Acceptance case | Expected result |
| --- | --- |
| Duplicate gift-payment events | One paid order and one claimable entitlement |
| Link preview or unauthenticated visit | Zero recipient grants |
| Two verified recipients claim simultaneously | One claim and one recipient grant for the saved pack quantity |
| Catalog changes before redemption | Recipient receives the original purchased quantity and tariff |
| Refund races with claim, or recipient has already spent part of the grant | One consistent terminal state and an auditable record of credit reversal, used credits and remaining exposure |
| Claim link is reissued or the buyer views gift status | Old code is invalid. Buyer sees claim state and their own receipt. |

**Exit evidence.** Reconcile one sandbox gift payment through a recipient API request, then demonstrate the two claim races and refund paths. Record gift-specific approval, demand and budget before turning on the live option.

**Implementation.** A paid gift order is itself the claimable entitlement, so a duplicate payment
event cannot create a second one. The buyer creates and replaces the claim link, and the ledger keeps
only its digest. A claim, a refund and a dispute take the same lock, and the claim sets the recipient
and the credit grant in one transaction. The buyer's order view leaves out the recipient and their usage.
Gift checkout has its own operator switch. Self-use and gift purchases have separate workspace limits
and share the five pilot slots, and unclaimed gifts count against the supplier funding.
[Sell and claim a gift](../control/README.md#sell-and-claim-a-gift) · [Gift tests](../control/tests/test_token_checkout.py)

**Verified locally on December 27, 2026.** The HTTPS staging rehearsal sold one gift, cancelled its
first link, claimed the replacement and charged the recipient's first request, with clean ledger and
checkout audits before and after a backup restore. The PostgreSQL tests cover the two-recipient race, a
refund racing a claim, refunds and disputes on both sides of the claim, reissued codes and a catalog
change. Removing each safeguard in turn made the matching test fail. Chrome completed the purchase and,
at 390 pixels, the claim. The claim code did not appear in a request URL or in the server logs.

**Still open.** Provider, processor and local approval for gifts, the interview evidence of demand, and
the gift budget. Keep `disable-gifts` in force for live sales until they are recorded.

## Sprint 6 — test the repeat-purchase bonus

**Goal.** Learn whether a small bonus drives a useful second purchase while preserving paid balances and contribution.

1. **Review usage at day 30.** Identify who activated, who still has plenty of credit and who is running low. Help customers find their balance and use cases. Use the pilot baseline to decide whether low remaining balance is the right trigger. Keep paid credits available under the published terms.
2. **Offer and grant once.** Propose 500K bonus credits on the next qualifying $4.99 self-use order for a workspace with at least one successful call and at most 2M remaining credits, including zero. For the proposed rule, count active holds as part of remaining ownership so a temporary hold cannot create eligibility. Record eligibility when issuing the checkout quote, snapshot the offer on the order and use a unique workspace-plus-campaign claim to protect against concurrent checkouts and webhook replay.
3. **Reconcile promotions.** Grant paid and bonus credits as separate journal entries in the same payment transaction. Keep the bonus associated with the paid order and workspace. A qualifying refund reverses available bonus under the disclosed terms. Account for any used bonus, support adjustments and unresolved supplier exposure. Track bonus liability and spend inside the funded pilot budget.
4. **Measure the result.** Log eligibility, offer shown, checkout started, paid repeat order, claimed bonus, redemption and support time. At the existing tariff the 500K bonus has about $0.05 of metered inference cost at full use. Recompute contribution with observed fees and service cost. Compare with the self-use baseline and use a comparison group once volume allows. Decide whether to retain the bonus, test a price discount or improve activation.

| Acceptance case | Expected result |
| --- | --- |
| Customer has zero, exactly 2M, or more than 2M remaining | First two qualify with a prior successful request and a qualifying purchase. More than 2M does not qualify. |
| Workspace has no successful request, or a temporary hold lowers availability | No eligibility from either condition |
| Two qualifying orders race or a webhook replays | Exactly one workspace bonus per campaign, with paid credits independently granted for valid paid orders |
| Qualifying order is refunded before or after partial use | Available bonus is reversed per terms and any used value is recorded |
| Promo is disabled | New orders exclude the offer. Existing eligible checkouts honor their saved terms until expiry. |

**Exit evidence.** A reproducible eligibility report, checkout and refund tests, and a short pilot review with incremental repeat orders, contribution and support cost. With five buyers, record the observed behavior and avoid claiming a statistical lift. [Repeat-purchase offer and economics](TOKEN_API_BUSINESS_PLAN.md#offer-a-bonus-on-the-next-purchase)

**Implementation.** A campaign's terms are saved once and never change. The checkout applies one rule, which
the operator's report also uses, and saves the bonus and the credits left at that moment on the order. Payment
creates the paid grant and the bonus grant in the same transaction, with separate journal entries. A second
bonus for the same workspace and campaign cannot be inserted, because its grant reference is unique. Refunds
and disputes act on both grants. The bonus counts against the supplier funding from the checkout on. The offer
has its own operator switch, and `set-sales-limits` opens second purchases, which the pilot limits block.
[Offer a bonus](../control/README.md#offer-a-bonus-on-the-next-purchase) ·
[Day-30 review](TOKEN_API_PILOT_RUNBOOK.md#day-30-review-of-repeat-purchases) ·
[Bonus tests](../control/tests/test_token_checkout.py)

**Verified locally on December 28, 2026.** The HTTPS staging rehearsal sold one bonus pack to a workspace that
had made a successful request, kept the bonus on its open checkout after the offer was stopped, and matched the
report and both audits before and after a backup restore. The PostgreSQL tests cover the balance limits, holds
and disputes, three racing checkouts with repeated payment notices, refunds before and after partial use, the
funding limit and a second run of the migration. Removing each of 16 safeguards in turn made a test fail. Chrome
completed the purchase, with the checkout page also checked at 390 pixels.

**Still open.** Everything that needs real buyers: their usage at day 30, whether 2M credits is the right
trigger, the observed fees and support time, and the comparison of repeat orders. Keep the campaign off for
live sales until that review is done.

## What is left

A check of every step above against the code on December 28, 2026 found these missing parts, now built and tested:

| Sprint | Part |
| --- | --- |
| 2 | A bounded check against the real model, and a gateway setting to use it. The setting is off, and the gateway refuses it together with simulated payments. |
| 2 | The adapter turns reasoning off. Reasoning is billed as output and could use up a small output cap before any text appears. |
| 3 | The buyer's own daily limit, credit calculator, first steps, low-balance notice with a top-up link, model and token limits before purchase, and support contact |
| 3, 4 | Monthly CSV export of usage for the buyer, and of usage and orders for the operator |
| 4 | An `alerts` command for the cases in Sprint 4 step 4, with the first step for each in the [runbook](TOKEN_API_PILOT_RUNBOOK.md#alerts) |
| 4 | Refused requests are deleted after one day |
| 4 | A test that closes the connection during generation and finds one charge and no open hold |

The 81 token API tests pass on PostgreSQL. In 22 of 23 trials, removing one new safeguard made a test fail. The
other trial removed a duplicate check of the month, which was then deleted. The HTTPS staging rehearsal covers the
daily limit, both exports and the alerts, and passed. Chrome passed 23 checks of the new storefront parts, with the
page width also checked at 390 pixels. No request has been sent to the real model.

**The remaining work needs a decision, an account or money from the founder:**

1. Interview five possible buyers. None is done. The script and the invitation are in [Sprint 0](TOKEN_API_SPRINT_0.md#discovery-and-approval).
2. Choose the selling entity, country, currency and terms, and a support contact.
3. Send the [drafted inquiry](TOKEN_API_SPRINT_0.md#draft-provider-inquiry) to OpenAI and keep its written answer. A refusal stops the hosted offer.
4. Choose a payment company and open a test account. Its checkout and notices then replace the simulator, which is
   new code that depends on the choice.
5. Create an OpenAI test project with a hard spend limit and run the
   [real model check](../control/README.md#check-the-real-model).
6. Choose the production host and domain. The current stack runs on localhost only.
7. Invite five buyers, then review the results before gifts and the bonus go live.

## Critical dependencies and handoff

| Dependency | Owner and timing | Work that can proceed while open |
| --- | --- | --- |
| Buyer market, selling entity and currency | Founder in Sprint 0 | Mock API, test ledger and catalog with proposed amounts |
| Provider permission, model access and bounded cost | Founder for permission and developer for metering by Sprint 4 | Mock inference and fake-model sandbox checkout |
| Processor eligibility, terms and operating fees | Founder and developer before paid launch | Payment event emulator and local checkout fixtures, then verified sandbox |
| Reliable ledger, refund replay and backup recovery | Developer before paid launch | Internal testing with nonmonetary credits |
| Gift demand and permission | Founder before enabling live gifts | Sandbox claim implementation when prioritized |
| Day-30 evidence and repeat-sales budget | Founder before activating the bonus | Rules, fixtures and draft offer in sandbox |

Use each sprint’s exit evidence as the handoff to the next. For the immediate build, the first runnable slice is seeded key → JSON validation → verified gRPC allow → fake generation → usage receipt. The first commercial handoff is a sandbox order that publishes one pack grant, settles one request and refuses a request above the customer’s remaining limit.
