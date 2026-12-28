"""PostgreSQL holds and settlement for the prepaid inference gateway."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, timedelta
import logging
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .credits import (
    MAX_CREDIT_TENTHS, TARIFF_ID, RequestBudget, Usage, UsageOutsideReservation,
    admission, format_credits, settlement_tenths,
)


LOGGER = logging.getLogger("uvicorn.error.rltoken")
DEFAULT_DAILY_TENTHS = 100_000_000
# At the current supplier tariff, one credit tenth corresponds to 10 USD nanodollars.
NANOS_PER_TENTH = 10
# A refused request holds no credits, so its row only serves a retry under the same key.
REFUSED_RETENTION = timedelta(days=1)
ACTIVE_CUSTOMER_STATES = {"reserved", "dispatching", "uncertain"}


@dataclass(frozen=True)
class Claim:
    row: dict
    won: bool = False
    conflict: bool = False


def balance_fields(row: dict, day: date) -> dict:
    return {
        "wallet_credits_available": format_credits(row["wallet_available"]),
        "wallet_credits_held": format_credits(row["wallet_held"]),
        "daily_credit_limit": format_credits(row["daily_limit"]),
        "daily_credits_available": format_credits(row["daily_available"]),
        "daily_credits_held": format_credits(row["daily_held"]),
        "daily_credits_charged": format_credits(row["daily_spent"]),
        "day": day.isoformat(),
        "resets_at": (day + timedelta(days=1)).isoformat() + "T00:00:00Z",
    }


class Ledger:
    def __init__(self, dsn: str, *, lease_seconds: int = 60, reconcile_seconds: int = 86_400):
        if lease_seconds <= 0 or reconcile_seconds <= 0:
            raise ValueError("request lease and reconciliation window must be positive")
        self.dsn = dsn
        self.lease = timedelta(seconds=lease_seconds)
        self.reconcile_window = timedelta(seconds=reconcile_seconds)

    @asynccontextmanager
    async def transaction(self):
        async with await psycopg.AsyncConnection.connect(
            self.dsn, connect_timeout=3, row_factory=dict_row,
        ) as connection:
            async with connection.cursor() as db:
                await db.execute("SET LOCAL lock_timeout = '2s'")
                await db.execute("SET LOCAL statement_timeout = '5s'")
                yield db

    async def migrate(self):
        async with self.transaction() as db:
            await db.execute("SELECT pg_advisory_xact_lock(91337021)")
            for path in sorted(Path(__file__).with_name("sql").glob("*.sql")):
                await db.execute(path.read_text(encoding="utf-8"))

    async def ready(self, fingerprint_key_check: bytes):
        async with self.transaction() as db:
            await db.execute("""
                UPDATE token_platform SET fingerprint_key_check = %s
                WHERE singleton AND (fingerprint_key_check IS NULL OR fingerprint_key_check = %s)
                RETURNING singleton
            """, (fingerprint_key_check, fingerprint_key_check))
            if not await db.fetchone():
                raise RuntimeError("prepaid ledger is uninitialized or uses a different fingerprint key")

    async def reachable(self):
        async with self.transaction() as db:
            await db.execute("SELECT singleton FROM token_platform WHERE singleton")
            return await db.fetchone() is not None

    async def workspace_lock(self, db, workspace, daily=DEFAULT_DAILY_TENTHS):
        # Always lock the workspace before mutating its requests, grants, day or supplier totals.
        await db.execute(
            "INSERT INTO token_wallets (workspace, daily_limit_tenths) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (workspace, daily),
        )
        await db.execute("SELECT * FROM token_wallets WHERE workspace = %s FOR UPDATE", (workspace,))
        return await db.fetchone()

    async def now(self, db):
        await db.execute("SELECT clock_timestamp() AS now")
        return (await db.fetchone())["now"]

    async def request(self, db, workspace, request_id):
        await db.execute("SELECT * FROM token_requests WHERE workspace = %s AND id = %s", (workspace, request_id))
        return await db.fetchone()

    async def set_request(self, db, row, state, *, expires=None, status=None, body=None, retry_after=None):
        await db.execute("""
            UPDATE token_requests
            SET state = %s, expires_at = %s, http_status = %s, response = %s, retry_after = %s
            WHERE id = %s RETURNING *
        """, (state, expires, status, Jsonb(body) if body is not None else None, retry_after, row["id"]))
        return await db.fetchone()

    async def event(
        self, db, workspace, kind, *, row=None, grant_id=None, granted=0,
        held=0, spent=0, supplier_held=0, supplier_spent=0,
    ):
        await db.execute("""
            INSERT INTO token_events (
                workspace, request_id, grant_id, day, kind, granted_tenths,
                held_tenths, spent_tenths, supplier_held_nanos, supplier_spent_nanos
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (workspace, row["id"] if row else None, grant_id, row["day"] if row else None,
              kind, granted, held, spent, supplier_held, supplier_spent))

    async def grant(self, workspace: str, reference: str, amount: int, daily_limit: int | None = None) -> bool:
        if not 0 < amount <= MAX_CREDIT_TENTHS or not reference:
            raise ValueError("grant amount and unique reference are required")
        if reference.startswith(("order:", "bonus:")):
            raise ValueError("order and bonus references are reserved for checkout fulfillment")
        if daily_limit is not None and not 0 <= daily_limit <= MAX_CREDIT_TENTHS:
            raise ValueError("daily limit is out of range")
        async with self.transaction() as db:
            await self.workspace_lock(
                db, workspace, DEFAULT_DAILY_TENTHS if daily_limit is None else daily_limit,
            )
            _, created = await self.grant_locked(db, workspace, reference, amount, daily_limit)
            return created

    async def grant_locked(self, db, workspace, reference, amount, daily_limit=None):
        """Create an order grant and its journal entry under the caller's workspace lock."""
        await db.execute("""
            SELECT id, granted_tenths FROM token_grants WHERE workspace = %s AND reference = %s
        """, (workspace, reference))
        existing = await db.fetchone()
        if existing is not None:
            if existing["granted_tenths"] != amount:
                raise ValueError("grant reference already has a different amount")
            return existing["id"], False
        if daily_limit is not None:
            day = (await self.now(db)).astimezone(UTC).date()
            snapshot = await self.snapshot(db, workspace, day)
            if daily_limit != snapshot["daily_limit"]:
                raise ValueError("this workspace already has a different daily limit")
        # Checkout capacity, outstanding credits and supplier holds share this lock.
        await db.execute("SELECT singleton FROM token_platform WHERE singleton FOR UPDATE")
        await db.execute("""
            INSERT INTO token_grants (workspace, reference, granted_tenths) VALUES (%s,%s,%s) RETURNING id
        """, (workspace, reference, amount))
        grant_id = (await db.fetchone())["id"]
        await self.event(db, workspace, "grant", grant_id=grant_id, granted=amount)
        return grant_id, True

    async def grant_state_locked(self, db, workspace, grant_id, state):
        await db.execute("SELECT singleton FROM token_platform WHERE singleton FOR UPDATE")
        await db.execute("""
            UPDATE token_grants SET state = %s WHERE workspace = %s AND id = %s AND state <> 'revoked'
        """, (state, workspace, grant_id))
        if state == "revoked":
            await self.reverse_unspent_locked(db, workspace, grant_id)

    async def reverse_unspent_locked(self, db, workspace, grant_id):
        await db.execute("""
            SELECT granted_tenths - spent_tenths - held_tenths - reversed_tenths AS remaining
            FROM token_grants WHERE workspace = %s AND id = %s AND state = 'revoked'
        """, (workspace, grant_id))
        grant = await db.fetchone()
        if grant and grant["remaining"]:
            amount = grant["remaining"]
            await db.execute("UPDATE token_grants SET reversed_tenths = reversed_tenths + %s WHERE id = %s",
                             (amount, grant_id))
            await self.event(db, workspace, "reverse", grant_id=grant_id, granted=-amount)

    async def snapshot(self, db, workspace, day):
        await db.execute("""
            SELECT total.available AS wallet_available, total.held AS wallet_held, total.largest AS largest_grant,
                   COALESCE(d.limit_tenths, CASE WHEN wallet.next_daily_day <= %s THEN wallet.next_daily_limit_tenths
                       ELSE wallet.daily_limit_tenths END, %s) AS daily_limit,
                   COALESCE(d.held_tenths, 0) AS daily_held, COALESCE(d.spent_tenths, 0) AS daily_spent
            FROM (
                SELECT COALESCE(SUM(granted_tenths - spent_tenths - held_tenths - reversed_tenths)
                           FILTER (WHERE state = 'active'), 0) AS available,
                       COALESCE(SUM(held_tenths), 0) AS held,
                       COALESCE(MAX(granted_tenths) FILTER (WHERE state = 'active'), 0) AS largest
                FROM token_grants WHERE workspace = %s
            ) AS total
            LEFT JOIN token_wallets wallet ON wallet.workspace = %s
            LEFT JOIN token_days d ON d.workspace = wallet.workspace AND d.day = %s
        """, (day, DEFAULT_DAILY_TENTHS, workspace, workspace, day))
        data = {key: int(value) for key, value in (await db.fetchone()).items()}
        data["daily_available"] = max(0, data["daily_limit"] - data["daily_held"] - data["daily_spent"])
        return data

    async def balance(self, workspace: str) -> dict:
        async with self.transaction() as db:
            day = (await self.now(db)).astimezone(UTC).date()
            snapshot = await self.snapshot(db, workspace, day)
            low = snapshot["largest_grant"] > 0 and snapshot["wallet_available"] * 5 <= snapshot["largest_grant"]
            return {**balance_fields(snapshot, day), "low_balance": low}

    async def set_daily_limit(self, workspace: str, amount: int) -> date:
        if not 0 <= amount <= MAX_CREDIT_TENTHS:
            raise ValueError("daily limit is out of range")
        async with self.transaction() as db:
            await self.workspace_lock(db, workspace)
            day = (await self.now(db)).astimezone(UTC).date()
            snapshot = await self.snapshot(db, workspace, day)
            defer = amount < snapshot["daily_spent"] + snapshot["daily_held"]
            effective = day + timedelta(days=1) if defer else day
            await db.execute("""
                UPDATE token_wallets SET daily_limit_tenths = %s, next_daily_limit_tenths = %s,
                    next_daily_day = %s WHERE workspace = %s
            """, (snapshot["daily_limit"] if defer else amount, amount if defer else None,
                  effective if defer else None, workspace))
            if not defer:
                await db.execute("UPDATE token_days SET limit_tenths = %s WHERE workspace = %s AND day = %s",
                                 (amount, workspace, day))
            return effective

    async def claim(self, workspace: str, key: str, fingerprint: bytes, request_id: str) -> Claim:
        async with self.transaction() as db:
            await self.workspace_lock(db, workspace)
            now = await self.now(db)
            # The row lock keeps the cleanup in recover() from deleting a refused request that is being retried.
            await db.execute("""
                SELECT * FROM token_requests WHERE workspace = %s AND idem = %s FOR UPDATE
            """, (workspace, key))
            row = await db.fetchone()
            if row is None:
                await db.execute("""
                    INSERT INTO token_requests (id, workspace, idem, fingerprint, owner, state, expires_at)
                    VALUES (%s,%s,%s,%s,%s,'preflight',%s) RETURNING *
                """, (request_id, workspace, key, fingerprint, uuid4().hex, now + self.lease))
                return Claim(await db.fetchone(), won=True)
            if row["fingerprint"] != fingerprint:
                return Claim(row, conflict=True)
            row = await self.expire_locked(db, row, now)
            if row["state"] != "retryable":
                return Claim(row)
            await db.execute("""
                UPDATE token_requests SET state = 'preflight', owner = %s, expires_at = %s,
                    response = NULL, http_status = NULL, retry_after = NULL WHERE id = %s RETURNING *
            """, (uuid4().hex, now + self.lease, row["id"]))
            return Claim(await db.fetchone(), won=True)

    async def preflight_failure(self, operation, status: int, error: str, *, retry_after=None, retryable=True):
        async with self.transaction() as db:
            await self.workspace_lock(db, operation["workspace"])
            row = await self.request(db, operation["workspace"], operation["id"])
            if row["owner"] != operation["owner"] or row["state"] != "preflight":
                return row
            return await self.set_request(
                db, row, "retryable" if retryable else "failed", status=status,
                body={"error": error}, retry_after=retry_after,
            )

    async def reserve(self, operation, budget: RequestBudget, *, model: str, settings_version: str):
        workspace = operation["workspace"]
        async with self.transaction() as db:
            await self.workspace_lock(db, workspace)
            row = await self.request(db, workspace, operation["id"])
            if row["owner"] != operation["owner"] or row["state"] != "preflight":
                return row
            await db.execute("SELECT * FROM token_platform WHERE singleton FOR UPDATE")
            platform = await db.fetchone()
            now = await self.now(db)
            if row["expires_at"] <= now:
                return await self.expire_locked(db, row, now)
            day = now.astimezone(UTC).date()
            snapshot = await self.snapshot(db, workspace, day)
            decision = admission(budget, snapshot["wallet_available"], snapshot["daily_available"])
            hold = budget.hold_tenths
            supplier = hold * NANOS_PER_TENTH
            if decision.error:
                return await self.set_request(
                    db, row, "retryable", status=402 if decision.error == "insufficient_balance" else 429,
                    body={"error": decision.error, "credits_required": format_credits(hold),
                          "max_output_tokens_allowed": decision.max_output_tokens_allowed,
                          **balance_fields(snapshot, day)},
                )
            if platform["paused"] or supplier > platform["budget_nanos"] - platform["held_nanos"] - platform["spent_nanos"]:
                error = "generation_paused" if platform["paused"] else "supplier_budget_exhausted"
                return await self.set_request(db, row, "retryable", status=503, body={"error": error})

            await db.execute("""
                INSERT INTO token_days (workspace, day, held_tenths, limit_tenths) VALUES (%s,%s,%s,%s)
                ON CONFLICT (workspace, day) DO UPDATE
                    SET held_tenths = token_days.held_tenths + EXCLUDED.held_tenths
            """, (workspace, day, hold, snapshot["daily_limit"]))
            await db.execute("UPDATE token_platform SET held_nanos = held_nanos + %s WHERE singleton", (supplier,))
            await db.execute("""
                UPDATE token_requests SET state = 'reserved', expires_at = %s, day = %s, input_tokens = %s,
                    output_cap = %s, tariff_id = %s, model = %s, settings_version = %s,
                    reserved_tenths = %s, supplier_hold_nanos = %s WHERE id = %s RETURNING *
            """, (now + self.lease, day, budget.input_tokens, budget.max_output_tokens,
                  TARIFF_ID, model, settings_version, hold, supplier, row["id"]))
            row = await db.fetchone()
            await self.allocate(db, row)
            await self.event(db, workspace, "reserve", row=row, held=hold, supplier_held=supplier)
            return row

    async def allocate(self, db, row):
        await db.execute("""
            SELECT id, granted_tenths - spent_tenths - held_tenths - reversed_tenths AS available FROM token_grants
            WHERE workspace = %s AND state = 'active'
                AND granted_tenths > spent_tenths + held_tenths + reversed_tenths ORDER BY id
        """, (row["workspace"],))
        remaining = row["reserved_tenths"]
        for grant in await db.fetchall():
            amount = min(remaining, grant["available"])
            await db.execute("UPDATE token_grants SET held_tenths = held_tenths + %s WHERE id = %s", (amount, grant["id"]))
            await db.execute("INSERT INTO token_allocations VALUES (%s,%s,%s,NULL)", (row["id"], grant["id"], amount))
            remaining -= amount
            if remaining == 0:
                return
        raise RuntimeError("grant allocations do not cover the reserved credits")

    async def dispatch(self, operation) -> Claim:
        async with self.transaction() as db:
            await self.workspace_lock(db, operation["workspace"])
            row = await self.request(db, operation["workspace"], operation["id"])
            now = await self.now(db)
            if row["state"] != "reserved" or row["owner"] != operation["owner"]:
                return Claim(row)
            if row["expires_at"] <= now:
                return Claim(await self.expire_locked(db, row, now))
            # A pause also stops work that reserved before the pause but has not dispatched.
            await db.execute("SELECT paused FROM token_platform WHERE singleton FOR UPDATE")
            if (await db.fetchone())["paused"]:
                return Claim(await self.release_locked(db, row, "generation_paused", 503, preserve_supplier=False))
            now = await self.now(db)
            if row["expires_at"] <= now:
                return Claim(await self.expire_locked(db, row, now))
            await db.execute("""
                UPDATE token_requests SET state = 'dispatching', expires_at = %s, release_at = %s
                WHERE id = %s RETURNING *
            """, (now + self.lease, now + self.reconcile_window, row["id"]))
            return Claim(await db.fetchone(), won=True)

    async def customer_close(self, db, row, charge):
        await db.execute("""
            SELECT grant_id, reserved_tenths FROM token_allocations
            WHERE request_id = %s AND settled_tenths IS NULL ORDER BY grant_id
        """, (row["id"],))
        remaining = charge
        held = 0
        for line in await db.fetchall():
            part = min(remaining, line["reserved_tenths"])
            await db.execute("""
                UPDATE token_grants SET held_tenths = held_tenths - %s, spent_tenths = spent_tenths + %s
                WHERE id = %s RETURNING state
            """, (line["reserved_tenths"], part, line["grant_id"]))
            grant = await db.fetchone()
            await db.execute("""
                UPDATE token_allocations SET settled_tenths = %s WHERE request_id = %s AND grant_id = %s
            """, (part, row["id"], line["grant_id"]))
            if grant["state"] == "revoked":
                await self.reverse_unspent_locked(db, row["workspace"], line["grant_id"])
            held += line["reserved_tenths"]
            remaining -= part
        if held != row["reserved_tenths"] or remaining != 0:
            raise RuntimeError("request and allocation totals differ")
        await db.execute("""
            UPDATE token_days SET held_tenths = held_tenths - %s, spent_tenths = spent_tenths + %s
            WHERE workspace = %s AND day = %s
        """, (held, charge, row["workspace"], row["day"]))

    async def supplier_close(self, db, row, cost):
        await db.execute("""
            UPDATE token_platform SET held_nanos = held_nanos - %s, spent_nanos = spent_nanos + %s,
                paused = paused OR (%s > %s) OR (%s > budget_nanos - spent_nanos - (held_nanos - %s))
            WHERE singleton
        """, (row["supplier_hold_nanos"], cost, cost, row["supplier_hold_nanos"], cost, row["supplier_hold_nanos"]))
        await db.execute("""
            UPDATE token_requests SET supplier_hold_nanos = 0, supplier_spent_nanos = %s
            WHERE id = %s RETURNING *
        """, (cost, row["id"]))
        return await db.fetchone()

    async def release_locked(self, db, row, error, status, *, preserve_supplier):
        await db.execute("SELECT singleton FROM token_platform WHERE singleton FOR UPDATE")
        await self.customer_close(db, row, 0)
        supplier_delta = 0
        if not preserve_supplier:
            supplier_delta = -row["supplier_hold_nanos"]
            row = await self.supplier_close(db, row, 0)
        await self.event(db, row["workspace"], "release", row=row,
                         held=-row["reserved_tenths"], supplier_held=supplier_delta)
        return await self.set_request(db, row, "released", status=status, body={
            "error": error, "credits_charged": "0.0", "credits_released": format_credits(row["reserved_tenths"]),
        })

    async def expire_locked(self, db, row, now):
        if row["expires_at"] is None or row["expires_at"] > now:
            return row
        if row["state"] == "preflight":
            return await self.set_request(db, row, "retryable", status=503, body={"error": "preflight_expired"})
        if row["state"] == "reserved":
            return await self.release_locked(db, row, "reservation_expired", 503, preserve_supplier=False)
        if row["state"] in {"dispatching", "uncertain"}:
            if row["release_at"] <= now:
                return await self.release_locked(db, row, "usage_unconfirmed", 503, preserve_supplier=True)
            return await self.set_request(db, row, "uncertain", expires=row["release_at"])
        return row

    async def finish(
        self, operation, *, usage: Usage | None = None, failure: str | None = None,
        unknown=False, invalid_usage=False, provider_request_id=None, provider_response_id=None,
    ):
        workspace = operation["workspace"]
        async with self.transaction() as db:
            await self.workspace_lock(db, workspace)
            row = await self.request(db, workspace, operation["id"])
            late = row["state"] == "released" and row["supplier_hold_nanos"] > 0
            if row["owner"] != operation["owner"] or (row["state"] not in {"dispatching", "uncertain"} and not late):
                return row
            await db.execute("""
                UPDATE token_requests SET provider_request_id = COALESCE(%s, provider_request_id),
                    provider_response_id = COALESCE(%s, provider_response_id) WHERE id = %s
            """, (provider_request_id, provider_response_id, row["id"]))
            now = await self.now(db)
            if unknown:
                if late:
                    return row
                return await self.expire_locked(
                    db, await self.set_request(db, row, "uncertain", expires=row["release_at"]), now,
                )
            if failure:
                if late:
                    hold = row["supplier_hold_nanos"]
                    row = await self.supplier_close(db, row, 0)
                    await self.event(db, workspace, "supplier_reconciled", row=row, supplier_held=-hold)
                    return row
                return await self.release_locked(db, row, failure, 503, preserve_supplier=False)
            budget = RequestBudget(input_tokens=row["input_tokens"], max_output_tokens=row["output_cap"])
            try:
                if invalid_usage or usage is None:
                    raise UsageOutsideReservation("missing usage or separately priced feature")
                charge = settlement_tenths(budget, usage)
            except UsageOutsideReservation:
                await db.execute("UPDATE token_platform SET paused = true WHERE singleton")
                if row["state"] == "released":
                    return row
                return await self.release_locked(db, row, "usage_outside_reservation", 502, preserve_supplier=True)
            if row["state"] in ACTIVE_CUSTOMER_STATES and row["release_at"] <= now:
                row = await self.release_locked(db, row, "usage_unconfirmed", 503, preserve_supplier=True)
            supplier_hold = row["supplier_hold_nanos"]
            cost = charge * NANOS_PER_TENTH
            row = await self.supplier_close(db, row, cost)
            if row["state"] == "released":
                await self.event(db, workspace, "supplier_reconciled", row=row,
                                 supplier_held=-supplier_hold, supplier_spent=cost)
                return row
            await self.customer_close(db, row, charge)
            await self.event(db, workspace, "settle", row=row, held=-row["reserved_tenths"], spent=charge,
                             supplier_held=-supplier_hold, supplier_spent=cost)
            snapshot = await self.snapshot(db, workspace, row["day"])
            return await self.set_request(db, row, "settled", status=200, body={
                "model": row["model"], "tariff_id": row["tariff_id"], "usage": usage.model_dump(),
                "credits_held": format_credits(row["reserved_tenths"]), "credits_charged": format_credits(charge),
                "credits_released": format_credits(row["reserved_tenths"] - charge),
                **balance_fields(snapshot, row["day"]),
            })

    async def recover(self) -> int:
        async with self.transaction() as db:
            await db.execute("""
                SELECT id, workspace FROM token_requests WHERE expires_at <= clock_timestamp()
                ORDER BY expires_at LIMIT 100
            """)
            due = await db.fetchall()
        recovered = 0
        for item in due:
            # A request whose totals disagree stays due for the operator and must not stop the others.
            try:
                async with self.transaction() as db:
                    await self.workspace_lock(db, item["workspace"])
                    row = await self.request(db, item["workspace"], item["id"])
                    await self.expire_locked(db, row, await self.now(db))
                recovered += 1
            except (RuntimeError, psycopg.Error) as error:
                LOGGER.error("request %s could not be recovered: %r", item["id"], error)
        async with self.transaction() as db:
            await db.execute("""
                DELETE FROM token_requests WHERE id IN (
                    SELECT id FROM token_requests WHERE state = 'retryable' AND created_at < clock_timestamp() - %s
                    ORDER BY created_at LIMIT 1000 FOR UPDATE SKIP LOCKED
                )
            """, (REFUSED_RETENTION,))
        return recovered

    async def get(self, workspace: str, request_id: str):
        async with self.transaction() as db:
            return await self.request(db, workspace, request_id)

    async def usage(self, workspace: str, limit: int, before: int | None):
        async with self.transaction() as db:
            await db.execute("""
                SELECT * FROM token_requests WHERE workspace = %s AND seq < %s ORDER BY seq DESC LIMIT %s
            """, (workspace, before if before is not None else MAX_CREDIT_TENTHS, limit))
            return await db.fetchall()

    async def billing(self, first: date, end: date, workspace: str | None = None):
        """Yield the requests billed on the UTC days from `first` up to `end`, newest first, a page at a time."""
        before = MAX_CREDIT_TENTHS
        while True:
            async with self.transaction() as db:
                await db.execute("""
                    SELECT * FROM token_requests WHERE (%s::text IS NULL OR workspace = %s)
                        AND day >= %s AND day < %s AND seq < %s ORDER BY seq DESC LIMIT 1000
                """, (workspace, workspace, first, end, before))
                rows = await db.fetchall()
            for row in rows:
                yield row
            if len(rows) < 1000:
                return
            before = rows[-1]["seq"]

    async def configure_platform(self, *, budget: int | None = None, paused: bool | None = None):
        if budget is not None and not 0 <= budget <= MAX_CREDIT_TENTHS:
            raise ValueError("supplier budget is outside the supported range")
        async with self.transaction() as db:
            await db.execute("""
                UPDATE token_platform SET budget_nanos = COALESCE(%s, budget_nanos),
                    paused = COALESCE(%s, paused) WHERE singleton
            """, (budget, paused))

    async def reconcile_supplier(self, workspace: str, request_id: str, cost: int) -> bool:
        if not 0 <= cost <= MAX_CREDIT_TENTHS:
            raise ValueError("supplier cost is outside the supported range")
        async with self.transaction() as db:
            await self.workspace_lock(db, workspace)
            row = await self.request(db, workspace, request_id)
            if row is None or row["state"] != "released":
                raise ValueError("supplier-only reconciliation requires a released request")
            if row["supplier_hold_nanos"] == 0:
                if row["supplier_spent_nanos"] == cost:
                    return False
                raise ValueError("the request has no open supplier exposure")
            hold = row["supplier_hold_nanos"]
            row = await self.supplier_close(db, row, cost)
            await self.event(db, workspace, "supplier_reconciled", row=row, supplier_held=-hold, supplier_spent=cost)
            return True

    async def audit(self) -> dict:
        async with self.transaction() as db:
            # Audit all projections from one snapshot even if requests settle concurrently.
            await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            await db.execute("""
                WITH grants AS (
                    SELECT workspace, SUM(granted_tenths - reversed_tenths) AS granted, SUM(held_tenths) AS held,
                           SUM(spent_tenths) AS spent FROM token_grants GROUP BY workspace
                ), journal AS (
                    SELECT workspace, SUM(granted_tenths) AS granted, SUM(held_tenths) AS held,
                           SUM(spent_tenths) AS spent FROM token_events GROUP BY workspace
                )
                SELECT COALESCE(g.workspace, j.workspace) AS workspace
                FROM grants g FULL JOIN journal j USING (workspace)
                WHERE (g.granted, g.held, g.spent) IS DISTINCT FROM (j.granted, j.held, j.spent)
            """)
            wallets = await db.fetchall()
            await db.execute("""
                WITH journal AS (
                    SELECT workspace, day, SUM(held_tenths) AS held, SUM(spent_tenths) AS spent
                    FROM token_events WHERE day IS NOT NULL GROUP BY workspace, day
                )
                SELECT COALESCE(d.workspace, j.workspace) AS workspace, COALESCE(d.day, j.day) AS day
                FROM token_days d FULL JOIN journal j USING (workspace, day)
                WHERE (d.held_tenths, d.spent_tenths) IS DISTINCT FROM (j.held, j.spent)
            """)
            days = await db.fetchall()
            await db.execute("""
                WITH allocated AS (
                    SELECT grant_id, SUM(reserved_tenths) FILTER (WHERE settled_tenths IS NULL) AS held,
                           SUM(settled_tenths) AS spent FROM token_allocations GROUP BY grant_id
                )
                SELECT g.workspace, g.id AS grant_id FROM token_grants g LEFT JOIN allocated a ON a.grant_id = g.id
                WHERE (g.held_tenths, g.spent_tenths) IS DISTINCT FROM (COALESCE(a.held, 0), COALESCE(a.spent, 0))
            """)
            allocations = await db.fetchall()
            await db.execute("""
                WITH allocated AS (
                    SELECT request_id, SUM(reserved_tenths) AS reserved,
                        SUM(reserved_tenths) FILTER (WHERE settled_tenths IS NULL) AS held,
                        SUM(settled_tenths) AS spent
                    FROM token_allocations GROUP BY request_id
                ), journal AS (
                    SELECT request_id, SUM(held_tenths) AS held, SUM(spent_tenths) AS spent
                    FROM token_events WHERE request_id IS NOT NULL GROUP BY request_id
                )
                SELECT r.workspace, r.id AS request_id FROM token_requests r
                LEFT JOIN allocated a ON a.request_id = r.id
                LEFT JOIN journal j ON j.request_id = r.id
                WHERE r.reserved_tenths <> COALESCE(a.reserved, 0)
                    OR COALESCE(a.held, 0) <> CASE WHEN r.state IN ('reserved','dispatching','uncertain')
                                                  THEN r.reserved_tenths ELSE 0 END
                    OR (COALESCE(a.held, 0), COALESCE(a.spent, 0))
                        IS DISTINCT FROM (COALESCE(j.held, 0), COALESCE(j.spent, 0))
            """)
            requests = await db.fetchall()
            await db.execute("""
                SELECT budget_nanos, held_nanos, spent_nanos, paused,
                    (held_nanos, spent_nanos) = (
                        SELECT COALESCE(SUM(supplier_held_nanos), 0), COALESCE(SUM(supplier_spent_nanos), 0)
                        FROM token_events
                    ) AS journal_matches,
                    (held_nanos, spent_nanos) = (
                        SELECT COALESCE(SUM(supplier_hold_nanos), 0), COALESCE(SUM(supplier_spent_nanos), 0)
                        FROM token_requests
                    ) AS requests_match
                FROM token_platform WHERE singleton
            """)
            supplier = await db.fetchone()
            await db.execute("""
                SELECT id, workspace, state, supplier_hold_nanos, provider_request_id, provider_response_id
                FROM token_requests WHERE state IN ('dispatching','uncertain','released') AND supplier_hold_nanos > 0
                ORDER BY seq LIMIT 100
            """)
            return {
                "ok": not (wallets or days or allocations or requests)
                and supplier["journal_matches"] and supplier["requests_match"],
                "wallet_mismatches": wallets, "day_mismatches": days, "allocation_mismatches": allocations,
                "request_mismatches": requests,
                "supplier": supplier, "unresolved_supplier": await db.fetchall(),
            }
