"""Sandbox purchase, fulfillment, refunds and storefront isolation on PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from rltoken.api import create_app
from rltoken.catalog import Catalog, DEFAULT_CATALOG
from rltoken.commerce import Commerce
from rltoken.credits import RequestBudget, Usage
from rltoken.fake_provider import FakeProvider
from rltoken.keys import WorkspaceKeys
from rltoken.ledger import Ledger
from rltoken.limiter import CheckDecision
from rltoken.prepaid import PrepaidGateway
from rltoken.shop_api import MAX_SHOP_BODY_BYTES


UI = {"X-Token-UI": "1"}
SECRET = "checkout-fixture-secret-for-local-tests"


class AllowTraffic:
    async def check(self, workspace, request_id):
        return CheckDecision(200)


class CheckoutTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1
        dsn = os.environ.get("TOKEN_API_TEST_LEDGER_DSN")
        if not dsn:
            self.skipTest("set TOKEN_API_TEST_LEDGER_DSN to a disposable PostgreSQL database")
        schema_name = "checkout_test_" + uuid4().hex
        schema = sql.Identifier(schema_name)

        async def ddl(template):
            async with await psycopg.AsyncConnection.connect(dsn) as db:
                await db.execute(sql.SQL(template).format(schema))

        await ddl("CREATE SCHEMA {}")
        self.addAsyncCleanup(ddl, "DROP SCHEMA {} CASCADE")
        self.ledger = Ledger(make_conninfo(dsn, options=f"-c search_path={schema_name}"))
        await self.ledger.migrate()
        self.shop = Commerce(self.ledger, SECRET)
        await self.shop.publish(Catalog.load(DEFAULT_CATALOG))
        directory = self.enterContext(TemporaryDirectory())
        self.keys = WorkspaceKeys(Path(directory) / "keys.db")
        self.alice_id, self.alice = self.keys.issue("alice", "signin")
        _, self.bob = self.keys.issue("bob", "signin")
        self.provider = FakeProvider()

        @asynccontextmanager
        async def gateway():
            yield PrepaidGateway(self.keys, AllowTraffic(), self.provider, self.ledger, b"a" * 32)

        self.app = create_app(gateway_context=gateway, checkout_secret=SECRET)
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))

    async def client(self, signin=None):
        client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://sandbox.test",
        ))
        if signin:
            response = await client.post("/v1/shop/session", json={"credential": signin}, headers=UI)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("HttpOnly", response.headers["set-cookie"])
        return client

    async def buy(self, client, key="cart", version=1, package_id="standard"):
        return await client.post("/v1/shop/orders", headers={**UI, "Idempotency-Key": key},
                                 json={"package_id": package_id, "version": version})

    async def event(self, client, notice):
        body, signature = self.shop.signed_notice(notice)
        return await client.post("/v1/shop/webhook", content=body, headers={"X-Payment-Signature": signature})

    async def test_buyer_pays_then_issues_key_and_spends(self):
        client = await self.client(self.alice)
        quoted = await self.buy(client)
        self.assertEqual(quoted.status_code, 201, quoted.text)
        order = quoted.json()
        self.assertEqual((await self.buy(client)).json()["id"], order["id"])
        self.assertEqual((await client.get("/v1/shop/balance")).json()["wallet_credits_available"], "0.0")
        self.assertEqual((await client.get("/shop")).status_code, 200)
        self.assertEqual((await client.get(order["checkout_url"])).status_code, 200)
        payment = await client.post(order["checkout_url"] + "/pay", json={"outcome": "paid"}, headers=UI)
        self.assertEqual(payment.json()["state"], "paid", payment.text)
        self.assertEqual((await client.get("/v1/shop/balance")).json()["wallet_credits_available"], "10000000.0")
        self.assertEqual((await self.buy(client, key="other")).json()["error"], "pack_purchase_limit")
        key = (await client.post("/v1/shop/keys", headers=UI)).json()
        response = await client.post("/v1/text", headers={
            "Authorization": f"Bearer {key['api_key']}", "Idempotency-Key": "first-call",
        }, json={"input": "this first request", "max_output_tokens": 32})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["credits_charged"], "43.0")
        self.assertEqual((await client.get("/v1/shop/usage")).json()["items"][0]["request_id"], response.json()["request_id"])
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_orders_and_keys_are_isolated_and_signin_revocation_invalidates_session(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        order_id = (await self.buy(alice)).json()["id"]
        key = (await alice.post("/v1/shop/keys", headers=UI)).json()
        self.assertEqual((await bob.get(f"/v1/shop/orders/{order_id}")).status_code, 404)
        self.assertEqual((await bob.delete(f"/v1/shop/keys/{key['key_id']}", headers=UI)).status_code, 404)
        self.assertEqual((await alice.delete(f"/v1/shop/keys/{key['key_id']}")).status_code, 403)
        self.assertEqual((await alice.delete(f"/v1/shop/keys/{key['key_id']}", headers=UI)).status_code, 200)
        self.assertEqual((await bob.post("/v1/shop/session", json={"credential": key["api_key"]}, headers=UI)).status_code, 401)
        self.assertTrue(self.keys.revoke(self.alice_id))
        self.assertEqual((await alice.get("/v1/shop/orders")).status_code, 401)

    async def test_delayed_payment_signed_replay_and_immutable_offer(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        order = (await self.buy(alice)).json()
        all_packs = json.loads(DEFAULT_CATALOG.read_text())
        standard = all_packs["packs"][0]
        all_packs["packs"].append(dict(standard, version=2, amount_minor=349, credits=2_000_000))
        standard["published"] = False
        await self.shop.publish(Catalog.model_validate_json(json.dumps(all_packs)))
        changed = await self.buy(bob)
        self.assertEqual((changed.status_code, changed.json()["offer"]["amount_minor"]), (409, 349))
        self.assertEqual((await self.buy(bob, version=2)).json()["credits"], 2_000_000)
        old = await self.shop.provider_transition(order["id"], "pending")
        self.assertEqual((await self.event(alice, old)).status_code, 200)
        self.assertEqual((await alice.get("/v1/shop/balance")).json()["wallet_credits_available"], "0.0")
        paid = await self.shop.provider_transition(order["id"], "paid")
        body, _ = self.shop.signed_notice(paid)
        self.assertEqual((await alice.post("/v1/shop/webhook", content=body)).status_code, 401)
        fixtures = await asyncio.gather(*(self.event(alice, paid) for _ in range(2)))
        self.assertEqual(sorted(response.json()["duplicate"] for response in fixtures), [False, True])
        confirmed = (await alice.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual((confirmed["amount_minor"], confirmed["credits"]), (499, 10_000_000))
        async with self.ledger.transaction() as db:
            await db.execute("SELECT count(*) AS n FROM token_grants WHERE workspace = 'alice'")
            self.assertEqual((await db.fetchone())["n"], 1)
        standard["credits"] = 7
        with self.assertRaises(ValueError):
            await self.shop.publish(Catalog.model_validate_json(json.dumps(all_packs)))
        self.assertEqual((await alice.get("/v1/pricing")).json()["packs"][0]["version"], 2)

    async def test_refund_before_delivery_does_not_create_a_grant(self):
        client = await self.client(self.alice)
        order = (await self.buy(client)).json()
        paid = await self.shop.provider_transition(order["id"], "paid")
        refund = await self.shop.provider_transition(order["id"], "refunded")
        await self.event(client, refund)
        await self.event(client, paid)
        closed = (await client.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual(closed["state"], "refunded")
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "0.0")
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_dispute_holds_unused_credit_and_refund_preserves_settlement(self):
        client = await self.client(self.alice)
        order = (await self.buy(client)).json()
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "paid"))
        operation = (await self.ledger.claim("alice", "held", b"fixture", uuid4().hex)).row
        await self.ledger.reserve(operation, RequestBudget(input_tokens=1000, max_output_tokens=200),
                                  model="local-fake", settings_version="mock-v1")
        self.assertTrue((await self.ledger.dispatch(operation)).won)
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "disputed"))
        frozen = await self.ledger.balance("alice")
        self.assertEqual((frozen["wallet_credits_available"], frozen["wallet_credits_held"]), ("0.0", "2000.0"))
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "paid"))
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "9998000.0")
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "refunded"))
        await self.ledger.finish(operation, usage=Usage(input_tokens=1000, cached_input_tokens=0, output_tokens=25))
        refunded = (await client.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual((refunded["state"], refunded["spent_tenths"], refunded["held_tenths"]),
                         ("refunded", 11250, 0))
        self.assertEqual(refunded["reversed_tenths"], 100_000_000 - 11_250)
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "0.0")
        self.assertTrue((await self.ledger.audit())["ok"])

    async def test_mismatch_and_expired_checkout_are_reconciled(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        order_id = (await self.buy(alice)).json()["id"]
        notice = await self.shop.provider_transition(order_id, "paid")
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_sandbox_payments SET amount_minor = 1 WHERE order_id = %s", (order_id,))
        self.assertEqual((await self.event(alice, notice)).status_code, 200)
        mismatch = (await alice.get(f"/v1/shop/orders/{order_id}")).json()
        self.assertEqual((mismatch["state"], mismatch["issue"]), ("review", "payment_terms_mismatch"))
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "0.0")
        await self.shop.deliver(await self.shop.provider_transition(order_id, "refunded"))
        closed = (await alice.get(f"/v1/shop/orders/{order_id}")).json()
        self.assertEqual((closed["state"], closed["issue"]), ("refunded", "payment_terms_mismatch"))
        self.assertEqual((await self.buy(alice, key="after-refund")).status_code, 201)
        old = (await self.buy(bob)).json()
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_orders SET expires_at = now() - interval '1 minute' WHERE id = %s",
                             (old["id"],))
        fresh = await self.buy(bob, key="new-checkout")
        self.assertEqual(fresh.status_code, 201, fresh.text)
        self.assertEqual((await bob.get(f"/v1/shop/orders/{old['id']}")).json()["state"], "expired")

    async def test_five_slots_are_serialized_across_workspaces(self):
        created = await asyncio.gather(
            *(self.shop.checkout(f"user{i}", "cart", "standard", 1) for i in range(6)),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(item, tuple) for item in created), 5)
        failed = next(item for item in created if not isinstance(item, tuple))
        self.assertEqual(failed.body["error"], "pilot_slots_full")

    async def test_undelivered_notice_recovers_and_a_late_capture_requires_review(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        order = (await self.buy(alice)).json()
        await self.shop.provider_transition(order["id"], "paid")
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "0.0")
        self.assertEqual(await self.shop.replay_pending(), 1)
        self.assertEqual(await self.shop.replay_pending(), 0)
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "10000000.0")

        order = (await self.buy(bob)).json()
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_orders SET expires_at = now() - interval '1 minute' WHERE id = %s",
                             (order["id"],))
        self.assertEqual((await bob.get(f"/v1/shop/orders/{order['id']}")).json()["state"], "expired")
        async with self.ledger.transaction() as db:
            # Fixture for a processor reporting a capture after its previously closed session.
            await db.execute("""
                UPDATE token_sandbox_payments SET status = 'paid', revision = revision + 1 WHERE order_id = %s
                RETURNING id, revision
            """, (order["id"],))
            payment = await db.fetchone()
            await db.execute("""
                INSERT INTO token_sandbox_notices (id, payment_id, revision) VALUES (%s,%s,%s)
            """, (uuid4().hex, payment["id"], payment["revision"]))
        self.assertEqual(await self.shop.replay_pending(), 1)
        late = (await bob.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual((late["state"], late["issue"]), ("review", "payment_after_close"))
        self.assertEqual((await self.ledger.balance("bob"))["wallet_credits_available"], "0.0")

    async def test_one_unprocessable_notice_does_not_block_other_payments(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        broken, good = (await self.buy(alice)).json(), (await self.buy(bob)).json()
        async with self.ledger.transaction() as db:
            await self.ledger.workspace_lock(db, "alice")
            await self.ledger.grant_locked(db, "alice", f"order:{broken['id']}", 1)
        await self.shop.provider_transition(broken["id"], "paid")
        await self.shop.provider_transition(good["id"], "paid")
        with self.assertLogs("uvicorn.error.rltoken", "ERROR"):
            self.assertEqual(await self.shop.replay_pending(), 1)
        self.assertEqual((await self.ledger.balance("bob"))["wallet_credits_available"], "10000000.0")
        self.assertEqual((await self.shop.pilot_report())["undelivered_notices"], 1)

    async def test_disputed_late_capture_stays_in_review_when_the_dispute_is_won(self):
        client = await self.client(self.alice)
        order = (await self.buy(client)).json()
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "failed"))
        for status in ("disputed", "paid"):
            async with self.ledger.transaction() as db:
                # The processor captured after the failure, and its dispute notice arrived first.
                await db.execute("""
                    UPDATE token_sandbox_payments SET status = %s, revision = revision + 1 WHERE order_id = %s
                    RETURNING id, revision
                """, (status, order["id"]))
                payment = await db.fetchone()
                await db.execute("INSERT INTO token_sandbox_notices (id, payment_id, revision) VALUES (%s,%s,%s)",
                                 (uuid4().hex, payment["id"], payment["revision"]))
            await self.shop.replay_pending()
            late = (await client.get(f"/v1/shop/orders/{order['id']}")).json()
            self.assertEqual((late["state"], late["issue"]), ("review", "payment_after_close"))
        self.assertEqual((await self.ledger.balance("alice"))["wallet_credits_available"], "0.0")

    async def test_pilot_sales_pause_and_funding_guard_do_not_block_prior_fulfillment(self):
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        await self.ledger.configure_platform(budget=1_000_000_000)
        first = await self.buy(alice)
        self.assertEqual(first.status_code, 201)
        self.assertEqual((await self.buy(bob)).json()["error"], "pilot_funding_unavailable")

        await self.shop.set_sales_pause(True)
        self.assertEqual((await self.buy(alice)).status_code, 200)
        self.assertEqual((await self.buy(bob)).json()["error"], "sales_paused")
        await self.ledger.configure_platform(paused=True)
        await self.shop.deliver(await self.shop.provider_transition(first.json()["id"], "paid"))
        audit = await self.shop.pilot_report()
        self.assertTrue(audit["controls"]["sales_paused"])
        self.assertTrue(audit["controls"]["generation_paused"])
        self.assertEqual(audit["funding"]["unused_grant_tenths"], 100_000_000)
        self.assertEqual(audit["funding"]["checkout_tenths"], 0)
        self.assertEqual(audit["orders"], {"paid": 1})

    async def test_checkout_audit_detects_payment_and_grant_projection_errors(self):
        client = await self.client(self.alice)
        order = (await self.buy(client)).json()
        await self.shop.deliver(await self.shop.provider_transition(order["id"], "paid"))
        clean = await self.shop.audit()
        self.assertTrue(clean["ok"])
        self.assertIsNotNone(clean["orders"][0]["payment_id"])
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_orders SET amount_minor = amount_minor + 1 WHERE id = %s", (order["id"],))
        mismatched = await self.shop.audit()
        self.assertFalse(mismatched["ok"])
        self.assertEqual(mismatched["discrepancies"], [{
            "order_id": order["id"], "problem": "payment_terms_mismatch",
        }])
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_grants SET state = 'frozen' WHERE workspace = 'alice'")
        self.assertEqual((await self.shop.audit())["discrepancies"][0]["problem"], "grant_state_mismatch")

    async def test_shop_and_webhook_reject_oversized_bodies_before_mutation(self):
        client = await self.client(self.alice)
        too_large = b" " * (MAX_SHOP_BODY_BYTES + 1)
        headers = {**UI, "Content-Type": "application/json", "Idempotency-Key": "large"}
        for route in ("/v1/shop/orders", "/v1/shop/session", "/v1/shop/webhook"):
            with self.subTest(route=route):
                response = await client.post(route, headers=headers, content=too_large)
                self.assertEqual(response.status_code, 413)
        self.assertEqual((await self.shop.pilot_report())["orders"], {})
