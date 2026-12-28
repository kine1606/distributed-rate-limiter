"""Sandbox purchase, gifts, bonuses, fulfillment, refunds and storefront isolation on PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import UTC, date, datetime, timedelta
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
from rltoken.commerce import CheckoutError, Commerce
from rltoken.credits import RequestBudget, Usage
from rltoken.export import month_range, orders_csv, usage_csv
from rltoken.fake_provider import FakeProvider
from rltoken.keys import WorkspaceKeys
from rltoken.ledger import Ledger
from rltoken.limiter import CheckDecision
from rltoken.prepaid import PrepaidGateway
from rltoken.shop_api import MAX_SHOP_BODY_BYTES


UI = {"X-Token-UI": "1"}
SECRET = "checkout-fixture-secret-for-local-tests"


class Traffic:
    def __init__(self):
        self.limited = set()

    async def check(self, workspace, request_id):
        return CheckDecision(429, "rate_limited", 2) if workspace in self.limited else CheckDecision(200)


class ShopCase(unittest.IsolatedAsyncioTestCase):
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
        self.traffic = Traffic()

        @asynccontextmanager
        async def gateway():
            yield PrepaidGateway(self.keys, self.traffic, self.provider, self.ledger, b"a" * 32)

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

    async def buy(self, client, key="cart", version=1, package_id="standard", **extra):
        return await client.post("/v1/shop/orders", headers={**UI, "Idempotency-Key": key},
                                 json={"package_id": package_id, "version": version, **extra})

    async def event(self, client, notice):
        body, signature = self.shop.signed_notice(notice)
        return await client.post("/v1/shop/webhook", content=body, headers={"X-Payment-Signature": signature})

    async def move(self, order_id, status):
        return await self.shop.deliver(await self.shop.provider_transition(order_id, status))

    async def credits(self, workspace):
        return (await self.ledger.balance(workspace))["wallet_credits_available"]

    async def assert_reconciled(self):
        self.assertTrue((await self.ledger.audit())["ok"])
        report = await self.shop.audit()
        self.assertTrue(report["ok"], report["discrepancies"])


class CheckoutTest(ShopCase):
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


class GiftTest(ShopCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.shop.set_gifts_enabled(True)
        self.buyer, self.recipient = await self.client(self.alice), await self.client(self.bob)

    async def gift(self, key="gift"):
        """A paid gift order and its first claim code."""
        response = await self.buy(self.buyer, key=key, checkout_type="gift")
        self.assertEqual(response.status_code, 201, response.text)
        order_id = response.json()["id"]
        await self.move(order_id, "paid")
        return order_id, await self.code(order_id)

    async def code(self, order_id):
        response = await self.buyer.post(f"/v1/shop/orders/{order_id}/gift-code", headers=UI)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["claim_code"]

    async def claim(self, client, code):
        return await client.post("/v1/shop/gifts/claim", headers=UI, json={"code": code})

    async def grants(self):
        async with self.ledger.transaction() as db:
            await db.execute("SELECT workspace, granted_tenths, state FROM token_grants ORDER BY id")
            return [tuple(row.values()) for row in await db.fetchall()]

    async def test_gift_is_paid_once_claimed_once_and_spent_privately(self):
        order = (await self.buy(self.buyer, checkout_type="gift")).json()
        self.assertEqual((order["gift_status"], order["gift_code_active"]), ("open", False))
        early = await self.buyer.post(f"/v1/shop/orders/{order['id']}/gift-code", headers=UI)
        self.assertEqual((early.status_code, early.json()["error"]), (409, "gift_not_ready"))
        paid = await self.shop.provider_transition(order["id"], "paid")
        replies = await asyncio.gather(*(self.event(self.buyer, paid) for _ in range(3)))
        self.assertEqual(sorted(reply.json()["duplicate"] for reply in replies), [False, True, True])
        view = (await self.buyer.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual((view["state"], view["gift_status"]), ("paid", "ready"))
        self.assertEqual(await self.grants(), [])
        self.assertEqual((await self.shop.pilot_report())["funding"]["checkout_tenths"], 100_000_000)

        issued = (await self.buyer.post(f"/v1/shop/orders/{order['id']}/gift-code", headers=UI)).json()
        code = issued["claim_code"]
        self.assertEqual(issued["claim_path"], f"/shop/claim#{code}")
        visitor = await self.client()
        self.assertEqual((await visitor.get(issued["claim_path"])).status_code, 200)
        self.assertEqual((await self.claim(visitor, code)).status_code, 401)
        self.assertEqual((await self.recipient.post("/v1/shop/gifts/claim", json={"code": code})).status_code, 403)
        self.assertEqual(await self.grants(), [])

        claimed = await self.claim(self.recipient, code)
        self.assertEqual((claimed.status_code, claimed.json()["credits"]), (200, 10_000_000))
        self.assertEqual((await self.claim(self.recipient, code)).json(), claimed.json())
        self.assertEqual(await self.grants(), [("bob", 100_000_000, "active")])
        self.assertEqual((await self.claim(self.buyer, code)).json()["error"], "gift_claimed")
        key = (await self.recipient.post("/v1/shop/keys", headers=UI)).json()["api_key"]
        spent = await self.recipient.post("/v1/text", json={"input": "gift call", "max_output_tokens": 32}, headers={
            "Authorization": f"Bearer {key}", "Idempotency-Key": "gift-call",
        })
        self.assertEqual(spent.status_code, 200, spent.text)

        view = (await self.buyer.get(f"/v1/shop/orders/{order['id']}")).json()
        self.assertEqual(view["gift_status"], "claimed")
        self.assertNotIn("bob", json.dumps(view))
        self.assertEqual({view["spent_tenths"], view["held_tenths"], view["reversed_tenths"]}, {None})
        self.assertEqual((await self.recipient.get(f"/v1/shop/orders/{order['id']}")).status_code, 404)
        gifts = (await self.shop.pilot_report())["gifts"]
        self.assertEqual((gifts["checkouts"], gifts["ready"], gifts["claimed"], gifts["used"]), (1, 0, 1, 1))
        async with self.ledger.transaction() as db:
            await db.execute("SELECT o::text AS row FROM token_orders o UNION ALL SELECT e::text FROM token_order_events e")
            self.assertNotIn(code, "".join(row["row"] for row in await db.fetchall()))
        await self.assert_reconciled()

    async def test_two_recipients_race_for_one_claim(self):
        _, code = await self.gift()
        _, carol = self.keys.issue("carol", "signin")
        replies = await asyncio.gather(self.claim(self.recipient, code), self.claim(await self.client(carol), code))
        self.assertEqual(sorted(reply.status_code for reply in replies), [200, 409])
        self.assertEqual(len(await self.grants()), 1)
        await self.assert_reconciled()

    async def test_claim_uses_the_purchased_terms_after_a_catalog_change(self):
        _, code = await self.gift()
        packs = json.loads(DEFAULT_CATALOG.read_text())
        packs["packs"][0]["published"] = False
        packs["packs"].append(dict(packs["packs"][0], version=2, credits=7, published=True))
        await self.shop.publish(Catalog.model_validate_json(json.dumps(packs)))
        self.assertEqual((await self.claim(self.recipient, code)).json()["credits"], 10_000_000)
        self.assertEqual(await self.credits("bob"), "10000000.0")

    async def test_reissued_and_revoked_codes_stop_working(self):
        order_id, first = await self.gift()
        second = await self.code(order_id)
        self.assertEqual((await self.claim(self.recipient, first)).json()["error"], "gift_not_found")
        self.assertIsNone(await self.shop.rotate_gift_code(order_id))
        self.assertEqual((await self.claim(self.recipient, second)).json()["error"], "gift_not_found")
        self.assertFalse((await self.buyer.get(f"/v1/shop/orders/{order_id}")).json()["gift_code_active"])
        other = await self.recipient.post(f"/v1/shop/orders/{order_id}/gift-code", headers=UI)
        self.assertEqual(other.status_code, 404)
        self.assertEqual((await self.claim(self.recipient, await self.code(order_id))).status_code, 200)
        with self.assertRaises(CheckoutError):
            await self.shop.rotate_gift_code(order_id)
        async with self.ledger.transaction() as db:
            await db.execute("SELECT kind, actor FROM token_order_events ORDER BY seq")
            self.assertEqual([tuple(row.values()) for row in await db.fetchall()], [
                ("paid", "payment"), ("code_issued", "alice"), ("code_issued", "alice"),
                ("code_revoked", "operator"), ("code_issued", "alice"), ("claimed", "bob"),
            ])

    async def test_refund_before_claim_cancels_the_gift(self):
        order_id, code = await self.gift()
        # The processor has refunded, but its notice has not arrived yet.
        notice = await self.shop.provider_transition(order_id, "refunded")
        self.assertEqual((await self.claim(self.recipient, code)).json()["error"], "gift_unavailable")
        await self.shop.deliver(notice)
        self.assertEqual((await self.claim(self.recipient, code)).json()["error"], "gift_unavailable")
        self.assertEqual(await self.grants(), [])
        self.assertEqual((await self.shop.pilot_report())["funding"]["checkout_tenths"], 0)
        await self.assert_reconciled()

    async def test_refund_racing_a_claim_ends_refunded_without_spendable_credits(self):
        order_id, code = await self.gift()
        claim, _ = await asyncio.gather(self.claim(self.recipient, code), self.move(order_id, "refunded"))
        self.assertIn(claim.status_code, (200, 409))
        view = (await self.buyer.get(f"/v1/shop/orders/{order_id}")).json()
        self.assertEqual(view["gift_status"], "refunded")
        self.assertEqual(await self.credits("bob"), "0.0")
        await self.assert_reconciled()

    async def test_refund_after_partial_use_reverses_only_the_recipients_unspent_credits(self):
        order_id, code = await self.gift()
        await self.claim(self.recipient, code)
        await self.ledger.grant("bob", "own", 50)
        operation = (await self.ledger.claim("bob", "held", b"fixture", uuid4().hex)).row
        await self.ledger.reserve(operation, RequestBudget(input_tokens=1000, max_output_tokens=200),
                                  model="local-fake", settings_version="mock-v1")
        self.assertTrue((await self.ledger.dispatch(operation)).won)
        await self.move(order_id, "refunded")
        await self.ledger.finish(operation, usage=Usage(input_tokens=1000, cached_input_tokens=0, output_tokens=25))
        self.assertEqual(await self.credits("bob"), "5.0")
        row = (await self.shop.audit())["orders"][0]
        self.assertEqual((row["claimed_by"], row["spent_tenths"], row["held_tenths"], row["reversed_tenths"]),
                         ("bob", 11_250, 0, 100_000_000 - 11_250))
        await self.assert_reconciled()

    async def test_dispute_holds_the_gift_before_and_after_the_claim(self):
        order_id, code = await self.gift()
        await self.move(order_id, "disputed")
        self.assertEqual((await self.claim(self.recipient, code)).json()["error"], "gift_unavailable")
        await self.move(order_id, "paid")
        self.assertEqual((await self.claim(self.recipient, code)).status_code, 200)
        await self.move(order_id, "disputed")
        self.assertEqual(await self.credits("bob"), "0.0")
        await self.assert_reconciled()
        await self.move(order_id, "paid")
        self.assertEqual(await self.credits("bob"), "10000000.0")
        await self.assert_reconciled()

    async def test_gift_sales_switch_and_limits_are_separate_from_self_use(self):
        _, code = await self.gift()
        self.assertEqual((await self.buy(self.buyer, key="gift")).json()["error"], "idempotency_conflict")
        again = await self.buy(self.buyer, key="second-gift", checkout_type="gift")
        self.assertEqual(again.json()["error"], "pack_purchase_limit")
        self.assertEqual((await self.buy(self.buyer, key="own")).status_code, 201)
        await self.shop.set_gifts_enabled(False)
        self.assertFalse((await self.buyer.get("/v1/pricing")).json()["gifts_enabled"])
        closed = await self.buy(self.recipient, checkout_type="gift")
        self.assertEqual((closed.status_code, closed.json()["error"]), (503, "gifts_unavailable"))
        self.assertEqual((await self.claim(self.recipient, code)).status_code, 200)

    async def test_unclaimed_gifts_count_against_the_pilot_funding(self):
        await self.ledger.configure_platform(budget=1_000_000_000)
        _, code = await self.gift()
        for _ in ("ready", "claimed"):
            blocked = await self.buy(self.buyer, key="own")
            self.assertEqual(blocked.json()["error"], "pilot_funding_unavailable")
            await self.claim(self.recipient, code)

    async def test_claim_attempts_are_rate_limited_and_bad_codes_grant_nothing(self):
        _, code = await self.gift()
        for bad in ("", "gift_", code[:-1], "gift_" + "A" * 43):
            self.assertEqual((await self.claim(self.recipient, bad)).status_code, 404)
        self.traffic.limited.add("_claim:bob")
        limited = await self.claim(self.recipient, code)
        self.assertEqual((limited.status_code, limited.headers["Retry-After"]), (429, "2"))
        self.assertEqual(await self.grants(), [])

    async def test_migration_can_run_again_on_a_ledger_with_gifts(self):
        await self.gift()
        async def constraints():
            async with self.ledger.transaction() as db:
                await db.execute("SELECT conname FROM pg_constraint WHERE conrelid = 'token_orders'::regclass ORDER BY 1")
                return [row["conname"] for row in await db.fetchall()]
        before = await constraints()
        await self.ledger.migrate()
        self.assertEqual(await constraints(), before)


class BonusTest(ShopCase):
    TWO_MILLION = 20_000_000  # tenths
    CALL = 11_250  # tenths charged by settle()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # What an operator does before repeat sales: a pack that can be bought again, and room for the orders.
        packs = json.loads(DEFAULT_CATALOG.read_text())
        packs["packs"][0]["published"] = False
        packs["packs"].append(dict(packs["packs"][0], version=2, published=True, max_purchases_per_workspace=None))
        packs["packs"][2]["published"] = True  # "small", which the campaign does not cover
        await self.shop.publish(Catalog.model_validate_json(json.dumps(packs)))
        await self.shop.set_sales_limits(50, 10)
        await self.shop.start_bonus("day30", "standard", 500_000, 2_000_000)

    async def reserve(self, workspace, key):
        operation = (await self.ledger.claim(workspace, key, b"fixture", uuid4().hex)).row
        await self.ledger.reserve(operation, RequestBudget(input_tokens=1000, max_output_tokens=200),
                                  model="local-fake", settings_version="mock-v1")
        self.assertTrue((await self.ledger.dispatch(operation)).won)
        return operation

    async def settle(self, operation):
        await self.ledger.finish(operation, usage=Usage(input_tokens=1000, cached_input_tokens=0, output_tokens=25))

    async def used(self, workspace, remaining):
        """A workspace with one successful call and this many credit tenths left."""
        await self.ledger.grant(workspace, "earlier", self.CALL + remaining)
        # The hold needs more than the final charge.
        await self.ledger.grant(workspace, "working-capital", 20_000 - self.CALL)
        await self.settle(await self.reserve(workspace, "earlier-call"))
        async with self.ledger.transaction() as db:
            await self.ledger.workspace_lock(db, workspace)
            await db.execute("SELECT id FROM token_grants WHERE workspace = %s AND reference = 'working-capital'", (workspace,))
            await self.ledger.grant_state_locked(db, workspace, (await db.fetchone())["id"], "revoked")
        async with self.ledger.transaction() as db:
            await db.execute("SELECT SUM(granted_tenths - spent_tenths - reversed_tenths) AS n FROM token_grants WHERE workspace = %s",
                             (workspace,))
            self.assertEqual((await db.fetchone())["n"], remaining)

    async def order(self, workspace, key="next", checkout_type="self"):
        return (await self.shop.checkout(workspace, key, "standard", 2, checkout_type))[0]

    async def bonus_grants(self, workspace):
        async with self.ledger.transaction() as db:
            await db.execute("""
                SELECT granted_tenths, spent_tenths, reversed_tenths, state FROM token_grants
                WHERE workspace = %s AND reference LIKE 'bonus:%%'
            """, (workspace,))
            return [tuple(row.values()) for row in await db.fetchall()]

    async def test_who_qualifies(self):
        await self.used("empty", 0)
        await self.used("exact", self.TWO_MILLION)
        await self.used("above", self.TWO_MILLION + 1)
        await self.ledger.grant("no-call", "earlier", 10)
        for workspace, credits in (("empty", 500_000), ("exact", 500_000), ("above", 0), ("no-call", 0), ("new", 0)):
            with self.subTest(workspace=workspace):
                offer = await self.shop.bonus_offer(workspace)
                self.assertEqual(offer["bonus_credits"] if offer else 0, credits)
                order = await self.order(workspace)
                self.assertEqual((order["bonus_credits"], order["credits"]), (credits, 10_000_000))
        await self.used("other-pack", 0)
        self.assertEqual((await self.shop.checkout("other-pack", "next", "small", 1))[0]["bonus_credits"], 0)
        eligible = {row["workspace"]: row["remaining_tenths"] for row in (await self.shop.bonus_report("day30"))["workspaces"]}
        self.assertEqual((eligible["exact"], eligible["above"]), (self.TWO_MILLION, self.TWO_MILLION + 1))

    async def test_a_hold_or_a_dispute_does_not_make_a_workspace_qualify(self):
        await self.used("alice", self.TWO_MILLION + 5_000)
        operation = await self.reserve("alice", "open-call")
        self.assertEqual(await self.credits("alice"), "1998500.0")
        self.assertIsNone(await self.shop.bonus_offer("alice"))
        self.assertEqual((await self.order("alice"))["bonus_credits"], 0)
        await self.settle(operation)
        self.assertIsNotNone(await self.shop.bonus_offer("alice"))

        first = await self.order("bob", "first")
        await self.move(first["id"], "paid")
        await self.settle(await self.reserve("bob", "call"))
        await self.move(first["id"], "disputed")
        self.assertEqual(await self.credits("bob"), "0.0")
        self.assertIsNone(await self.shop.bonus_offer("bob"))

    async def test_racing_orders_and_replayed_notices_grant_one_bonus(self):
        await self.used("alice", 0)
        orders = await asyncio.gather(*(self.order("alice", f"cart-{i}") for i in range(3)))
        self.assertEqual(sorted(order["bonus_credits"] for order in orders), [0, 0, 500_000])
        notices = [await self.shop.provider_transition(order["id"], "paid") for order in orders]
        await asyncio.gather(*(self.shop.deliver(notice) for notice in notices * 3))
        self.assertEqual(await self.credits("alice"), "30500000.0")
        self.assertEqual(await self.bonus_grants("alice"), [(5_000_000, 0, 0, "active")])
        self.assertIsNone(await self.shop.bonus_offer("alice"))
        await self.assert_reconciled()

    async def test_an_existing_bonus_never_blocks_a_paid_order(self):
        await self.used("alice", 0)
        order = await self.order("alice")
        async with self.ledger.transaction() as db:
            await self.ledger.workspace_lock(db, "alice")
            await self.ledger.grant_locked(db, "alice", "bonus:day30", 5_000_000)
        await self.move(order["id"], "paid")
        self.assertEqual(await self.credits("alice"), "10500000.0")
        self.assertEqual({row["problem"] for row in (await self.shop.audit())["discrepancies"]},
                         {"missing_bonus", "orphaned_bonus_grant"})
        with self.assertRaises(ValueError):
            await self.ledger.grant("bob", "bonus:day30", 5_000_000)

    async def test_refund_before_and_after_partial_use(self):
        await self.used("alice", 0)
        order = await self.order("alice")
        await self.move(order["id"], "paid")
        await self.move(order["id"], "refunded")
        self.assertEqual(await self.bonus_grants("alice"), [(5_000_000, 0, 5_000_000, "revoked")])
        # The bonus was given once. Buying again after the refund does not give another.
        self.assertEqual((await self.order("alice", "again"))["bonus_credits"], 0)

        await self.used("bob", 0)
        order = await self.order("bob")
        await self.move(order["id"], "paid")
        async with self.ledger.transaction() as db:
            # Fixture: the paid pack is used up except for 1,000 tenths, so the next call reaches the bonus.
            await db.execute("UPDATE token_grants SET granted_tenths = 1000 WHERE workspace = 'bob' AND reference LIKE 'order:%'")
        await self.settle(await self.reserve("bob", "into-the-bonus"))
        self.assertEqual(await self.bonus_grants("bob"), [(5_000_000, self.CALL - 1_000, 0, "active")])
        operation = await self.reserve("bob", "open-during-refund")
        await self.move(order["id"], "refunded")
        await self.settle(operation)
        spent = 2 * self.CALL - 1_000
        self.assertEqual(await self.bonus_grants("bob"), [(5_000_000, spent, 5_000_000 - spent, "revoked")])
        self.assertEqual(await self.credits("bob"), "0.0")
        bonus = (await self.shop.bonus_report("day30"))["bonus"]
        self.assertEqual((bonus["granted"], bonus["used"], bonus["refunded"], bonus["unused_tenths"]), (2, 1, 2, 0))
        self.assertEqual((bonus["spent_on_refunded_orders_tenths"], bonus["reversed_tenths"]), (spent, 10_000_000 - spent))

    async def test_a_dispute_freezes_the_bonus_with_its_order(self):
        await self.used("alice", 0)
        order = await self.order("alice")
        await self.move(order["id"], "paid")
        await self.move(order["id"], "disputed")
        self.assertEqual(await self.credits("alice"), "0.0")
        await self.assert_reconciled()
        await self.move(order["id"], "paid")
        self.assertEqual(await self.credits("alice"), "10500000.0")
        await self.assert_reconciled()
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_grants SET state = 'frozen' WHERE reference = 'bonus:day30'")
        self.assertEqual((await self.shop.audit())["discrepancies"][0]["problem"], "bonus_state_mismatch")
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_orders SET bonus_credits = 1 WHERE id = %s", (order["id"],))
        self.assertEqual((await self.shop.audit())["discrepancies"][0]["problem"], "bonus_terms_mismatch")
        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_grants SET granted_tenths = 10, state = 'active' WHERE reference = 'bonus:day30'")
        self.assertEqual((await self.shop.audit())["discrepancies"][0]["problem"], "offer_snapshot_mismatch")

    async def test_stopping_the_offer_keeps_the_terms_of_open_checkouts(self):
        for workspace in ("alice", "bob", "carol"):
            await self.used(workspace, 0)
        kept, lapsed = await self.order("alice"), await self.order("bob")
        await self.shop.stop_bonus()
        self.assertIsNone(await self.shop.bonus_offer("carol"))
        self.assertEqual((await self.order("carol"))["bonus_credits"], 0)
        self.assertEqual((await self.order("alice"))["id"], kept["id"])
        await self.move(kept["id"], "paid")
        self.assertEqual(await self.credits("alice"), "10500000.0")

        async with self.ledger.transaction() as db:
            await db.execute("UPDATE token_orders SET expires_at = now() - interval '1 minute' WHERE id = %s", (lapsed["id"],))
        await self.shop.start_bonus("day30", "standard", 500_000, 2_000_000)
        self.assertEqual((await self.order("bob", "after-expiry"))["bonus_credits"], 500_000)
        for changed in (("day30", "standard", 1, 2_000_000), ("day30", "standard", 500_000, 1),
                        ("other", "trial", 500_000, 2_000_000), ("Bad name", "standard", 1, 1), ("other", "standard", 0, 1)):
            with self.assertRaises(ValueError):
                await self.shop.start_bonus(*changed)
        await self.assert_reconciled()

    async def test_the_bonus_is_funded_and_only_for_self_use(self):
        await self.used("alice", 0)
        await self.shop.set_gifts_enabled(True)
        self.assertEqual((await self.order("alice", "gift", "gift"))["bonus_credits"], 0)
        funds = (await self.shop.pilot_report())["funding"]
        needed = funds["budget_nanos"] - funds["available_for_new_sales_nanos"] + 105_000_000 * 10
        await self.ledger.configure_platform(budget=needed - 1)
        with self.assertRaises(CheckoutError) as refused:
            await self.order("alice")
        self.assertEqual(refused.exception.body["error"], "pilot_funding_unavailable")
        await self.ledger.configure_platform(budget=needed)
        order = await self.order("alice")
        for status in ("open", "paid"):
            self.assertEqual((await self.shop.pilot_report())["funding"]["available_for_new_sales_nanos"], 0, status)
            await self.move(order["id"], "paid")

    async def test_buyer_sees_the_offer_and_the_operator_can_repeat_the_report(self):
        await self.used("alice", 0)
        alice, bob = await self.client(self.alice), await self.client(self.bob)
        first = await self.order("bob", "first")
        await self.move(first["id"], "paid")
        for _ in range(2):
            self.assertEqual((await alice.get("/v1/shop/bonus")).json()["bonus"],
                             {"campaign": "day30", "package_id": "standard", "bonus_credits": 500_000})
        self.assertIsNone((await bob.get("/v1/shop/bonus")).json()["bonus"])
        self.assertEqual((await (await self.client()).get("/v1/shop/bonus")).status_code, 401)
        order = (await self.buy(alice, version=2)).json()
        self.assertEqual((order["credits"], order["bonus_credits"], order["amount_minor"]), (10_000_000, 500_000, 499))
        await alice.post(order["checkout_url"] + "/pay", json={"outcome": "paid"}, headers=UI)
        self.assertEqual(await self.credits("alice"), "10500000.0")
        self.assertEqual((await alice.get("/v1/shop/orders")).json()["orders"][0]["bonus_credits"], 500_000)
        await self.move((await self.order("bob", "second"))["id"], "paid")

        report = await self.shop.bonus_report("day30")
        self.assertEqual(await self.shop.bonus_report("day30"), report)
        self.assertEqual((report["campaign"]["offers_shown"], report["campaign"]["on_offer"]), (1, True))
        self.assertEqual((report["bonus"]["checkouts"], report["bonus"]["granted"], report["bonus"]["unused_tenths"]),
                         (1, 1, 5_000_000))
        self.assertEqual([(row["kind"], row["orders"], row["revenue_minor"]) for row in report["paid_self_orders"]],
                         [("bonus:day30", 1, 499), ("first", 1, 499), ("repeat", 1, 499)])
        self.assertEqual([(row["workspace"], row["activated"], row["taken"], row["eligible"]) for row in report["workspaces"]],
                         [("alice", True, True, False), ("bob", False, False, False)])
        with self.assertRaises(CheckoutError):
            await self.shop.bonus_report("unknown")
        await self.ledger.migrate()
        self.assertEqual(await self.shop.bonus_report("day30"), report)
        await self.assert_reconciled()


class OperationsTest(ShopCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.api_key = self.keys.issue("alice")[1]

    async def text(self, client, key, cap=16):
        return await client.post("/v1/text", json={"input": "one two three", "max_output_tokens": cap}, headers={
            "Authorization": f"Bearer {self.api_key}", "Idempotency-Key": key,
        })

    async def sql(self, statement, *values):
        async with self.ledger.transaction() as db:
            await db.execute(statement, values)
            return await db.fetchall() if db.description else None

    async def test_buyer_sets_a_lower_daily_limit_that_stops_generation(self):
        alice = await self.client(self.alice)
        await self.ledger.grant("alice", "pack", 100_000_000)
        path = "/v1/shop/daily-limit"
        self.assertEqual((await (await self.client()).put(path, json={"credits": 1}, headers=UI)).status_code, 401)
        self.assertEqual((await alice.put(path, json={"credits": 1})).status_code, 403)
        for credits in (-1, 10_000_001, 1.5, "5", None):
            self.assertEqual((await alice.put(path, json={"credits": credits}, headers=UI)).status_code, 400, credits)
        saved = await alice.put(path, json={"credits": 100}, headers=UI)
        self.assertEqual(saved.json()["effective_utc_day"], datetime.now(UTC).date().isoformat())
        first = await self.text(alice, "first")
        self.assertEqual(first.status_code, 200, first.text)
        calls = self.provider.generation_calls
        stopped = await self.text(alice, "second")
        self.assertEqual((stopped.status_code, stopped.json()["error"]), (429, "daily_credit_limit"))
        self.assertEqual(self.provider.generation_calls, calls)
        later = await alice.put(path, json={"credits": 0}, headers=UI)
        self.assertEqual(later.json()["effective_utc_day"], (datetime.now(UTC).date() + timedelta(days=1)).isoformat())
        self.assertEqual((await self.ledger.balance("bob"))["daily_credit_limit"], "10000000.0")

    async def test_low_balance_starts_at_a_fifth_of_the_pack(self):
        self.assertFalse((await self.ledger.balance("alice"))["low_balance"])
        await self.ledger.grant("alice", "pack", 1_000)
        for spent, low in ((799, False), (800, True), (1_000, True)):
            await self.sql("UPDATE token_grants SET spent_tenths = %s", spent)
            self.assertEqual((await self.ledger.balance("alice"))["low_balance"], low, spent)

    async def test_usage_export_holds_one_month_of_one_workspace(self):
        alice = await self.client(self.alice)
        await self.ledger.grant("alice", "pack", 100_000_000)
        await self.ledger.grant("bob", "pack", 100_000_000)
        self.traffic.limited.add("alice")
        self.assertEqual((await self.text(alice, "refused")).status_code, 429)
        self.traffic.limited.clear()
        ids = [(await self.text(alice, f"r{i}")).json()["request_id"] for i in range(3)]
        await self.sql("INSERT INTO token_days (workspace, day, limit_tenths) VALUES (%s,%s,0), (%s,%s,0)",
                       "alice", date(2025, 12, 31), "alice", date(2026, 1, 1))
        await self.sql("UPDATE token_requests SET day = %s WHERE id = %s", date(2025, 12, 31), ids[0])
        await self.sql("UPDATE token_requests SET day = %s WHERE id = %s", date(2026, 1, 1), ids[1])

        async def export(month):
            response = await alice.get("/v1/shop/usage.csv", params={"month": month})
            self.assertEqual(response.headers["content-type"], "text/csv; charset=utf-8")
            return list(csv.DictReader(response.text.splitlines()))

        self.assertEqual([row["request_id"] for row in await export("2025-12")], [ids[0]])
        [row] = await export("2026-01")
        receipt = (await self.ledger.get("alice", ids[1]))["response"]
        self.assertEqual((row["request_id"], row["state"], row["input_tokens"], row["credits_charged"]),
                         (ids[1], "settled", "3", receipt["credits_charged"]))
        self.assertNotIn("supplier_spent_usd_nanos", row)
        self.assertEqual([row["request_id"] for row in await export("")], [ids[2]])
        for month in ("2026-13", "2026-1", "x"):
            self.assertEqual((await alice.get("/v1/shop/usage.csv", params={"month": month})).status_code, 400, month)
        self.assertEqual((await (await self.client()).get("/v1/shop/usage.csv")).status_code, 401)
        bob = await self.client(self.bob)
        self.assertEqual(len((await bob.get("/v1/shop/usage.csv")).text.splitlines()), 1)

        lines = [line async for line in usage_csv(self.ledger.billing(*month_range("2026-01")), operator=True)]
        [row] = csv.DictReader(lines)
        self.assertEqual((row["workspace"], int(row["supplier_spent_usd_nanos"])),
                         ("alice", round(float(row["credits_charged"]) * 100)))

    async def test_usage_export_reads_every_page(self):
        await self.ledger.grant("alice", "pack", 1)
        day = date(2026, 2, 28)
        await self.sql("INSERT INTO token_days (workspace, day, limit_tenths) VALUES ('alice', %s, 0)", day)
        await self.sql("""
            INSERT INTO token_requests (id, workspace, idem, fingerprint, owner, state, day)
            SELECT 'r' || n, 'alice', n, '', '', 'released', %s FROM generate_series(1, 2001) n
        """, day)
        rows = [row["id"] async for row in self.ledger.billing(*month_range("2026-02"), "alice")]
        self.assertEqual(rows, [f"r{n}" for n in range(2001, 0, -1)])

    async def test_order_export_uses_utc_months(self):
        alice = await self.client(self.alice)
        order = (await self.buy(alice)).json()
        await self.move(order["id"], "paid")
        for created, month, other in (("2026-01-01T00:00:00Z", "2026-01", "2025-12"),
                                      ("2026-01-31T23:59:59Z", "2026-01", "2026-02")):
            await self.sql("UPDATE token_orders SET created_at = %s", created)
            [row] = csv.DictReader([line async for line in orders_csv(self.ledger, *month_range(month))])
            self.assertEqual((row["id"], row["state"], row["amount_minor"], row["currency"], row["created_at"]),
                             (order["id"], "paid", "499", "USD", created))
            self.assertEqual(len([line async for line in orders_csv(self.ledger, *month_range(other))]), 1)

    async def test_refused_requests_are_deleted_after_a_day_and_billed_ones_stay(self):
        alice = await self.client(self.alice)
        await self.ledger.grant("alice", "pack", 100_000_000)
        settled = (await self.text(alice, "settled")).json()["request_id"]
        self.traffic.limited.add("alice")
        old = (await self.text(alice, "old")).json()["request_id"]
        await self.sql("UPDATE token_requests SET created_at = created_at - interval '25 hours'")
        new = (await self.text(alice, "new")).json()["request_id"]
        await self.ledger.recover()
        self.assertEqual({row["id"] for row in await self.sql("SELECT id FROM token_requests")}, {settled, new})
        self.traffic.limited.clear()
        retried = await self.text(alice, "old")
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertNotEqual(retried.json()["request_id"], old)
        await self.assert_reconciled()

    async def test_alerts_name_what_needs_the_operator(self):
        alice = await self.client(self.alice)
        await self.ledger.grant("alice", "pack", 100_000_000)
        await self.text(alice, "fine")
        self.assertEqual((await self.shop.alerts())["alerts"], [])

        async def expect(*names):
            report = await self.shop.alerts()
            self.assertEqual((report["ok"], report["alerts"]), (False, list(names)))

        order = (await self.buy(alice)).json()
        await self.shop.provider_transition(order["id"], "paid")
        self.assertTrue((await self.shop.alerts())["ok"])
        await self.sql("UPDATE token_orders SET created_at = created_at - interval '6 minutes'")
        await expect("payment_not_credited")
        await self.shop.replay_pending()
        await self.ledger.configure_platform(paused=True)
        await expect("generation_paused")
        await self.ledger.configure_platform(paused=False, budget=1_000)
        await expect("supplier_budget_low")
        await self.ledger.configure_platform(budget=20_000_000_000)

        self.provider.outcome = "failed"
        for i in range(3):
            self.assertTrue((await self.shop.alerts())["ok"], i)
            await self.text(alice, f"bad{i}")
        await expect("provider_errors")
        await self.sql("UPDATE token_requests SET created_at = created_at - interval '16 minutes'")
        self.assertTrue((await self.shop.alerts())["ok"])
        self.provider.outcome = "uncertain"
        await self.text(alice, "unknown")
        await expect("supplier_cost_unreconciled")
        await self.sql("UPDATE token_requests SET response = %s WHERE state = 'settled'", '{"error":"limiter_unverified"}')
        await self.sql("UPDATE token_requests SET created_at = clock_timestamp() WHERE state = 'settled'")
        await self.sql("UPDATE token_grants SET spent_tenths = spent_tenths + 1 WHERE reference = 'pack'")
        await expect("ledger_mismatch", "limiter_failures", "supplier_cost_unreconciled")
