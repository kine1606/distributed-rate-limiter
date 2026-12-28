"""Sprint 2 scenarios on an isolated schema in a PostgreSQL test database."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import uvicorn

from rltoken.api import create_app
from rltoken.credits import RequestBudget, Usage
from rltoken.fake_provider import Completion, FakeProvider
from rltoken.keys import WorkspaceKeys
from rltoken.ledger import Ledger
from rltoken.limiter import CheckDecision
from rltoken.prepaid import PrepaidGateway


class AllowTraffic:
    async def check(self, workspace, request_id):
        return CheckDecision(200)


class CacheWrite(FakeProvider):
    async def generate(self, text, budget):
        result = await super().generate(text, budget)
        return Completion(result.text, result.usage, invalid_usage=True, provider_request_id="req_fixture")


class PrepaidTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1
        self.dsn = os.environ.get("TOKEN_API_TEST_LEDGER_DSN")
        if not self.dsn:
            self.skipTest("set TOKEN_API_TEST_LEDGER_DSN to a disposable PostgreSQL database")
        self.schema = "token_test_" + uuid4().hex
        await self.schema_command("CREATE SCHEMA {}")
        self.addAsyncCleanup(self.schema_command, "DROP SCHEMA {} CASCADE")
        self.ledger = Ledger(make_conninfo(self.dsn, options=f"-c search_path={self.schema}"))
        await self.ledger.migrate()
        directory = self.enterContext(TemporaryDirectory())
        self.keys = WorkspaceKeys(Path(directory) / "keys.db")
        _, self.alice = self.keys.issue("alice")
        _, self.bob = self.keys.issue("bob")
        self.provider = FakeProvider(input_count=1_000, cached_input=200, output="mock " * 250)

    async def schema_command(self, template):
        async with await psycopg.AsyncConnection.connect(self.dsn) as db:
            await db.execute(sql.SQL(template).format(sql.Identifier(self.schema)))

    @asynccontextmanager
    async def client(self, provider=None, ledger=None):
        @asynccontextmanager
        async def context():
            yield PrepaidGateway(
                self.keys, AllowTraffic(), provider or self.provider, ledger or self.ledger, b"a" * 32,
            )

        app = create_app(gateway_context=context)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://ledger.test",
        ) as client:
            yield client

    def headers(self, secret=None, key="demo"):
        return {"Authorization": f"Bearer {secret or self.alice}", "Idempotency-Key": key}

    async def submit(self, client, *, cap=500, key="demo"):
        return await client.post("/v1/text", headers=self.headers(key=key), json={
            "input": "Run the accounting fixture.", "max_output_tokens": cap,
        })

    async def operation(self, workspace, key=None):
        key = key or uuid4().hex
        return (await self.ledger.claim(workspace, key, b"fixture", uuid4().hex)).row

    async def reserve(self, row, input_tokens=6000, cap=400):
        return await self.ledger.reserve(
            row, RequestBudget(input_tokens=input_tokens, max_output_tokens=cap),
            model="local-fake", settings_version="mock-v1",
        )

    async def age(self, row, *, release=False):
        async with self.ledger.transaction() as db:
            await db.execute("""
                UPDATE token_requests SET expires_at = clock_timestamp() - interval '1 second',
                    release_at = CASE WHEN %s THEN clock_timestamp() - interval '1 second' ELSE release_at END
                WHERE id = %s
            """, (release, row["id"]))

    async def test_gateway_denies_empty_wallet_and_replays_after_restart(self):
        async with self.client() as first_app:
            denied = await self.submit(first_app)
            self.assertEqual(denied.status_code, 402)
            self.assertEqual(self.provider.generation_calls, 0)
            self.assertTrue(await self.ledger.grant("alice", "first", 15_000))
            self.assertFalse(await self.ledger.grant("alice", "first", 15_000))
            self.assertTrue(await self.ledger.grant("alice", "second", 85_000))
            settled = await self.submit(first_app)
            self.assertEqual(settled.status_code, 200, settled.text)
            receipt = settled.json()
            self.assertEqual(receipt["request_id"], denied.json()["request_id"])
            self.assertEqual(receipt["credits_charged"], "2070.0")
            self.assertEqual(receipt["credits_released"], "1430.0")
            self.assertEqual(receipt["wallet_credits_available"], "7930.0")
            self.assertEqual(self.provider.generation_calls, 1)

        replacement = FakeProvider()
        async with self.client(replacement) as restarted:
            retry = await self.submit(restarted)
            self.assertEqual(retry.json()["request_id"], receipt["request_id"])
            self.assertFalse(retry.json()["text_available"])
            self.assertEqual((await self.submit(restarted, cap=501)).status_code, 409)
            self.assertEqual((await restarted.get(receipt["status_url"], headers=self.headers(self.bob))).status_code, 404)
            wallet = (await restarted.get("/v1/balance", headers=self.headers())).json()
            self.assertEqual(wallet["wallet_credits_available"], "7930.0")
            page = (await restarted.get("/v1/usage?limit=1", headers=self.headers())).json()
            self.assertEqual(page["items"][0]["request_id"], receipt["request_id"])
            self.assertEqual(replacement.generation_calls, 0)
        async with self.ledger.transaction() as db:
            await db.execute("SELECT settled_tenths FROM token_allocations ORDER BY grant_id")
            self.assertEqual([r["settled_tenths"] for r in await db.fetchall()], [15_000, 5_700])
        self.assertTrue((await self.ledger.audit())["ok"])
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_requests SET reserved_tenths = reserved_tenths + 1 WHERE id = %s",
                             (receipt["request_id"],))
        report = await self.ledger.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["request_mismatches"], [{"workspace": "alice", "request_id": receipt["request_id"]}])

    async def test_concurrent_reservations_never_overspend_three_limits(self):
        await self.ledger.grant("alice", "daily", 200_000, daily_limit=100_000)
        await self.ledger.grant("bob", "wallet", 100_000)
        for workspace, error in (("alice", "daily_credit_limit"), ("bob", "insufficient_balance")):
            rows = await asyncio.gather(self.operation(workspace), self.operation(workspace))
            results = await asyncio.gather(*(self.reserve(row) for row in rows))
            self.assertEqual(sorted(r["state"] for r in results), ["reserved", "retryable"])
            self.assertIn(error, [r["response"]["error"] for r in results if r["response"]])
        await self.ledger.configure_platform(budget=2_600_000)
        for workspace in ("carol", "dave"):
            await self.ledger.grant(workspace, "supplier", 100_000)
        rows = await asyncio.gather(self.operation("carol"), self.operation("dave"))
        results = await asyncio.gather(*(self.reserve(row) for row in rows))
        self.assertEqual(sorted(r["state"] for r in results), ["reserved", "retryable"])
        self.assertIn("supplier_budget_exhausted", [r["response"]["error"] for r in results if r["response"]])
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_daily_headroom_exact_fit_and_no_generation_on_denial(self):
        await self.ledger.grant("alice", "near-cap", 100_200_000)
        history = await self.operation("alice", "fixture-history")
        async with self.ledger.transaction() as db:
            day = (await self.ledger.now(db)).astimezone(UTC).date()
            await db.execute("INSERT INTO token_days VALUES ('alice',%s,0,99900000,100000000)", (day,))
            await db.execute("""
                UPDATE token_requests SET day = %s, state = 'settled', expires_at = NULL,
                    reserved_tenths = 99900000 WHERE id = %s
            """, (day, history["id"]))
            await db.execute("UPDATE token_grants SET spent_tenths = 99900000 RETURNING id")
            grant = await db.fetchone()
            await db.execute("INSERT INTO token_allocations VALUES (%s,%s,99900000,99900000)",
                             (history["id"], grant["id"]))
            await db.execute("""
                INSERT INTO token_events (workspace, request_id, day, kind, spent_tenths)
                VALUES ('alice',%s,%s,'fixture_history',99900000)
            """, (history["id"], day))
        provider = FakeProvider(input_count=6000)
        async with self.client(provider) as client:
            too_large = await self.submit(client, cap=1024)
            self.assertEqual((too_large.status_code, provider.generation_calls), (429, 0))
            self.assertEqual(too_large.json()["credits_required"], "11120.0")
            self.assertEqual(too_large.json()["max_output_tokens_allowed"], 800)
            self.assertEqual(too_large.json()["daily_credits_charged"], "9990000.0")
            accepted = await self.submit(client, cap=800, key="smaller")
            self.assertEqual(accepted.status_code, 200)
            self.assertEqual(accepted.json()["credits_held"], "10000.0")
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_two_gateways_share_one_idempotency_binding(self):
        await self.ledger.grant("alice", "two-workers", 100_000)
        self.provider.delay = 0.05
        async with self.client() as first, self.client() as second:
            replies = await asyncio.gather(self.submit(first), self.submit(second))
            self.assertIn(200, [response.status_code for response in replies])
            self.assertTrue(all(response.status_code in (200, 202) for response in replies))
            self.assertEqual(replies[0].json()["request_id"], replies[1].json()["request_id"])
            self.assertEqual(self.provider.generation_calls, 1)
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_restart_fences_old_preflight_and_releases_undispatched_hold(self):
        await self.ledger.grant("alice", "restart", 100_000)
        operation = await self.operation("alice", "retry")
        await self.age(operation)
        retry = await self.ledger.claim("alice", "retry", b"fixture", uuid4().hex)
        self.assertTrue(retry.won)
        self.assertNotEqual(retry.row["owner"], operation["owner"])
        self.assertEqual((await self.reserve(operation))["state"], "preflight")
        self.assertEqual((await self.reserve(retry.row))["state"], "reserved")
        await self.age(retry.row)
        self.assertEqual(await self.ledger.recover(), 1)
        self.assertFalse((await self.ledger.dispatch(retry.row)).won)
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "10000.0")
        report = await self.ledger.audit()
        self.assertEqual(report["supplier"]["held_nanos"], 0)
        self.assertTrue(report["ok"])

    async def test_lost_dispatch_restarts_without_resubmission_and_preserves_supplier_exposure(self):
        await self.ledger.grant("alice", "restart", 100_000)
        row = await self.operation("alice", "sending")
        await self.reserve(row)
        results = await asyncio.gather(self.ledger.dispatch(row), self.ledger.dispatch(row))
        self.assertEqual(sum(result.won for result in results), 1)
        await self.age(row)
        await self.ledger.recover()
        replay = await self.ledger.claim("alice", "sending", b"fixture", uuid4().hex)
        self.assertFalse(replay.won)
        self.assertEqual(replay.row["state"], "uncertain")
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "2000.0")
        await self.age(row, release=True)
        await self.ledger.recover()
        self.assertEqual((await self.ledger.get("alice", row["id"]))["state"], "released")
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "10000.0")
        self.assertEqual((await self.ledger.audit())["supplier"]["held_nanos"], 800_000)
        confirmed = Usage(input_tokens=6000, cached_input_tokens=0, output_tokens=100)
        await self.ledger.finish(row, usage=confirmed)
        await self.ledger.finish(row, usage=confirmed)
        report = await self.ledger.audit()
        self.assertEqual(report["supplier"]["spent_nanos"], 650_000)
        self.assertEqual(report["supplier"]["held_nanos"], 0)
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "10000.0")
        self.assertTrue(report["ok"])

        second = await self.operation("alice", "confirmed-no-usage")
        await self.reserve(second)
        self.assertTrue((await self.ledger.dispatch(second)).won)
        await self.age(second, release=True)
        await self.ledger.recover()
        await self.ledger.finish(second, failure="generation_failed")
        report = await self.ledger.audit()
        self.assertTrue(report["ok"])
        self.assertEqual(report["supplier"]["held_nanos"], 0)
        self.assertEqual(report["supplier"]["spent_nanos"], 650_000)

    async def test_midnight_settles_on_original_day(self):
        await self.ledger.grant("alice", "midnight", 100_000)
        row = await self.operation("alice")
        held = await self.reserve(row)
        self.assertTrue((await self.ledger.dispatch(row)).won)
        yesterday = held["day"] - timedelta(days=1)
        async with self.ledger.transaction() as db:
            await db.execute("INSERT INTO token_days VALUES ('alice',%s,80000,0,100000000)", (yesterday,))
            await db.execute("UPDATE token_requests SET day = %s WHERE id = %s", (yesterday, row["id"]))
            await db.execute("UPDATE token_events SET day = %s WHERE request_id = %s", (yesterday, row["id"]))
            await db.execute("DELETE FROM token_days WHERE workspace = 'alice' AND day = %s", (held["day"],))
        before = await self.ledger.balance("alice")
        self.assertEqual(before["wallet_credits_available"], "2000.0")
        self.assertEqual(before["daily_credits_held"], "0.0")
        settled = await self.ledger.finish(row, usage=Usage(input_tokens=6000, cached_input_tokens=0, output_tokens=0))
        self.assertEqual(date.fromisoformat(settled["response"]["day"]), yesterday)
        self.assertEqual(settled["response"]["daily_credits_charged"], "6000.0")
        current = await self.ledger.balance("alice")
        self.assertEqual(current["wallet_credits_available"], "4000.0")
        self.assertEqual(current["daily_credits_charged"], "0.0")
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_daily_limit_reduction_preserves_existing_commitments(self):
        await self.ledger.grant("alice", "limit", 100_000, daily_limit=100_000)
        row = await self.reserve(await self.operation("alice"))
        effective = await self.ledger.set_daily_limit("alice", 40_000)
        self.assertEqual(effective, row["day"] + timedelta(days=1))
        self.assertEqual((await self.ledger.balance("alice"))["daily_credit_limit"], "10000.0")
        async with self.ledger.transaction() as db:
            next_day = await self.ledger.snapshot(db, "alice", effective)
        self.assertEqual(next_day["daily_available"], 40_000)
        await self.ledger.set_daily_limit("alice", 120_000)
        self.assertFalse(await self.ledger.grant("alice", "limit", 100_000, daily_limit=100_000))

    async def test_definite_failure_releases_and_unexpected_usage_pauses(self):
        await self.ledger.grant("alice", "recovery", 100_000)
        async with self.client(FakeProvider("failed")) as client:
            failed = await self.submit(client, key="failed")
            self.assertEqual((failed.status_code, failed.json()["credits_charged"]), (503, "0.0"))
        provider = CacheWrite()
        async with self.client(provider) as client:
            invalid = await self.submit(client, key="bad-usage")
            self.assertEqual((invalid.status_code, invalid.json()["credits_charged"]), (502, "0.0"))
            stopped = await self.submit(client, key="paused")
            self.assertEqual(stopped.json()["error"], "generation_paused")
            self.assertEqual(provider.generation_calls, 1)
        report = await self.ledger.audit()
        self.assertTrue(report["ok"])
        self.assertTrue(report["supplier"]["paused"])
        self.assertEqual(report["unresolved_supplier"][0]["provider_request_id"], "req_fixture")
        self.assertTrue(await self.ledger.reconcile_supplier("alice", invalid.json()["request_id"], 300))
        self.assertFalse(await self.ledger.reconcile_supplier("alice", invalid.json()["request_id"], 300))
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_unexpected_confirmed_supplier_cost_pauses_even_within_global_cap(self):
        await self.ledger.grant("alice", "incident", 100_000)
        row = await self.operation("alice")
        await self.reserve(row)
        self.assertTrue((await self.ledger.dispatch(row)).won)
        await self.age(row, release=True)
        await self.ledger.recover()
        self.assertTrue(await self.ledger.reconcile_supplier("alice", row["id"], 800_001))
        report = await self.ledger.audit()
        self.assertTrue(report["ok"])
        self.assertTrue(report["supplier"]["paused"])
        self.assertEqual(report["supplier"]["spent_nanos"], 800_001)

    async def test_brief_ledger_failure_after_generation_still_settles_confirmed_usage(self):
        await self.ledger.grant("alice", "brief-outage", 100_000)
        finish = self.ledger.finish
        attempts = []

        async def locked_once(*args, **outcome):
            attempts.append(outcome)
            if len(attempts) == 1:
                raise psycopg.errors.LockNotAvailable("fixture")
            return await finish(*args, **outcome)

        self.ledger.finish = locked_once
        async with self.client() as client:
            settled = await self.submit(client)
        self.assertEqual((settled.status_code, settled.json().get("credits_charged")), (200, "2070.0"))
        self.assertEqual((len(attempts), self.provider.generation_calls), (2, 1))
        report = await self.ledger.audit()
        self.assertTrue(report["ok"])
        self.assertEqual(report["supplier"]["held_nanos"], 0)

    async def test_one_unrecoverable_request_does_not_block_recovery_of_others(self):
        for workspace in ("alice", "bob"):
            await self.ledger.grant(workspace, "recovery", 100_000)
        broken, good = await self.operation("alice"), await self.operation("bob")
        for row in (broken, good):
            await self.reserve(row)
            await self.age(row)
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_requests SET reserved_tenths = reserved_tenths + 1 WHERE id = %s",
                             (broken["id"],))
        with self.assertLogs("uvicorn.error.rltoken", "ERROR"):
            self.assertEqual(await self.ledger.recover(), 1)
        self.assertEqual((await self.ledger.get("bob", good["id"]))["state"], "released")

    async def test_database_outage_stops_before_generation(self):
        ledger = Ledger("host=/tmp/token-ledger-nonexistent-socket port=1 dbname=postgres")
        async with self.client(ledger=ledger) as client:
            response = await self.submit(client)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"], "ledger_unavailable")
        self.assertEqual(self.provider.generation_calls, 0)

    async def test_client_that_disconnects_during_generation_is_charged_once(self):
        await self.ledger.grant("alice", "pack", 100_000)
        provider = FakeProvider(delay=0.5)

        @asynccontextmanager
        async def context():
            yield PrepaidGateway(self.keys, AllowTraffic(), provider, self.ledger, b"a" * 32)

        server = uvicorn.Server(uvicorn.Config(
            create_app(gateway_context=context), host="127.0.0.1", port=0, log_level="error",
        ))
        serving = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.02)
                _, writer = await asyncio.open_connection(*server.servers[0].sockets[0].getsockname())
                body = b'{"input":"one two three","max_output_tokens":16}'
                writer.write(b"POST /v1/text HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\n"
                             + f"Authorization: Bearer {self.alice}\r\nIdempotency-Key: gone\r\n".encode()
                             + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
                while not provider.generation_calls:
                    await asyncio.sleep(0.02)
                writer.close()
                while (row := (await self.ledger.usage("alice", 1, None))[0])["state"] == "dispatching":
                    await asyncio.sleep(0.05)
        finally:
            server.should_exit = True
            await serving
        self.assertEqual((row["state"], provider.generation_calls), ("settled", 1))
        balance = await self.ledger.balance("alice")
        self.assertEqual((balance["wallet_credits_held"], balance["daily_credits_charged"]),
                         ("0.0", row["response"]["credits_charged"]))
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_wrong_fingerprint_key_cannot_open_existing_ledger(self):
        await self.ledger.ready(b"first")
        await self.ledger.ready(b"first")
        with self.assertRaises(RuntimeError):
            await self.ledger.ready(b"different")
