"""Sprint 1 gateway contracts, including a real gRPC transport."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from fastapi.testclient import TestClient
import grpc

from rltoken.api import DEFAULT_CATALOG, create_app
from rltoken.fake_provider import FakeProvider
from rltoken.gateway import MAX_BODY_BYTES, TextGateway
from rltoken.keys import WorkspaceKeys
from rltoken.limiter import check_contract, open_limiter


BODY = {"input": "A private example prompt", "max_output_tokens": 20}


class PausedProvider(FakeProvider):
    def __init__(self):
        super().__init__()
        self.started = Event()
        self.release = Event()

    async def generate(self, text, budget):
        self.started.set()
        await asyncio.to_thread(self.release.wait, 2)
        return await super().generate(text, budget)


class FakeGrpcLimiter:
    def __init__(self):
        method, request_type, self.response_type, reasons = check_contract()
        self.reasons = {name: number for number, name in reasons.items()}
        self.reason = "REASON_OK"
        self.allowed = True
        self.retry_after_ms = 0
        self.failure = None
        self.hold = None
        self.calls = []
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.server = grpc.server(self.pool)
        service, operation = method.lstrip("/").split("/")
        handler = grpc.unary_unary_rpc_method_handler(
            self.check,
            request_deserializer=request_type.FromString,
            response_serializer=self.response_type.SerializeToString,
        )
        self.server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(service, {operation: handler}),))
        self.address = f"127.0.0.1:{self.server.add_insecure_port('127.0.0.1:0')}"
        self.server.start()

    def check(self, request, context):
        self.calls.append((request, dict(context.invocation_metadata())))
        if self.hold is not None:
            self.hold.wait(1)
        if self.failure is not None:
            context.abort(self.failure, "internal limiter detail")
        return self.response_type(
            allowed=self.allowed, reason=self.reasons[self.reason], retry_after_ms=self.retry_after_ms,
        )

    def close(self):
        if self.hold is not None:
            self.hold.set()
        self.server.stop(0).wait()
        self.pool.shutdown(wait=True)


class TextGatewayTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "keys.db"
        self.keys = WorkspaceKeys(self.path)
        self.alice_id, self.alice = self.keys.issue("alice")
        _, self.bob = self.keys.issue("bob")
        self.traffic = FakeGrpcLimiter()
        self.addCleanup(self.traffic.close)
        self.provider = FakeProvider()
        self.max_in_flight = 4
        self.provider_timeout = 2

        @asynccontextmanager
        async def gateway_context():
            async with open_limiter(self.traffic.address, "demo", 0.2, "test-check-key") as limiter:
                self.gateway = TextGateway(
                    self.keys, limiter, self.provider, max_in_flight=self.max_in_flight,
                    provider_timeout=self.provider_timeout,
                )
                yield self.gateway

        self.app = create_app(DEFAULT_CATALOG, gateway_context=gateway_context)

    def submit(self, client, secret=None, key="test-idempotency", body=None, **extra):
        return client.post("/v1/text", json=BODY if body is None else body, headers={
            "Authorization": f"Bearer {self.alice if secret is None else secret}",
            "Idempotency-Key": key,
            **extra,
        })

    def test_success_replay_conflict_and_private_telemetry(self):
        with TestClient(self.app) as client, self.assertLogs("uvicorn.error.rltoken") as logs:
            first = self.submit(client, **{"X-Workspace-Id": "bob"})
            repeated = self.submit(client)
            conflict = self.submit(client, body=BODY | {"max_output_tokens": 21})
            self.assertEqual((first.status_code, repeated.status_code, conflict.status_code), (200, 200, 409))
            receipt = first.json()
            self.assertEqual(receipt["request_id"], repeated.json()["request_id"])
            self.assertEqual(receipt["request_id"], first.headers["X-Request-ID"])
            self.assertEqual(first.headers["Cache-Control"], "no-store")
            self.assertTrue(receipt["text_available"])
            self.assertFalse(repeated.json()["text_available"])
            self.assertNotIn("text", repeated.json())
            self.assertEqual(receipt["credits_held_estimate"], "104.0")
            self.assertEqual(receipt["credits_charged_estimate"], "44.0")
            self.assertEqual(receipt["usage"], {"input_tokens": 4, "cached_input_tokens": 0, "output_tokens": 8})
            self.assertEqual(self.provider.generation_calls, 1)
            self.assertEqual(self.provider.count_calls, 1)

        rpc, metadata = self.traffic.calls[0]
        self.assertEqual(len(self.traffic.calls), 1)
        self.assertEqual((rpc.key, rpc.rule, rpc.cost, rpc.request_id), ("text:alice", "demo", 1, receipt["request_id"]))
        self.assertEqual(metadata["x-api-key"], "test-check-key")
        self.assertNotIn(self.alice, str(metadata))
        self.assertTrue(all(BODY["input"] not in line and self.alice not in line for line in logs.output))

    def test_revocation_and_workspace_isolation(self):
        with TestClient(self.app) as client:
            first = self.submit(client).json()
            replacement_id, replacement = self.keys.issue("alice")
            self.assertTrue(self.keys.revoke(self.alice_id))
            self.assertEqual(self.submit(client).status_code, 401)
            self.assertEqual(self.submit(client, secret=replacement).json()["request_id"], first["request_id"])
            self.assertEqual(client.get(
                first["status_url"], headers={"Authorization": f"Bearer {self.bob}"},
            ).status_code, 404)
            read = client.get(first["status_url"], headers={"Authorization": f"Bearer {replacement}"})
            self.assertEqual(read.status_code, 200)
            self.assertNotIn("text", read.json())
            self.assertEqual(self.submit(client, secret=self.bob).status_code, 200)

        self.assertEqual([call.key for call, _ in self.traffic.calls], ["text:alice", "text:bob"])
        with closing(sqlite3.connect(self.path)) as database:
            digest, revoked = database.execute(
                "SELECT digest, revoked FROM workspace_keys WHERE id = ?", (replacement_id,)
            ).fetchone()
            self.assertRegex(digest, r"^[a-f0-9]{64}$")
            self.assertEqual(revoked, 0)
        self.assertNotIn(replacement.encode(), self.path.read_bytes())

    def test_scripted_cached_usage_is_metered_after_the_limiter_allows(self):
        self.provider = FakeProvider(input_count=1_000, cached_input=200, output="mock " * 250)
        with TestClient(self.app) as client:
            result = self.submit(client, body=BODY | {"max_output_tokens": 500})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["credits_held_estimate"], "3500.0")
        self.assertEqual(result.json()["credits_charged_estimate"], "2070.0")
        self.assertEqual(result.json()["usage"]["cached_input_tokens"], 200)

    def test_invalid_requests_never_reach_dependencies(self):
        with TestClient(self.app) as client:
            no_auth = client.post("/v1/text", json=BODY)
            self.assertEqual(no_auth.status_code, 401)
            self.assertEqual(no_auth.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(self.submit(client, secret="unknown").status_code, 401)
            for key in ("", "bad key", "x" * 129):
                with self.subTest(key=key):
                    self.assertEqual(self.submit(client, key=key).status_code, 400)
            for change in ({"input": " \t"}, {"model": "other"}, {"max_output_tokens": "20"}, {"max_output_tokens": 1025}):
                with self.subTest(change=change):
                    self.assertEqual(self.submit(client, body=BODY | change).status_code, 400)
            headers = {"Authorization": f"Bearer {self.alice}", "Idempotency-Key": "bad-body"}
            self.assertEqual(client.post("/v1/text", content="{}", headers=headers).status_code, 415)
            headers["Content-Type"] = "application/json"
            self.assertEqual(client.post("/v1/text", content="{", headers=headers).status_code, 400)
            self.assertEqual(client.post("/v1/text", content="x" * (MAX_BODY_BYTES + 1), headers=headers).status_code, 413)
        self.assertEqual(self.traffic.calls, [])
        self.assertEqual(self.provider.count_calls, 0)
        self.assertEqual(self.provider.generation_calls, 0)

    def test_limiter_application_decisions_fail_closed(self):
        cases = [
            ("REASON_RATE_LIMITED", False, 429),
            ("REASON_QUOTA_EXHAUSTED", False, 429),
            ("REASON_SUSPENDED", False, 403),
            ("REASON_UNAVAILABLE", False, 503),
            ("REASON_UNVERIFIED", True, 503),
            ("REASON_OVERAGE", True, 503),
            ("REASON_UNSPECIFIED", True, 503),
            ("REASON_OK", False, 503),
        ]
        with TestClient(self.app) as client:
            for index, (reason, allowed, expected) in enumerate(cases):
                with self.subTest(reason=reason, allowed=allowed):
                    self.traffic.reason = reason
                    self.traffic.allowed = allowed
                    self.traffic.retry_after_ms = 1250
                    response = self.submit(client, key=f"check-{index}")
                    self.assertEqual(response.status_code, expected)
                    if expected == 429:
                        self.assertEqual(response.headers["Retry-After"], "2")
        self.assertEqual(self.provider.count_calls, 0)
        self.assertEqual(self.provider.generation_calls, 0)

    def test_rpc_deadline_and_recovery_use_same_request_id(self):
        self.traffic.hold = Event()
        with TestClient(self.app) as client:
            timed_out = self.submit(client)
            self.assertEqual(timed_out.status_code, 503)
            self.assertEqual(self.provider.generation_calls, 0)
            self.traffic.hold.set()
            self.traffic.failure = grpc.StatusCode.RESOURCE_EXHAUSTED
            overloaded = self.submit(client)
            self.assertEqual(overloaded.status_code, 503)
            self.assertNotIn("internal limiter detail", overloaded.text)
            self.traffic.failure = None
            recovered = self.submit(client)
            self.assertEqual(recovered.status_code, 200)
            self.assertEqual(recovered.json()["request_id"], timed_out.json()["request_id"])
        self.assertEqual(len(self.traffic.calls), 3)
        self.assertEqual(self.provider.generation_calls, 1)

    def test_count_failure_and_token_cap_stop_generation(self):
        self.provider = FakeProvider("count_error")
        with TestClient(self.app) as client:
            unavailable = self.submit(client)
            self.assertEqual(unavailable.status_code, 503)
            self.assertEqual(unavailable.json()["error"], "count_unavailable")
            self.provider.outcome = "ok"
            oversized = self.submit(client, key="oversized", body=BODY | {"input": "word " * 8193})
            self.assertEqual(oversized.status_code, 413)
            self.assertEqual(oversized.json()["error"], "input_too_large")
        self.assertEqual(self.provider.generation_calls, 0)

    def test_uncertain_or_definite_failure_remains_one_attempt(self):
        self.provider_timeout = 0.05
        with TestClient(self.app) as client:
            for outcome, delay, status, state in (
                ("uncertain", 0, 202, "uncertain"),
                ("failed", 0, 503, "failed"),
                ("ok", 0.2, 202, "uncertain"),
            ):
                with self.subTest(outcome=outcome, delay=delay):
                    self.provider.outcome, self.provider.delay = outcome, delay
                    first = self.submit(client, key=outcome)
                    retry = self.submit(client, key=outcome)
                    self.assertEqual((first.status_code, retry.status_code), (status, status))
                    self.assertEqual(first.json()["state"], state)
                    self.assertEqual(first.json()["request_id"], retry.json()["request_id"])
                    if status == 202:
                        self.assertEqual(first.headers["Location"], first.json()["status_url"])
        self.assertEqual(self.provider.generation_calls, 3)

    def test_concurrent_replay_reads_pending_and_new_work_is_bounded(self):
        provider = PausedProvider()
        self.provider = provider
        self.max_in_flight = 1
        with TestClient(self.app) as client, ThreadPoolExecutor(max_workers=1) as threads:
            first = threads.submit(self.submit, client)
            try:
                self.assertTrue(provider.started.wait(2))
                pending = self.submit(client)
                self.assertEqual(pending.status_code, 202)
                self.assertEqual(self.submit(client, key="separate").json()["error"], "gateway_busy")
                self.assertEqual(len(self.traffic.calls), 1)
            finally:
                provider.release.set()
            self.assertEqual(first.result().status_code, 200)
            self.assertEqual(provider.generation_calls, 1)
            self.assertEqual(self.submit(client, key="separate").status_code, 200)

    def test_unconfigured_gateway_keeps_pricing_available(self):
        @asynccontextmanager
        async def no_gateway():
            yield None

        with TestClient(create_app(DEFAULT_CATALOG, gateway_context=no_gateway)) as client:
            self.assertEqual(client.get("/v1/pricing").status_code, 200)
            self.assertEqual(self.submit(client).json()["error"], "gateway_not_configured")
