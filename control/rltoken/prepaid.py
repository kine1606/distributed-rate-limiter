"""Authenticated gateway backed by the durable test-credit ledger."""

import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import logging
import os
import re

import psycopg

from .fake_provider import GenerationUncertain, ProviderUnavailable
from .gateway import GatewayRuntime, RequestError, TextRequest, reply
from .ledger import Ledger
from .limiter import CheckDecision


LOGGER = logging.getLogger("uvicorn.error.rltoken")
PENDING = {"preflight", "reserved", "dispatching", "uncertain"}


def receipt_body(row, text=None):
    body = {
        "request_id": row["id"], "status_url": f"/v1/requests/{row['id']}",
        "state": row["state"], "mode": "prepaid_sandbox", **(row["response"] or {}),
    }
    if row["state"] == "settled":
        body["text_available"] = text is not None
        if text is not None:
            body["text"] = text
    return body


def prepaid_response(row, text=None):
    body = receipt_body(row, text)
    if row["state"] in PENDING:
        return reply(body, 202, {"Location": body["status_url"]})
    wait = row["retry_after"]
    return reply(body, row["http_status"] or 200, {"Retry-After": str(wait)} if wait else None)


class PrepaidGateway(GatewayRuntime):
    def __init__(self, keys, limiter, provider, ledger: Ledger, fingerprint_key: bytes, **options):
        super().__init__(keys, limiter, provider, **options)
        if len(fingerprint_key) != 32:
            raise ValueError("prepaid fingerprint key must contain 32 bytes")
        if self.provider_timeout >= ledger.lease.total_seconds():
            raise ValueError("provider deadline must be shorter than the ledger lease")
        self.ledger = ledger
        self.fingerprint_key = fingerprint_key

    async def submit(self, workspace: str, key: str, request: TextRequest, request_id: str):
        # Domain separation keeps the operation lookup independent from the body binding.
        scope = workspace.encode() + b"\0"
        idem = hmac.digest(self.fingerprint_key, b"operation\0" + scope + key.encode(), "sha256").hex()
        fingerprint = hmac.digest(
            self.fingerprint_key, b"text-v1\0" + scope + request.model_dump_json().encode(), "sha256",
        )
        try:
            claim = await self.ledger.claim(workspace, idem, fingerprint, request_id)
            row = claim.row
            request_id = row["id"]
            if claim.conflict:
                return reply({"request_id": request_id, "error": "idempotency_conflict"}, 409)
            if not claim.won:
                return prepaid_response(row)
            if self.in_flight.locked():
                return prepaid_response(await self.ledger.preflight_failure(
                    row, 503, "gateway_busy", retry_after=1,
                ))
            async with self.in_flight:
                return await self.run_prepaid(row, request)
        except psycopg.Error:
            # Commit acknowledgement can be lost. Retry with the same key and read durable state.
            LOGGER.warning("prepaid ledger unavailable for request %s", request_id)
            return reply({"request_id": request_id, "error": "ledger_unavailable",
                          "retry_same_idempotency_key": True}, 503)

    async def finish(self, operation, **outcome):
        # Finishing is idempotent. A brief lock timeout must not discard usage the provider confirmed.
        for delay in (0.1, 0.5):
            try:
                return await self.ledger.finish(operation, **outcome)
            except psycopg.OperationalError:
                await asyncio.sleep(delay)
        return await self.ledger.finish(operation, **outcome)

    async def run_prepaid(self, operation, request):
        budget = await self.preflight(operation["workspace"], operation["id"], request)
        if isinstance(budget, CheckDecision):
            return prepaid_response(await self.ledger.preflight_failure(
                operation, budget.status, budget.error, retry_after=budget.retry_after,
                retryable=budget.status != 413,
            ))
        row = await self.ledger.reserve(
            operation, budget, model=self.provider.model, settings_version=self.provider.settings_version,
        )
        if row["state"] != "reserved" or row["owner"] != operation["owner"]:
            return prepaid_response(row)
        dispatch = await self.ledger.dispatch(operation)
        if not dispatch.won:
            return prepaid_response(dispatch.row)
        try:
            result = await self.generate(request, budget)
        except ProviderUnavailable:
            row = await self.finish(operation, failure="generation_failed")
        except GenerationUncertain as failure:
            row = await self.finish(
                operation, unknown=True, provider_request_id=failure.request_id,
                provider_response_id=failure.response_id,
            )
        except TimeoutError:
            row = await self.finish(operation, unknown=True)
        else:
            row = await self.finish(
                operation, usage=result.usage, invalid_usage=result.invalid_usage,
                provider_request_id=result.provider_request_id, provider_response_id=result.provider_response_id,
            )
            return prepaid_response(row, result.text if row["state"] == "settled" else None)
        return prepaid_response(row)

    async def status(self, workspace, request_id):
        try:
            row = await self.ledger.get(workspace, request_id)
        except psycopg.Error:
            raise RequestError(503, "ledger_unavailable") from None
        if row is None:
            raise RequestError(404, "request_not_found")
        return reply(receipt_body(row))

    async def balance(self, workspace):
        try:
            fields = await self.ledger.balance(workspace)
        except psycopg.Error:
            raise RequestError(503, "ledger_unavailable") from None
        return reply({"mode": "prepaid_sandbox", **fields})

    async def usage(self, workspace, limit, before):
        try:
            rows = await self.ledger.usage(workspace, limit + 1, before)
        except psycopg.Error:
            raise RequestError(503, "ledger_unavailable") from None
        return reply({
            "items": [receipt_body(row) for row in rows[:limit]],
            "next_before": rows[limit - 1]["seq"] if len(rows) > limit else None,
        })


async def recover_periodically(ledger):
    while True:
        try:
            recovered = await ledger.recover()
        except psycopg.Error:
            LOGGER.warning("prepaid recovery could not reach the ledger")
            recovered = 0
        await asyncio.sleep(1 if recovered >= 100 else 5)


@asynccontextmanager
async def open_prepaid(dsn, keys, limiter, provider, **options):
    secret = os.environ.get("TOKEN_API_FINGERPRINT_KEY", "")
    if not re.fullmatch(r"[A-Fa-f0-9]{64}", secret):
        raise ValueError("set TOKEN_API_FINGERPRINT_KEY to a stable 64-character hex secret")
    ledger = Ledger(dsn)
    key = bytes.fromhex(secret)
    await ledger.ready(hmac.digest(key, b"ledger-key-verifier-v1", "sha256"))
    gateway = PrepaidGateway(keys, limiter, provider, ledger, key, **options)
    recovery = asyncio.create_task(recover_periodically(ledger))
    try:
        yield gateway
    finally:
        recovery.cancel()
        with suppress(asyncio.CancelledError):
            await recovery
