"""Prepaid text gateway, pricing and local accounting previews."""

import asyncio
from contextlib import asynccontextmanager, suppress
import logging
import os
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
import psycopg

from .credits import (
    CACHED_INPUT_TENTHS,
    MAX_INPUT_TOKENS,
    MAX_OUTPUT_TOKENS,
    MIN_OUTPUT_TOKENS,
    MODEL_ID,
    OUTPUT_TENTHS,
    TARIFF_ID,
    UNCACHED_INPUT_TENTHS,
    CreditTenths,
    RequestBudget,
    Usage,
    UsageOutsideReservation,
    admission,
    format_credits,
    settlement_tenths,
)
from .gateway import configured_gateway, router
from .catalog import DEFAULT_CATALOG, Catalog
from .commerce import Commerce
from .shop_api import ASSETS, add_handlers, router as shop_router


LOGGER = logging.getLogger("uvicorn.error.rltoken")


async def payment_replay(commerce, seconds):
    while True:
        await asyncio.sleep(seconds)
        try:
            await commerce.replay_pending()
        except psycopg.Error:
            LOGGER.warning("sandbox checkout replay could not reach PostgreSQL")


async def dependency_ready(probe):
    if probe is None:
        return False
    try:
        async with asyncio.timeout(3):
            return await probe()
    except (psycopg.Error, TimeoutError):
        return False


class AdmissionPreview(RequestBudget):
    wallet_available_tenths: CreditTenths
    daily_available_tenths: CreditTenths


class SettlementPreview(RequestBudget):
    usage: Usage


def create_app(
    catalog_path: Path | None = None, *, gateway_context=configured_gateway, checkout_secret: str | None = None,
) -> FastAPI:
    path = catalog_path or Path(os.environ.get("TOKEN_API_CATALOG", DEFAULT_CATALOG))
    catalog = Catalog.load(path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with gateway_context() as gateway:
            app.state.gateway = gateway
            secret = checkout_secret if checkout_secret is not None else os.environ.get("TOKEN_API_CHECKOUT_SECRET")
            task = None
            if secret:
                ledger = getattr(gateway, "ledger", None)
                if ledger is None:
                    raise ValueError("sandbox checkout requires a configured PostgreSQL ledger")
                app.state.commerce = Commerce(ledger, secret)
                await app.state.commerce.replay_pending()
                seconds = int(os.environ.get("TOKEN_API_PAYMENT_REPLAY_SECONDS", "0"))
                if seconds < 0:
                    raise ValueError("payment replay interval must be nonnegative")
                if seconds:
                    task = asyncio.create_task(payment_replay(app.state.commerce, seconds))
            try:
                yield
            finally:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    app = FastAPI(title="Prepaid Text API Sandbox", lifespan=lifespan)
    app.state.gateway = None
    app.state.commerce = None
    app.include_router(router)
    app.include_router(shop_router)
    app.mount("/shop-assets", StaticFiles(directory=ASSETS), name="shop-assets")
    add_handlers(app)
    readiness_lock = asyncio.Lock()
    checked_at = float("-inf")
    readiness = {"ready": False}

    @app.get("/livez", include_in_schema=False)
    def livez():
        return {"live": True}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request):
        nonlocal checked_at, readiness
        async with readiness_lock:
            if monotonic() - checked_at >= 1:
                gateway = request.app.state.gateway
                ledger = getattr(gateway, "ledger", None)
                probe = getattr(getattr(gateway, "limiter", None), "ready", None)
                db_ok, limiter_ok = await asyncio.gather(
                    dependency_ready(getattr(ledger, "reachable", None)), dependency_ready(probe),
                )
                readiness = {"ready": db_ok and limiter_ok, "ledger": db_ok, "limiter": limiter_ok}
                checked_at = monotonic()
        return JSONResponse(readiness, status_code=200 if readiness["ready"] else 503,
                            headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError):
        return JSONResponse({"error": "invalid_request"}, status_code=400)

    @app.get("/v1/pricing")
    async def pricing():
        commerce = app.state.commerce
        offers = await commerce.offers() if commerce else {"gifts_enabled": False, "packs": catalog.public()}
        return {
            "model": MODEL_ID,
            "tariff_id": TARIFF_ID,
            "credits_per_token": {
                "uncached_input": format_credits(UNCACHED_INPUT_TENTHS),
                "cached_input": format_credits(CACHED_INPUT_TENTHS),
                "output": format_credits(OUTPUT_TENTHS),
            },
            "max_input_tokens": MAX_INPUT_TOKENS,
            "min_output_tokens": MIN_OUTPUT_TOKENS,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "support_contact": os.environ.get("TOKEN_API_SUPPORT_CONTACT"),
            **offers,
        }

    @app.post("/sandbox/v1/admission")
    def preview_admission(request: AdmissionPreview):
        result = admission(request, request.wallet_available_tenths, request.daily_available_tenths)
        body = {
            "allowed": result.error is None,
            "credits_required": format_credits(request.hold_tenths),
            "wallet_credits_available": format_credits(request.wallet_available_tenths),
            "daily_credits_available": format_credits(request.daily_available_tenths),
            "max_output_tokens_allowed": result.max_output_tokens_allowed,
        }
        if result.error:
            body["error"] = result.error
            status = 402 if result.error == "insufficient_balance" else 429
            return JSONResponse(body, status_code=status)
        return body

    @app.post("/sandbox/v1/settlement")
    def preview_settlement(request: SettlementPreview):
        try:
            charge = settlement_tenths(request, request.usage)
        except UsageOutsideReservation:
            return JSONResponse({"error": "usage_outside_reservation"}, status_code=422)
        return {
            "credits_held": format_credits(request.hold_tenths),
            "credits_charged": format_credits(charge),
            "credits_released": format_credits(request.hold_tenths - charge),
        }

    return app
