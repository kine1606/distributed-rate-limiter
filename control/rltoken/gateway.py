"""Authenticated JSON requests through the limiter and the local fake model."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hmac
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
from time import perf_counter
from typing import Annotated, Protocol, TypeVar
from uuid import uuid4

from fastapi import APIRouter, Request, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .credits import (
    MAX_INPUT_TOKENS,
    MAX_OUTPUT_TOKENS,
    MIN_OUTPUT_TOKENS,
    TARIFF_ID,
    RequestBudget,
    UsageOutsideReservation,
    format_credits,
    settlement_tenths,
)
from .fake_provider import Completion, FakeProvider, GenerationUncertain, ProviderUnavailable
from .keys import WorkspaceKeys
from .limiter import CheckDecision, open_limiter
from .responses_provider import open_responses


MAX_BODY_BYTES = 64 * 1024
BODY_TIMEOUT = 5.0
IDEMPOTENCY_KEY = re.compile(r"[!-~]{1,128}")
LOGGER = logging.getLogger("uvicorn.error.rltoken")
router = APIRouter()
RequestModel = TypeVar("RequestModel", bound=BaseModel)
WorkspaceCredential = Annotated[
    HTTPAuthorizationCredentials | None,
    Security(HTTPBearer(scheme_name="WorkspaceAPIKey", auto_error=False)),
]


class TextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    input: str
    max_output_tokens: Annotated[int, Field(ge=MIN_OUTPUT_TOKENS, le=MAX_OUTPUT_TOKENS)]

    @field_validator("input")
    @classmethod
    def nonempty_input(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("input must contain text")
        return value


class TrafficLimiter(Protocol):
    async def check(self, workspace: str, request_id: str) -> CheckDecision: ...


class TextProvider(Protocol):
    model: str
    settings_version: str

    async def count(self, text: str) -> int: ...
    async def generate(self, text: str, budget: RequestBudget) -> Completion: ...


class RequestError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


@dataclass
class Receipt:
    workspace: str
    request_id: str
    fingerprint: bytes
    state: str = "pending"
    body: dict | None = None
    failure: CheckDecision | None = None

    @property
    def status_url(self) -> str:
        return f"/v1/requests/{self.request_id}"

    def response(self, *, status_read: bool = False, text: str | None = None) -> JSONResponse:
        body = {
            "request_id": self.request_id,
            "status_url": self.status_url,
            "state": self.state,
            "mode": "mock",
        }
        if self.body is not None:
            body.update(self.body, text_available=text is not None)
        if text is not None:
            body["text"] = text
        if self.failure is not None:
            body["error"] = self.failure.error

        status = 200
        headers = {}
        if not status_read:
            if self.state in {"pending", "dispatching", "uncertain"}:
                status = 202
                headers["Location"] = self.status_url
            elif self.failure is not None:
                status = self.failure.status
                if self.failure.retry_after is not None:
                    headers["Retry-After"] = str(self.failure.retry_after)
        return reply(body, status, headers)


def reply(body: dict, status: int = 200, headers: dict | None = None) -> JSONResponse:
    response_headers = {"Cache-Control": "no-store", **(headers or {})}
    if "request_id" in body:
        response_headers["X-Request-ID"] = body["request_id"]
    return JSONResponse(body, status, headers=response_headers)


class GatewayRuntime:
    def __init__(
        self, keys: WorkspaceKeys, limiter: TrafficLimiter, provider: TextProvider, *,
        max_in_flight: int = 4, provider_timeout: float = 2.0,
    ):
        if max_in_flight < 1 or not 0 < provider_timeout < float("inf"):
            raise ValueError("invalid gateway capacity or provider deadline")
        self.keys = keys
        self.limiter = limiter
        self.provider = provider
        self.in_flight = asyncio.Semaphore(max_in_flight)
        self.provider_timeout = provider_timeout

    async def authenticate(self, request: Request, credential: HTTPAuthorizationCredentials | None) -> str:
        if credential is None or len(request.headers.getlist("authorization")) != 1:
            raise RequestError(401, "invalid_api_key")
        try:
            workspace = await run_in_threadpool(self.keys.authenticate, credential.credentials)
        except sqlite3.Error:
            raise RequestError(503, "keys_unavailable") from None
        if workspace is None:
            raise RequestError(401, "invalid_api_key")
        return workspace

    async def preflight(self, workspace, request_id, request: TextRequest) -> RequestBudget | CheckDecision:
        decision = await self.limiter.check(workspace, request_id)
        if decision.status != 200:
            return decision
        try:
            async with asyncio.timeout(self.provider_timeout):
                input_tokens = await self.provider.count(request.input)
        except (ProviderUnavailable, TimeoutError):
            return CheckDecision(503, "count_unavailable")
        if type(input_tokens) is not int or input_tokens < 1:
            return CheckDecision(503, "count_unavailable")
        if input_tokens > MAX_INPUT_TOKENS:
            return CheckDecision(413, "input_too_large")
        return RequestBudget(input_tokens=input_tokens, max_output_tokens=request.max_output_tokens)

    async def generate(self, request: TextRequest, budget: RequestBudget) -> Completion:
        async with asyncio.timeout(self.provider_timeout):
            return await self.provider.generate(request.input, budget)

    async def balance(self, workspace):
        raise RequestError(503, "ledger_not_configured")

    async def usage(self, workspace, limit, before):
        raise RequestError(503, "ledger_not_configured")


class TextGateway(GatewayRuntime):
    def __init__(self, keys, limiter, provider, *, receipt_limit=4096, **options):
        super().__init__(keys, limiter, provider, **options)
        if receipt_limit < 1:
            raise ValueError("receipt capacity must be positive")
        self.receipt_limit = receipt_limit
        self.fingerprint_key = secrets.token_bytes(32)
        self.operations: dict[tuple[str, str], Receipt] = {}
        self.receipts: dict[str, Receipt] = {}

    async def status(self, workspace, request_id):
        receipt = self.receipts.get(request_id)
        if receipt is None or receipt.workspace != workspace:
            raise RequestError(404, "request_not_found")
        return receipt.response(status_read=True)

    async def submit(self, workspace: str, key: str, request: TextRequest, request_id: str) -> JSONResponse:
        operation = (workspace, key)
        fingerprint = hmac.digest(self.fingerprint_key, request.model_dump_json().encode(), "sha256")
        receipt = self.operations.get(operation)
        if receipt is not None:
            if not hmac.compare_digest(receipt.fingerprint, fingerprint):
                return reply({"request_id": receipt.request_id, "error": "idempotency_conflict"}, 409)
            if receipt.state != "retryable":
                return receipt.response()

        request_id = receipt.request_id if receipt is not None else request_id
        if self.in_flight.locked():
            return reply({"request_id": request_id, "error": "gateway_busy"}, 503, {"Retry-After": "1"})
        if receipt is None:
            if len(self.receipts) >= self.receipt_limit:
                return reply({"request_id": request_id, "error": "receipt_capacity"}, 503)
            receipt = Receipt(workspace, request_id, fingerprint)
            self.operations[operation] = receipt
            self.receipts[request_id] = receipt
        receipt.state = "pending"
        receipt.failure = None

        async with self.in_flight:
            try:
                return await self.run(receipt, request)
            finally:
                if receipt.state == "pending":
                    receipt.state = "retryable"
                    receipt.failure = CheckDecision(503, "preflight_interrupted")
                elif receipt.state == "dispatching":
                    receipt.state = "uncertain"

    async def run(self, receipt: Receipt, request: TextRequest) -> JSONResponse:
        budget = await self.preflight(receipt.workspace, receipt.request_id, request)
        if isinstance(budget, CheckDecision):
            receipt.state = "failed" if budget.status == 413 else "retryable"
            receipt.failure = budget
            return receipt.response()

        receipt.state = "dispatching"
        try:
            result = await self.generate(request, budget)
            if result.invalid_usage or result.usage is None:
                raise UsageOutsideReservation("provider usage is outside the mock contract")
            charge = settlement_tenths(budget, result.usage)
        except ProviderUnavailable:
            receipt.state = "failed"
            receipt.failure = CheckDecision(503, "generation_failed")
        except (GenerationUncertain, TimeoutError):
            receipt.state = "uncertain"
        except UsageOutsideReservation:
            receipt.state = "failed"
            receipt.failure = CheckDecision(502, "usage_outside_reservation")
        else:
            receipt.state = "succeeded"
            receipt.body = {
                "model": "local-fake",
                "tariff_id": TARIFF_ID,
                "usage": result.usage.model_dump(),
                "credits_held_estimate": format_credits(budget.hold_tenths),
                "credits_charged_estimate": format_credits(charge),
            }
            return receipt.response(text=result.text)
        return receipt.response()


@asynccontextmanager
async def configured_provider(ledger: bool):
    choice = os.environ.get("TOKEN_API_PROVIDER", "fake")
    if choice == "fake":
        yield FakeProvider(
            os.environ.get("TOKEN_API_FAKE_OUTCOME", "ok"),
            float(os.environ.get("TOKEN_API_FAKE_DELAY", "0")),
        )
        return
    if choice != "openai":
        raise ValueError("TOKEN_API_PROVIDER must be fake or openai")
    if not ledger or os.environ.get("TOKEN_API_CHECKOUT_SECRET"):
        # Simulated payments would buy real inference, and only the ledger holds the supplier budget.
        raise ValueError("the openai provider needs a ledger and cannot run with the sandbox checkout")
    async with open_responses(os.environ.get("TOKEN_API_PROVIDER_KEY", "")) as provider:
        yield provider


@asynccontextmanager
async def configured_gateway():
    path = os.environ.get("TOKEN_API_KEYS_DB")
    dsn = os.environ.get("TOKEN_API_LEDGER_DSN")
    if not path:
        if dsn:
            raise ValueError("TOKEN_API_LEDGER_DSN requires TOKEN_API_KEYS_DB")
        yield None
        return
    keys = WorkspaceKeys(Path(path))
    timeout = float(os.environ.get("TOKEN_API_LIMITER_TIMEOUT", "0.2"))
    if not 0 < timeout < float("inf"):
        raise ValueError("limiter deadline must be finite and positive")
    async with configured_provider(bool(dsn)) as provider, open_limiter(
        os.environ.get("TOKEN_API_LIMITER", "127.0.0.1:50051"),
        os.environ.get("TOKEN_API_TRAFFIC_RULE", "demo"),
        timeout,
        os.environ.get("TOKEN_API_LIMITER_KEY"),
        os.environ.get("TOKEN_API_READY_RULE"),
    ) as limiter:
        options = dict(
            max_in_flight=int(os.environ.get("TOKEN_API_MAX_IN_FLIGHT", "4")),
            provider_timeout=float(os.environ.get("TOKEN_API_PROVIDER_TIMEOUT", "2")),
        )
        if dsn:
            from .prepaid import open_prepaid

            async with open_prepaid(dsn, keys, limiter, provider, **options) as gateway:
                yield gateway
        else:
            yield TextGateway(keys, limiter, provider, **options)


async def read_bounded_body(request: Request, limit: int) -> bytearray:
    body = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT):
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise RequestError(413, "body_too_large")
                body.extend(chunk)
    except (TimeoutError, ClientDisconnect):
        raise RequestError(408, "body_interrupted") from None
    return body


async def read_json_request(request: Request, model: type[RequestModel], limit: int) -> RequestModel:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise RequestError(415, "json_required")
    body = await read_bounded_body(request, limit)
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise RequestError(400, "invalid_request") from None


def active_gateway(request: Request) -> GatewayRuntime:
    gateway = request.app.state.gateway
    if gateway is None:
        raise RequestError(503, "gateway_not_configured")
    return gateway


def error_response(error: RequestError, request_id: str | None = None) -> JSONResponse:
    body = {"error": error.code}
    if request_id is not None:
        body["request_id"] = request_id
    headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
    return reply(body, error.status, headers)


@router.post("/v1/text", openapi_extra={
    "parameters": [{
        "name": "Idempotency-Key", "in": "header", "required": True,
        "schema": {"type": "string", "minLength": 1, "maxLength": 128},
    }],
    "requestBody": {
        "required": True, "content": {"application/json": {"schema": TextRequest.model_json_schema()}},
    },
})
async def text(request: Request, credential: WorkspaceCredential):
    request_id = uuid4().hex
    started = perf_counter()
    try:
        gateway = active_gateway(request)
        workspace = await gateway.authenticate(request, credential)
        keys = request.headers.getlist("idempotency-key")
        if len(keys) != 1 or not IDEMPOTENCY_KEY.fullmatch(keys[0]):
            raise RequestError(400, "invalid_idempotency_key")
        body = await read_json_request(request, TextRequest, MAX_BODY_BYTES)
        response = await gateway.submit(workspace, keys[0], body, request_id)
    except RequestError as error:
        response = error_response(error, request_id)
    LOGGER.info(
        "text request id=%s status=%d duration_ms=%.1f",
        response.headers["X-Request-ID"], response.status_code, (perf_counter() - started) * 1000,
    )
    return response


@router.get("/v1/requests/{request_id}")
async def request_status(request_id: str, request: Request, credential: WorkspaceCredential):
    try:
        gateway = active_gateway(request)
        workspace = await gateway.authenticate(request, credential)
        return await gateway.status(workspace, request_id)
    except RequestError as error:
        return error_response(error)


@router.get("/v1/balance")
async def balance(request: Request, credential: WorkspaceCredential):
    try:
        gateway = active_gateway(request)
        workspace = await gateway.authenticate(request, credential)
        return await gateway.balance(workspace)
    except RequestError as error:
        return error_response(error)


@router.get("/v1/usage")
async def usage(
    request: Request, credential: WorkspaceCredential, limit: int = 50, before: int | None = None,
):
    try:
        gateway = active_gateway(request)
        workspace = await gateway.authenticate(request, credential)
        if not 1 <= limit <= 100 or (before is not None and not 1 <= before < (1 << 63)):
            raise RequestError(400, "invalid_page")
        return await gateway.usage(workspace, limit, before)
    except RequestError as error:
        return error_response(error)
