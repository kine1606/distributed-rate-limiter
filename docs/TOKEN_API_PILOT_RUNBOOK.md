# Token API staging and private pilot runbook

The Sprint 4 staging stack runs the simulated storefront and prepaid ledger behind an HTTPS
endpoint on localhost. It uses the C++ limiter, a local Redis Cluster, and persistent PostgreSQL.
Production hosting and paid activation are pending the commercial and provider checks below.

## Start staging

Use Docker Compose and generate independent sandbox secrets. Keep the environment file outside
the repository. Give each staging environment its own Compose project, volumes and secrets.

```bash
pilot_env="$(mktemp)"
python3 - "$pilot_env" <<'PY'
from pathlib import Path
import secrets, sys
path = Path(sys.argv[1])
path.write_text("".join(f"{key}={secrets.token_hex(32)}\n" for key in (
    "TOKEN_PILOT_DB_PASSWORD", "TOKEN_PILOT_FINGERPRINT_KEY", "TOKEN_PILOT_CHECKOUT_SECRET",
)))
path.chmod(0o600)
PY

pilot() { docker compose --env-file "$pilot_env" -p token-pilot -f docker/docker-compose.token-pilot.yml "$@"; }
pilot build
pilot up -d
pilot exec -T gateway python -m rltoken.ledger_cli publish-catalog
pilot exec -T gateway python -m rltoken.keys --db /var/lib/token-api/keys.db issue-signin alice
```

The gateway starts after schema migration and the limiter starts after Redis has all slots.
Caddy starts once the gateway passes PostgreSQL and gRPC readiness. Its port is published on
loopback. The gateway, limiter, Redis and PostgreSQL have no published ports. Use the same
environment file when restarting or restoring the deployment to preserve fingerprint identity
and session settings. Caddy limits request bodies to 64 KiB. The app applies a 4 KiB limit and
a read deadline to checkout forms and payment notices. [Compose dependency conditions](https://docs.docker.com/compose/how-tos/startup-order/) · [Caddy request limits](https://caddyserver.com/docs/caddyfile/directives/request_body)

```bash
stage_ca="$(mktemp)"
pilot exec -T proxy cat /data/caddy/pki/authorities/local/root.crt > "$stage_ca"
curl --cacert "$stage_ca" -fsS https://localhost:8443/readyz
```

Set `TOKEN_PILOT_HTTPS_PORT` in the environment file to use a different port. Open
`https://localhost:8443/shop` from a test browser that trusts this staging CA. The isolated
stage uses a test model, simulated checkout and a local CA. Set `TOKEN_PILOT_SUPPORT_CONTACT` in the
environment file to show a contact for help, refunds and abuse reports. The production certificate and DNS
depend on the deployed hostname. [Caddy internal TLS](https://caddyserver.com/docs/caddyfile/directives/tls)

## Rehearse and operate

Run the rehearsal on a fresh disposable Compose project made from the steps above. Use a different
project and port if you already use this stack for other testing. The rehearsal publishes the sample
catalog, creates test workspaces and exercises the stack through verified HTTPS. It restores its
backup into a separate temporary database.

```bash
control/.venv/bin/python scripts/token_pilot_rehearsal.py --project token-pilot --env-file "$pilot_env"
```

| Operator action | Command for the gateway container |
| --- | --- |
| Pause or resume new checkout | `python -m rltoken.ledger_cli pause-sales` or `resume-sales` |
| Pause or resume new generation | `python -m rltoken.ledger_cli pause` or `resume` |
| Inspect capacity, sales state, queued notices and unresolved supplier requests | `python -m rltoken.ledger_cli pilot-report` |
| Start or stop selling gifts | `python -m rltoken.ledger_cli enable-gifts` or `disable-gifts`. Gifts are off by default. |
| Cancel an unclaimed gift link | `python -m rltoken.ledger_cli revoke-gift-code <order-id>` |
| Change the sale slots and the packs per workspace | `python -m rltoken.ledger_cli set-sales-limits <slots> <per-workspace>` |
| Start or stop the repeat-purchase bonus | `python -m rltoken.ledger_cli start-bonus <campaign>` or `stop-bonus`. Off by default. |
| See who qualifies for a bonus and what it cost | `python -m rltoken.ledger_cli bonus-report <campaign>` |
| List open alerts | `python -m rltoken.ledger_cli alerts` |
| Export a month's usage or orders as CSV | `python -m rltoken.ledger_cli export usage 2026-12` or `export orders 2026-12` |
| Match ledger projections and open supplier holds | `python -m rltoken.ledger_cli audit` |
| Match payment state, saved offers and credit grants | `python -m rltoken.ledger_cli audit-checkouts` |
| Find a notice or request that cannot be processed | Look for `could not be applied` or `could not be recovered` in the gateway log. It stays queued and does not hold up the others. |
| Recover or replay outstanding work | `python -m rltoken.ledger_cli recover` and `replay-checkouts` |

Use `pilot exec -T gateway` before these commands. A sales pause allows retries to retrieve
existing orders, and prior checkouts can still settle. A generation pause blocks new dispatch
while the API continues to serve receipts and reconcile prior work. The default pilot caps are
five sale slots, one self-use sale and one gift per workspace, and a $20 supplier budget. The
admission check includes settled supplier cost, supplier holds, unspent grants and bonuses, unclaimed
gifts, and pending and open orders.
Changing the budget after a checkout opens does not change its agreed terms.

`/livez` checks the gateway process. `/readyz` checks PostgreSQL and the limiter’s strict Redis
probe. Controlled sales and generation pauses keep readiness available. The pilot report captures
outbox age, supplier exposure and sales headroom. Inspect readiness and failure reason logs,
checkout-to-grant delays, pending refunds and backup job results during each pilot review.
The staging latency sample measures same-host HTTPS requests with simulated inference.

### Alerts

Run `alerts` every few minutes from the host's scheduler and send its output to the operator when it exits
with a status other than 0. A command that cannot reach the ledger also fails, so an outage is reported too.
Check the age of the last backup in the same job. Set `BACKUPS` to the folder that holds them:

```bash
pilot exec -T gateway python -m rltoken.ledger_cli alerts
find "$BACKUPS" -name '*.dump' -mmin -1560 | grep -q . || echo "no ledger backup in the last 26 hours"
```

| Alert | Meaning | First step |
| --- | --- | --- |
| `payment_not_credited` | A payment notice has waited and its order is more than five minutes old | `replay-checkouts`, then the gateway log |
| `payment_needs_review` | A payment does not match its order, or came after the order closed | `audit-checkouts`, then refund or correct it |
| `limiter_failures` | The limiter gave no verified answer in the last 15 minutes | `/readyz`, then the limiter and Redis |
| `provider_errors` | Three or more failed or unclear model calls in the last 15 minutes | The provider's status page. `pause` if it goes on. |
| `supplier_cost_unreconciled` | A model call ended without a confirmed cost | `audit` lists it. Then `reconcile-supplier`. |
| `supplier_budget_low` | Less than 20% of the supplier budget is left | `pause-sales`, then review the budget |
| `generation_paused` | Generation is stopped, by the operator or after unexpected usage | Find the reason before `resume` |
| `ledger_mismatch`, `checkout_mismatch` | An audit found totals that differ | `pause` and `pause-sales`, then `audit` or `audit-checkouts` |

The request checks read the latest 1,000 requests.

### Staging rehearsal on December 23, 2026

The local Docker run verified HTTPS, the sales and generation stops, the funded-pack check,
payment replay, a refund, and clean PostgreSQL and key-store restoration in isolation. A
simulated payment captured after the snapshot produced one grant on replay, and the restore
retained both pause switches. Stopping the limiter, Redis and PostgreSQL independently dropped
readiness and left liveness available. Readiness recovered after each restart and the journal
audit remained clean.

| HTTPS operation | Requests | Median | Maximum |
| --- | ---: | ---: | ---: |
| Read pricing | 8 | 11.07 ms | 12.33 ms |
| Settle simulated text inference | 8 | 66.49 ms | 74.70 ms |

These are local staging samples. Collect provider latency and cost in the bounded production-like
test project before inviting buyers.

### Sprint 1–4 verification

| Sprint | Evidence from the combined verification |
| --- | --- |
| 1. Gateway | The full release suite passed all 345 checks using disposable Redis services. The browser verified workspace sign-in, API-key issuance and immediate refusal after revocation. |
| 2. Prepaid ledger | A seeded run attempted 150 requests across ten workspaces at concurrency eight. The independent credit totals matched each wallet and supplier spend. A separate gateway was killed after durable dispatch. Its replacement reused the same receipt, reached the uncertain state at lease expiry, and preserved the supplier hold through a no-charge customer release. |
| 3. Checkout | Chrome exercised a delayed purchase through confirmation, wallet credit, first charge, usage receipt and sign-out. The checkout audit matched the provider, order snapshot and grant. A confirmed refund now closes a mismatched capture while keeping its review reason in the order history. |
| 4. Pilot operations | A fresh HTTPS rehearsal verified the body limit, funding gate, both pause switches, refund, restart of each dependency, and isolated backup recovery. The recovery retained the original settled receipt and accepted the original API key from the key-store backup. It replayed the later payment once and passed both audits. |

All 93 control-plane tests passed with the disposable PostgreSQL and Redis services available.
The supplier adapter coverage uses offline fixtures. Provider billing, the external hosted payment
test and the launch-market decisions remain open.

### Review of Sprints 1–4 on December 27, 2026

A review before the gift work found and fixed these faults. Each has a regression test.

| Sprint | Fault | Now |
| --- | --- | --- |
| 2 | One request with inconsistent totals stopped recovery of expired requests for every workspace | It is logged and stays due, and the rest recover |
| 2 | A brief PostgreSQL lock timeout after generation discarded confirmed usage and left the supplier hold open | The settlement is retried |
| 2 | The Responses adapter treated provider rejections such as `429` as uncertain and held the credits for 24 hours | Definite rejections release the holds at once |
| 3 | One payment notice that could not be applied stopped replay for every order, and could stop the gateway from starting | It is logged and stays queued, and the rest are delivered |
| 3 | A late capture that was disputed first skipped the review and granted credits when the dispute was won | The order stays in review |
| 3 | An expired session left the storefront without a sign-in form | The form returns |

The 110 control-plane tests and the staging rehearsal passed after these changes and the gift work.
Rate-limited requests still write a ledger row before the limiter refuses them. The gateway deletes refused
requests after one day, at most 1,000 every five seconds. Add a check ahead of the ledger before opening
signup beyond invited workspaces.

## Day-30 review of repeat purchases

Do this before the bonus goes to real buyers.

1. Run `start-bonus <campaign>` and at once `stop-bonus`, with sales paused. This saves the terms without
   offering them. Then run `bonus-report`. For each workspace read `first_purchase_at`, `activated` and
   `remaining_tenths`. Help the ones that never made a successful request
   first. The ones with plenty left need a use for their credits. Only the ones running low can answer whether
   a bonus helps.
2. Check that 2M credits is the right trigger for these buyers, and that the supplier funding covers the packs
   you hope to sell plus 500,000 credits each.
3. Raise the sales limits, publish the repeatable pack version and start the campaign. Write down the support
   minutes for each buyer, because the ledger cannot know them.
4. At the end, run `bonus-report` again and work out the contribution of each kind of order.

| Contribution of one kind of paid order | Where the number comes from |
| --- | --- |
| Revenue | `revenue_minor` |
| minus inference | `inference_nanos` so far, and the unused credits at $0.10 per million as the most it can still cost |
| minus payment fees | the processor's payout report |
| minus support | the minutes written down, at your hourly cost |

At full use the bonus costs $0.05, so with the plan's assumptions a $4.99 pack leaves about $3.00 instead of
$3.05. With five buyers, record what happened and avoid calling it a lift. Keep the bonus, test a price
discount, or work on activation, depending on what the low-balance buyers did.

## Backup and reopen

1. Pause new sales and generation. Review outstanding requests and payment notices. Preserve both
   pause flags in the snapshot and keep the source available for reconciliation.
2. Archive the PostgreSQL ledger and a SQLite online backup of the workspace key database under
   restricted access. Preserve the existing fingerprint, checkout and database secrets separately.
   Restore only trusted archives into an empty isolated database. [PostgreSQL dump](https://www.postgresql.org/docs/16/app-pgdump.html) · [PostgreSQL restore](https://www.postgresql.org/docs/16/app-pgrestore.html)
3. In the restored environment, keep both pauses active and run both `audit` and `audit-checkouts`.
   Compare the journal, provider spend, pending requests and review orders. Bring in the latest
   authoritative processor records for payments
   after the recovery point. Replay their notices against saved orders and verify every grant
   occurs once. The rehearsal supplies a captured simulator record for this step.
4. Review account key changes and revocations since backup. Reconcile upstream bills and any
   lost response with an open hold. Confirm that the restored payment records, supplier spend and
   customer obligations match before resuming either switch. Record the backup time and the
   reconciliation evidence.

## Paid launch decision

| Open requirement | Evidence to record |
| --- | --- |
| Market and merchant | Selling entity, buyer geography, currency, terms, privacy disclosure and support contact |
| Payment processor | Written product eligibility, hosted test checkout, verified callbacks, refund and dispute workflow, and observed fees |
| Model provider | Written clearance for the prepaid service, a bounded internal project, and reconciled count, generation and cache charges. `rltoken.provider_check` runs the [first bounded check](../control/README.md#check-the-real-model). |
| Production environment | One region, a budget and restore objective, production DNS and certificate, private database and cache, separate secrets and a completed restore drill |
| First buyer | Matching confirmed payment, credit grant, first receipt and provider usage record |

The Compose profile is the staging reference. Compare production managed hosting and AWS once
the selling region and restore objective are chosen. Price the gateway, database backup and
recovery, and private cache in that region. The AWS kit in this repository serves the thesis
benchmarks. Keep the five-buyer invitation plan gated on the evidence above and review activation,
usage, contribution and support load before expanding. [Paid launch checklist](TOKEN_API_BUSINESS_PLAN.md#paid-launch-checklist)
