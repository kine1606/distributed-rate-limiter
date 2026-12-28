"""Workspace storefront and hosted payment simulator routes."""

from datetime import UTC, datetime
from pathlib import Path
import os
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, StreamingResponse
import psycopg
from pydantic import BaseModel, ConfigDict, Field
import sqlite3
from starlette.concurrency import run_in_threadpool

from .commerce import CheckoutError, SESSION_SECONDS, public_order
from .credits import MAX_CREDIT_TENTHS
from .export import month_range, usage_csv
from .gateway import IDEMPOTENCY_KEY, RequestError, read_bounded_body, read_json_request, reply
from .ledger import DEFAULT_DAILY_TENTHS


ASSETS = Path(__file__).with_name("shop")
SESSION = "token_api_session"
MAX_SHOP_BODY_BYTES = 4096
router = APIRouter()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Signin(Input):
    credential: Annotated[str, Field(max_length=64)]


class Quote(Input):
    package_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
    version: Annotated[int, Field(gt=0, le=MAX_CREDIT_TENTHS)]
    checkout_type: Literal["self", "gift"] = "self"


class Claim(Input):
    code: Annotated[str, Field(max_length=64)]


class DailyLimit(Input):
    credits: Annotated[int, Field(ge=0, le=DEFAULT_DAILY_TENTHS // 10)]


class Payment(Input):
    outcome: Literal["paid", "pending", "failed"]


def json_body(model):
    return {"requestBody": {"required": True, "content": {"application/json": {"schema": model.model_json_schema()}}}}


def shop(request):
    if request.app.state.commerce is None:
        raise CheckoutError(503, "checkout_not_configured")
    return request.app.state.commerce


def require_ui(request):
    if request.headers.get("X-Token-UI") != "1":
        raise CheckoutError(403, "shop_request_required")


async def account(request):
    session = await shop(request).session(request.cookies.get(SESSION, ""))
    if session is None or not await run_in_threadpool(
        request.app.state.gateway.keys.signin_active, session["signin_key_id"], session["workspace"],
    ):
        raise CheckoutError(401, "signin_required")
    return session["workspace"]


async def find_order(request, order_id):
    workspace = await account(request)
    orders = await shop(request).orders(workspace, order_id)
    if not orders:
        raise CheckoutError(404, "order_not_found")
    return orders[0]


@router.get("/shop", include_in_schema=False)
@router.get("/shop/claim", include_in_schema=False)
@router.get("/sandbox/checkout/{order_id}", include_in_schema=False)
async def storefront(request: Request, order_id: str | None = None):
    shop(request)
    return FileResponse(ASSETS / "index.html", headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                   "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/v1/shop/session")
async def whoami(request: Request):
    return reply({"workspace": await account(request)})


@router.post("/v1/shop/session", openapi_extra=json_body(Signin))
async def signin(request: Request):
    require_ui(request)
    commerce = shop(request)
    body = await read_json_request(request, Signin, MAX_SHOP_BODY_BYTES)
    keys = request.app.state.gateway.keys
    identity = await run_in_threadpool(keys.resolve, body.credential, "signin")
    if identity is None:
        raise CheckoutError(401, "invalid_signin")
    key_id, workspace = identity
    await commerce.close_session(request.cookies.get(SESSION, ""))
    session = await commerce.open_session(workspace, key_id)
    result = reply({"workspace": workspace})
    secure = request.url.scheme == "https" or os.environ.get("TOKEN_API_SECURE_COOKIES") == "1"
    result.set_cookie(SESSION, session, httponly=True, samesite="strict", secure=secure, max_age=SESSION_SECONDS)
    return result


@router.delete("/v1/shop/session")
async def signout(request: Request):
    require_ui(request)
    await shop(request).close_session(request.cookies.get(SESSION, ""))
    result = reply({"signed_out": True})
    secure = request.url.scheme == "https" or os.environ.get("TOKEN_API_SECURE_COOKIES") == "1"
    result.delete_cookie(SESSION, httponly=True, samesite="strict", secure=secure)
    return result


@router.get("/v1/shop/orders")
async def orders(request: Request):
    return reply({"orders": await shop(request).orders(await account(request))})


@router.post("/v1/shop/orders", openapi_extra=json_body(Quote))
async def quote(request: Request):
    require_ui(request)
    workspace = await account(request)
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or not IDEMPOTENCY_KEY.fullmatch(keys[0]):
        raise CheckoutError(400, "invalid_idempotency_key")
    body = await read_json_request(request, Quote, MAX_SHOP_BODY_BYTES)
    order, created = await shop(request).checkout(
        workspace, keys[0], body.package_id, body.version, body.checkout_type,
    )
    return reply(public_order(order), 201 if created else 200)


@router.get("/v1/shop/orders/{order_id}")
async def order(request: Request, order_id: str):
    return reply(await find_order(request, order_id))


@router.post("/v1/shop/orders/{order_id}/gift-code")
async def issue_gift_code(request: Request, order_id: str):
    require_ui(request)
    code = await shop(request).rotate_gift_code(order_id, await account(request))
    # The browser never sends a URL fragment, so opening the link keeps the code out of server logs.
    return reply({"claim_code": code, "claim_path": f"/shop/claim#{code}"}, 201)


@router.post("/v1/shop/gifts/claim", openapi_extra=json_body(Claim))
async def claim_gift(request: Request):
    require_ui(request)
    workspace = await account(request)
    body = await read_json_request(request, Claim, MAX_SHOP_BODY_BYTES)
    # Workspace IDs start with a letter or digit, so this bucket is separate from inference traffic.
    decision = await request.app.state.gateway.limiter.check(f"_claim:{workspace}", uuid4().hex)
    if decision.status != 200:
        wait = {"Retry-After": str(decision.retry_after)} if decision.retry_after else None
        return reply({"error": decision.error}, decision.status, wait)
    return reply(await shop(request).claim_gift(workspace, body.code))


@router.post("/sandbox/checkout/{order_id}/pay", openapi_extra=json_body(Payment))
async def pay(request: Request, order_id: str):
    require_ui(request)
    workspace = await account(request)
    commerce = shop(request)
    body = await read_json_request(request, Payment, MAX_SHOP_BODY_BYTES)
    notice = await commerce.provider_transition(order_id, body.outcome, workspace)
    await commerce.deliver(notice)
    return reply(await find_order(request, order_id))


@router.post("/v1/shop/webhook")
async def webhook(request: Request):
    commerce = shop(request)
    body = await read_bounded_body(request, MAX_SHOP_BODY_BYTES)
    return reply(await commerce.webhook(bytes(body), request.headers.get("X-Payment-Signature")))


@router.get("/v1/shop/balance")
async def wallet(request: Request):
    return reply(await shop(request).ledger.balance(await account(request)))


@router.put("/v1/shop/daily-limit", openapi_extra=json_body(DailyLimit))
async def daily_limit(request: Request):
    require_ui(request)
    workspace = await account(request)
    body = await read_json_request(request, DailyLimit, MAX_SHOP_BODY_BYTES)
    effective = await shop(request).ledger.set_daily_limit(workspace, body.credits * 10)
    return reply({"credits": body.credits, "effective_utc_day": effective.isoformat()})


@router.get("/v1/shop/bonus")
async def bonus(request: Request):
    return reply({"bonus": await shop(request).bonus_offer(await account(request))})


@router.get("/v1/shop/usage")
async def usage(request: Request):
    workspace = await account(request)
    return await request.app.state.gateway.usage(workspace, 20, None)


@router.get("/v1/shop/usage.csv")
async def usage_export(request: Request, month: str | None = None):
    workspace = await account(request)
    month = month or datetime.now(UTC).strftime("%Y-%m")
    try:
        first, end = month_range(month)
    except ValueError:
        raise RequestError(400, "invalid_month") from None
    return StreamingResponse(
        usage_csv(shop(request).ledger.billing(first, end, workspace)), media_type="text/csv",
        headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="usage-{month}.csv"'},
    )


@router.get("/v1/shop/keys")
async def keys(request: Request):
    workspace = await account(request)
    return reply({"keys": await run_in_threadpool(request.app.state.gateway.keys.list_api_keys, workspace)})


@router.post("/v1/shop/keys")
async def issue_key(request: Request):
    require_ui(request)
    workspace = await account(request)
    key_id, secret = await run_in_threadpool(request.app.state.gateway.keys.issue, workspace)
    return reply({"key_id": key_id, "api_key": secret}, 201)


@router.delete("/v1/shop/keys/{key_id}")
async def revoke_key(request: Request, key_id: str):
    require_ui(request)
    workspace = await account(request)
    if not await run_in_threadpool(request.app.state.gateway.keys.revoke, key_id, workspace):
        raise CheckoutError(404, "active_key_not_found")
    return reply({"revoked": True})


def add_handlers(app):
    @app.exception_handler(CheckoutError)
    async def checkout_error(_request, error):
        return reply(error.body, error.status)

    @app.exception_handler(RequestError)
    async def request_error(_request, error):
        return reply({"error": error.code}, error.status)

    @app.exception_handler(psycopg.Error)
    @app.exception_handler(sqlite3.Error)
    async def unavailable(_request, _error):
        return reply({"error": "checkout_unavailable"}, 503)
