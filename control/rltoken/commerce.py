"""Transactional sandbox checkout, payment notices and workspace sessions."""

from datetime import timedelta
import json
import logging
import re
import secrets
from uuid import uuid4

import psycopg

from rlcontrol import webhooks
from rlcontrol.store import sha256_hex

from .catalog import Catalog
from .ledger import NANOS_PER_TENTH


LOGGER = logging.getLogger("uvicorn.error.rltoken")
CHECKOUT_TTL = timedelta(minutes=30)
SESSION_SECONDS = 8 * 60 * 60
GIFT_CODE = re.compile(r"gift_[A-Za-z0-9_-]{43}")
TRANSITIONS = {
    "open": {"pending", "paid", "failed"},
    "pending": {"paid", "failed"},
    "paid": {"disputed", "refunded"},
    "disputed": {"paid", "refunded"},
}


class CheckoutError(Exception):
    def __init__(self, status, code, **fields):
        super().__init__(code)
        self.status = status
        self.body = {"error": code, **fields}


def public_pack(row):
    return {key: value for key, value in row.items() if key != "published"}


def gift_status(row):
    if row["state"] != "paid":
        return row["state"]
    return "ready" if row["grant_id"] is None else "claimed"


def public_order(row):
    fields = ("id", "package_id", "version", "credits", "amount_minor", "currency",
              "tariff_id", "checkout_type", "state", "issue", "payment_id", "provider_status",
              "spent_tenths", "held_tenths", "reversed_tenths")
    return {key: row[key] for key in fields if key in row} | {
        "created_at": row["created_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
        "checkout_url": f"/sandbox/checkout/{row['id']}",
    } | ({"gift_status": gift_status(row), "gift_code_active": row["gift_digest"] is not None}
         if row["checkout_type"] == "gift" else {})


class Commerce:
    def __init__(self, ledger, webhook_secret):
        if not isinstance(webhook_secret, str) or len(webhook_secret) < 32:
            raise ValueError("use a sandbox webhook secret of at least 32 characters")
        self.ledger = ledger
        self.secret = webhook_secret

    async def shop_lock(self, db):
        # Checkout paths acquire shop before wallet. Inference only acquires wallet and platform.
        await db.execute("""
            SELECT slot_limit, workspace_limit, sales_paused, gifts_enabled FROM token_shop WHERE singleton FOR UPDATE
        """)
        return await db.fetchone()

    async def order_event(self, db, order_id, kind, actor):
        await db.execute("INSERT INTO token_order_events (order_id, kind, actor) VALUES (%s,%s,%s)",
                         (order_id, kind, actor))

    async def publish(self, catalog: Catalog):
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await db.execute("UPDATE token_packs SET published = false WHERE published")
            for pack in catalog.packs:
                terms = pack.model_dump()
                await db.execute("""
                    SELECT * FROM token_packs WHERE package_id = %s AND version = %s
                """, (pack.package_id, pack.version))
                existing = await db.fetchone()
                if existing and public_pack(existing) != public_pack(terms):
                    raise ValueError(f"publish new version for changed terms of {pack.package_id}/{pack.version}")
                if existing:
                    await db.execute("""
                        UPDATE token_packs SET published = %s WHERE package_id = %s AND version = %s
                    """, (pack.published, pack.package_id, pack.version))
                else:
                    await db.execute("""
                        INSERT INTO token_packs VALUES (
                            %(package_id)s,%(version)s,%(credits)s,%(amount_minor)s,%(currency)s,
                            %(tariff_id)s,%(published)s,%(max_purchases_per_workspace)s
                        )
                    """, terms)

    async def offers(self):
        async with self.ledger.transaction() as db:
            await db.execute("SELECT gifts_enabled FROM token_shop WHERE singleton")
            offers = await db.fetchone()
            await db.execute("SELECT * FROM token_packs WHERE published ORDER BY package_id")
            return offers | {"packs": [public_pack(row) for row in await db.fetchall()]}

    async def expire_open(self, db):
        # An unpaid provider session may close automatically. Delayed captures retain their slot.
        await db.execute("""
            WITH expired AS (
                UPDATE token_sandbox_payments p SET status = 'expired', revision = p.revision + 1
                FROM token_orders o WHERE o.id = p.order_id AND o.state = 'open'
                    AND p.status = 'open' AND o.expires_at <= clock_timestamp()
                RETURNING p.order_id, p.revision
            )
            UPDATE token_orders o SET state = 'expired', payment_revision = e.revision
            FROM expired e WHERE o.id = e.order_id
        """)

    async def checkout(self, workspace, key, package_id, version, checkout_type="self"):
        async with self.ledger.transaction() as db:
            limits = await self.shop_lock(db)
            await self.expire_open(db)
            await db.execute("SELECT * FROM token_orders WHERE workspace = %s AND idem = %s",
                             (workspace, sha256_hex(key)))
            existing = await db.fetchone()
            if existing:
                if (existing["package_id"], existing["version"], existing["checkout_type"]) != (
                        package_id, version, checkout_type):
                    raise CheckoutError(409, "idempotency_conflict")
                return existing, False
            if limits["sales_paused"]:
                raise CheckoutError(503, "sales_paused")
            if checkout_type == "gift" and not limits["gifts_enabled"]:
                raise CheckoutError(503, "gifts_unavailable")
            await db.execute("SELECT * FROM token_packs WHERE package_id = %s AND published", (package_id,))
            pack = await db.fetchone()
            if pack is None:
                raise CheckoutError(404, "offer_unavailable")
            if pack["version"] != version:
                raise CheckoutError(409, "offer_changed", offer=public_pack(pack))
            # Self-use and gift purchases have separate workspace limits and share the pilot slots.
            await db.execute("""
                SELECT COUNT(*) AS used, COUNT(*) FILTER (WHERE mine) AS workspace_used,
                       COUNT(*) FILTER (WHERE mine AND package_id = %s) AS used_by_buyer
                FROM (SELECT *, workspace = %s AND checkout_type = %s AS mine FROM token_orders) AS orders
                WHERE state IN ('open','pending','paid','disputed','review') OR grant_id IS NOT NULL
            """, (package_id, workspace, checkout_type))
            used = await db.fetchone()
            limit = pack["max_purchases_per_workspace"]
            if limit is not None and used["used_by_buyer"] >= limit:
                raise CheckoutError(409, "pack_purchase_limit")
            if used["workspace_used"] >= limits["workspace_limit"]:
                raise CheckoutError(409, "workspace_purchase_limit")
            if used["used"] >= limits["slot_limit"]:
                raise CheckoutError(409, "pilot_slots_full")
            await self.ledger.workspace_lock(db, workspace)
            await db.execute("SELECT singleton FROM token_platform WHERE singleton FOR UPDATE")
            funds = await self.funding(db)
            offer_cost = pack["credits"] * 10 * NANOS_PER_TENTH
            if offer_cost > funds["available_for_new_sales_nanos"]:
                raise CheckoutError(503, "pilot_funding_unavailable")
            await db.execute("""
                INSERT INTO token_orders (
                    id, workspace, idem, package_id, version, credits, amount_minor, currency, tariff_id,
                    checkout_type, expires_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp() + %s) RETURNING *
            """, (uuid4().hex, workspace, sha256_hex(key), package_id, version, pack["credits"], pack["amount_minor"],
                  pack["currency"], pack["tariff_id"], checkout_type, CHECKOUT_TTL))
            order = await db.fetchone()
            await db.execute("""
                INSERT INTO token_sandbox_payments (id, order_id, status, amount_minor, currency)
                VALUES (%s,%s,'open',%s,%s)
            """, (uuid4().hex, order["id"], order["amount_minor"], order["currency"]))
            return order, True

    async def orders(self, workspace, order_id=None):
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await self.expire_open(db)
            # A claimed gift's grant shows the recipient's usage, so the buyer's view leaves it out.
            await db.execute("""
                SELECT o.*, p.id AS payment_id, p.status AS provider_status,
                       g.spent_tenths, g.held_tenths, g.reversed_tenths
                FROM token_orders o JOIN token_sandbox_payments p ON p.order_id = o.id
                LEFT JOIN token_grants g ON g.id = o.grant_id AND o.checkout_type = 'self'
                WHERE o.workspace = %s AND (%s::text IS NULL OR o.id = %s)
                ORDER BY o.created_at DESC LIMIT 100
            """, (workspace, order_id, order_id))
            return [public_order(row) for row in await db.fetchall()]

    async def rotate_gift_code(self, order_id, workspace=None):
        """Give the buyer a new claim code, or only cancel the current one for the operator."""
        code = "gift_" + secrets.token_urlsafe(32) if workspace is not None else None
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await db.execute("""
                SELECT * FROM token_orders
                WHERE id = %s AND checkout_type = 'gift' AND (%s::text IS NULL OR workspace = %s)
            """, (order_id, workspace, workspace))
            order = await db.fetchone()
            if order is None:
                raise CheckoutError(404, "order_not_found")
            if gift_status(order) != "ready":
                raise CheckoutError(409, "gift_not_ready", gift_status=gift_status(order))
            await db.execute("UPDATE token_orders SET gift_digest = %s WHERE id = %s",
                             (sha256_hex(code) if code else None, order_id))
            await self.order_event(db, order_id, "code_issued" if code else "code_revoked", workspace or "operator")
        return code

    async def claim_gift(self, workspace, code):
        """Grant a paid gift to the first workspace that redeems its code. Refunds take the same shop lock."""
        if not GIFT_CODE.fullmatch(code):
            raise CheckoutError(404, "gift_not_found")
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await db.execute("""
                SELECT o.*, p.revision AS provider_revision
                FROM token_orders o JOIN token_sandbox_payments p ON p.order_id = o.id WHERE o.gift_digest = %s
            """, (sha256_hex(code),))
            order = await db.fetchone()
            if order is None:
                raise CheckoutError(404, "gift_not_found")
            if order["claimed_by"] not in (None, workspace):
                raise CheckoutError(409, "gift_claimed")
            # An undelivered payment change can be a refund or a dispute.
            if order["state"] != "paid" or order["provider_revision"] != order["payment_revision"]:
                raise CheckoutError(409, "gift_unavailable")
            if order["claimed_by"] is None:
                await self.ledger.workspace_lock(db, workspace)
                grant_id, _ = await self.ledger.grant_locked(
                    db, workspace, f"order:{order['id']}", order["credits"] * 10,
                )
                await db.execute("UPDATE token_orders SET claimed_by = %s, grant_id = %s WHERE id = %s",
                                 (workspace, grant_id, order["id"]))
                await self.order_event(db, order["id"], "claimed", workspace)
            return {"workspace": workspace, "credits": order["credits"], "tariff_id": order["tariff_id"]}

    async def provider_transition(self, order_id, status, workspace=None):
        """Commit the processor snapshot and durable notice before attempting fulfillment."""
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await self.expire_open(db)
            await db.execute("""
                SELECT p.* FROM token_sandbox_payments p JOIN token_orders o ON o.id = p.order_id
                WHERE o.id = %s AND (%s::text IS NULL OR o.workspace = %s)
            """, (order_id, workspace, workspace))
            payment = await db.fetchone()
            if payment is None:
                raise CheckoutError(404, "order_not_found")
            if status != payment["status"]:
                if workspace is not None and payment["status"] != "open":
                    raise CheckoutError(409, "checkout_state_conflict", state=payment["status"])
                if status not in TRANSITIONS.get(payment["status"], set()):
                    raise CheckoutError(409, "checkout_state_conflict", state=payment["status"])
                await db.execute("""
                    UPDATE token_sandbox_payments SET status = %s, revision = revision + 1
                    WHERE id = %s RETURNING *
                """, (status, payment["id"]))
                payment = await db.fetchone()
                await db.execute("""
                    INSERT INTO token_sandbox_notices (id, payment_id, revision) VALUES (%s,%s,%s)
                """, (uuid4().hex, payment["id"], payment["revision"]))
            await db.execute("""
                SELECT id, payment_id, revision FROM token_sandbox_notices WHERE payment_id = %s AND revision = %s
            """, (payment["id"], payment["revision"]))
            return await db.fetchone()

    def signed_notice(self, notice):
        data = json.dumps({key: notice[key] for key in ("id", "payment_id", "revision")},
                          separators=(",", ":")).encode("utf-8")
        return data, webhooks.sign(self.secret, data)

    async def deliver(self, notice):
        if notice is not None:
            return await self.webhook(*self.signed_notice(notice))
        return None

    async def webhook(self, body, signature):
        if not signature or not signature.isascii() or not webhooks.verify(self.secret, signature, body):
            raise CheckoutError(401, "invalid_payment_signature")
        try:
            data = json.loads(body)
            notice_id, payment_id, revision = data["id"], data["payment_id"], data["revision"]
            if (not isinstance(notice_id, str) or not re.fullmatch("[a-f0-9]{32}", notice_id)
                    or not isinstance(payment_id, str) or not re.fullmatch("[a-f0-9]{32}", payment_id)
                    or type(revision) is not int or not 1 <= revision <= 2_147_483_647):
                raise ValueError
        except (UnicodeDecodeError, ValueError, KeyError, TypeError):
            raise CheckoutError(400, "invalid_payment_notice") from None
        async with self.ledger.transaction() as db:
            await self.shop_lock(db)
            await db.execute("""
                SELECT received_at FROM token_sandbox_notices WHERE id = %s AND payment_id = %s AND revision = %s
            """, (notice_id, payment_id, revision))
            notice = await db.fetchone()
            if notice is None:
                raise CheckoutError(404, "payment_notice_not_found")
            if notice["received_at"] is not None:
                return {"accepted": True, "duplicate": True}
            await db.execute("SELECT * FROM token_sandbox_payments WHERE id = %s", (payment_id,))
            payment = await db.fetchone()
            await db.execute("SELECT * FROM token_orders WHERE id = %s", (payment["order_id"],))
            order = await db.fetchone()
            if payment["revision"] > order["payment_revision"]:
                await self.ledger.workspace_lock(db, order["claimed_by"] or order["workspace"])
                await self.fulfill(db, order, payment)
            await db.execute("UPDATE token_sandbox_notices SET received_at = clock_timestamp() WHERE id = %s",
                             (notice_id,))
            return {"accepted": True, "duplicate": False}

    async def fulfill(self, db, order, payment):
        status = payment["status"]
        grant_id = order["grant_id"]
        issue = order["issue"]
        workspace = order["claimed_by"] or order["workspace"]
        if order["state"] == "refunded":
            status = "refunded"
        elif status == "refunded":
            # A full processor refund closes the capture even when its original amount was wrong.
            if grant_id is not None:
                await self.ledger.grant_state_locked(db, workspace, grant_id, "revoked")
        elif (payment["amount_minor"], payment["currency"]) != (order["amount_minor"], order["currency"]):
            status, issue = "review", "payment_terms_mismatch"
            if grant_id is not None:
                await self.ledger.grant_state_locked(db, workspace, grant_id, "frozen")
        elif order["state"] == "review":
            status = "review"
        elif order["state"] in {"expired", "failed"} and status not in {"expired", "failed"}:
            status, issue = "review", "payment_after_close"
        elif status == "paid":
            if grant_id is not None:
                await self.ledger.grant_state_locked(db, workspace, grant_id, "active")
            elif order["checkout_type"] == "self":
                grant_id, _ = await self.ledger.grant_locked(
                    db, workspace, f"order:{order['id']}", order["credits"] * 10,
                )
        elif status == "disputed" and grant_id is not None:
            await self.ledger.grant_state_locked(db, workspace, grant_id, "frozen")
        await db.execute("""
            UPDATE token_orders SET state = %s, payment_revision = %s, grant_id = %s, issue = %s WHERE id = %s
        """, (status, payment["revision"], grant_id, issue, order["id"]))
        await self.order_event(db, order["id"], status, "payment")

    async def replay_pending(self):
        async with self.ledger.transaction() as db:
            await db.execute("""
                SELECT id, payment_id, revision FROM token_sandbox_notices
                WHERE received_at IS NULL ORDER BY revision LIMIT 100
            """)
            notices = await db.fetchall()
        delivered = 0
        for notice in notices:
            # A notice that cannot be applied stays queued for the operator and must not stop the others.
            try:
                await self.deliver(notice)
                delivered += 1
            except (CheckoutError, ValueError, psycopg.Error) as error:
                LOGGER.error("payment notice %s could not be applied: %r", notice["id"], error)
        return delivered

    async def set_sales_pause(self, paused):
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_shop SET sales_paused = %s WHERE singleton", (paused,))

    async def set_gifts_enabled(self, enabled):
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_shop SET gifts_enabled = %s WHERE singleton", (enabled,))

    async def funding(self, db):
        # A paid order without a grant is an unclaimed gift, which is still owed.
        await db.execute("""
            SELECT budget_nanos, spent_nanos, held_nanos,
                   (SELECT COALESCE(SUM(granted_tenths - spent_tenths - held_tenths - reversed_tenths), 0)
                    FROM token_grants WHERE state IN ('active','frozen')) AS unused_grant_tenths,
                   (SELECT COALESCE(SUM(credits::numeric * 10), 0) FROM token_orders
                    WHERE grant_id IS NULL AND state IN ('open','pending','paid','review','disputed')) AS checkout_tenths
            FROM token_platform WHERE singleton
        """)
        funds = {key: int(value) for key, value in (await db.fetchone()).items()}
        future = (funds["unused_grant_tenths"] + funds["checkout_tenths"]) * NANOS_PER_TENTH
        funds["available_for_new_sales_nanos"] = funds["budget_nanos"] - funds["spent_nanos"] - funds["held_nanos"] - future
        return funds

    async def pilot_report(self):
        async with self.ledger.transaction() as db:
            await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            await db.execute("SELECT slot_limit, workspace_limit, sales_paused, gifts_enabled FROM token_shop WHERE singleton")
            controls = await db.fetchone()
            await db.execute("SELECT paused AS generation_paused FROM token_platform WHERE singleton")
            controls.update(await db.fetchone())
            await db.execute("""
                SELECT state, COUNT(*) AS total FROM token_orders GROUP BY state ORDER BY state
            """)
            orders = {row["state"]: row["total"] for row in await db.fetchall()}
            await db.execute("""
                SELECT COUNT(*) AS undelivered_notices,
                       COALESCE(MAX(EXTRACT(EPOCH FROM clock_timestamp() - o.created_at)), 0)::bigint
                           AS oldest_outstanding_checkout_seconds
                FROM token_sandbox_notices n JOIN token_sandbox_payments p ON p.id = n.payment_id
                JOIN token_orders o ON o.id = p.order_id
                WHERE n.received_at IS NULL
            """)
            outbox = await db.fetchone()
            await db.execute("""
                SELECT COUNT(*) AS awaiting_supplier
                FROM token_requests WHERE state IN ('dispatching','uncertain','released') AND supplier_hold_nanos > 0
            """)
            supplier = await db.fetchone()
            await db.execute("""
                SELECT COUNT(*) AS checkouts,
                       COUNT(*) FILTER (WHERE o.state = 'paid' AND o.grant_id IS NULL) AS ready,
                       COUNT(o.claimed_by) AS claimed, COUNT(*) FILTER (WHERE g.spent_tenths > 0) AS used,
                       COUNT(*) FILTER (WHERE o.state = 'refunded') AS refunded,
                       (SELECT COUNT(*) FROM token_order_events WHERE kind = 'code_revoked') AS codes_revoked
                FROM token_orders o LEFT JOIN token_grants g ON g.id = o.grant_id WHERE o.checkout_type = 'gift'
            """)
            gifts = await db.fetchone()
            return {"controls": controls, "funding": await self.funding(db), "orders": orders,
                    "gifts": gifts, **outbox, **supplier}

    async def audit(self):
        async with self.ledger.transaction() as db:
            await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            await db.execute("""
                SELECT o.*, p.id AS payment_id, p.status AS provider_status, g.spent_tenths,
                       g.reversed_tenths, g.held_tenths
                FROM token_orders o LEFT JOIN token_sandbox_payments p ON o.id = p.order_id
                LEFT JOIN token_grants g ON o.grant_id = g.id ORDER BY o.created_at DESC LIMIT 100
            """)
            orders = [public_order(row) | {"workspace": row["workspace"], "claimed_by": row["claimed_by"]}
                      for row in await db.fetchall()]
            await db.execute("""
                WITH checked AS (
                    SELECT o.id AS order_id, CASE
                        WHEN p.id IS NULL THEN 'missing_payment'
                        WHEN o.payment_revision > p.revision THEN 'payment_revision_regressed'
                        WHEN o.payment_revision = p.revision AND o.state <> 'review'
                                AND o.state <> p.status THEN 'payment_state_mismatch'
                        WHEN o.state = 'paid' AND o.checkout_type = 'self' AND o.grant_id IS NULL THEN 'missing_grant'
                        WHEN g.id IS NOT NULL AND (g.workspace, g.reference, g.granted_tenths)
                                IS DISTINCT FROM (COALESCE(o.claimed_by, o.workspace), 'order:' || o.id, o.credits * 10)
                            THEN 'grant_terms_mismatch'
                        WHEN g.id IS NOT NULL AND g.state IS DISTINCT FROM CASE o.state
                                WHEN 'paid' THEN 'active' WHEN 'refunded' THEN 'revoked'
                                WHEN 'disputed' THEN 'frozen' WHEN 'review' THEN 'frozen' END
                            THEN 'grant_state_mismatch'
                        WHEN o.state = 'paid' AND o.payment_revision = p.revision
                                AND (o.amount_minor, o.currency) IS DISTINCT FROM (p.amount_minor, p.currency)
                            THEN 'payment_terms_mismatch'
                        WHEN (o.credits, o.amount_minor, o.currency, o.tariff_id)
                                IS DISTINCT FROM (k.credits, k.amount_minor, k.currency, k.tariff_id)
                            THEN 'offer_snapshot_mismatch'
                    END AS problem
                    FROM token_orders o LEFT JOIN token_sandbox_payments p ON p.order_id = o.id
                    LEFT JOIN token_grants g ON g.id = o.grant_id
                    JOIN token_packs k ON (k.package_id, k.version) = (o.package_id, o.version)
                )
                SELECT order_id, problem FROM checked WHERE problem IS NOT NULL
                UNION ALL
                SELECT substr(g.reference, 7), 'orphaned_order_grant'
                FROM token_grants g LEFT JOIN token_orders o ON o.grant_id = g.id
                WHERE left(g.reference, 6) = 'order:' AND o.id IS NULL
                ORDER BY order_id
            """)
            discrepancies = await db.fetchall()
            return {"ok": not discrepancies, "orders": orders, "discrepancies": discrepancies}

    async def open_session(self, workspace, signin_key_id):
        secret = secrets.token_urlsafe(32)
        async with self.ledger.transaction() as db:
            await db.execute("DELETE FROM token_shop_sessions WHERE expires_at <= clock_timestamp()")
            await db.execute("""
                INSERT INTO token_shop_sessions VALUES (%s,%s,%s,clock_timestamp() + %s)
            """, (sha256_hex(secret), workspace, signin_key_id, timedelta(seconds=SESSION_SECONDS)))
        return secret

    async def session(self, secret):
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret):
            return None
        async with self.ledger.transaction() as db:
            await db.execute("""
                SELECT workspace, signin_key_id FROM token_shop_sessions WHERE digest = %s AND expires_at > clock_timestamp()
            """, (sha256_hex(secret),))
            return await db.fetchone()

    async def close_session(self, secret):
        async with self.ledger.transaction() as db:
            await db.execute("DELETE FROM token_shop_sessions WHERE digest = %s", (sha256_hex(secret),))
