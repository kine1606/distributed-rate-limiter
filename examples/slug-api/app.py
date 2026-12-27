"""Slug API: a very small paid product, to be a customer of our own rate limiter (README.md).

    GET /v1/slug?text=Xin chào Việt Nam   ->  {"slug": "xin-chao-viet-nam"}

It knows only what any customer is given: the limiter's address and check key, the management API's address
and management key, and rate_limiter.proto. It imports nothing else of this repository, on purpose.
"""
import hashlib
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import unicodedata

import grpc
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from grpc_tools import protoc

log = logging.getLogger("uvicorn.error")
DB = os.environ.get("SLUG_DB", "slug.db")
PROTO = os.environ["RL_PROTO_DIR"]
CHECK_KEY = (("x-api-key", os.environ["RL_CHECK_KEY"]),)

gen = tempfile.mkdtemp()
if protoc.main(["protoc", f"-I{PROTO}", f"--python_out={gen}", f"--grpc_python_out={gen}", f"{PROTO}/rate_limiter.proto"]):
    sys.exit("cannot generate the limiter's client")
sys.path.insert(0, gen)
import rate_limiter_pb2 as pb  # noqa: E402
import rate_limiter_pb2_grpc as rpc  # noqa: E402

# gRPC waits longer after each failed connection, up to 2 minutes: capped, so a limiter that is back is used at once
limiter = rpc.RateLimiterStub(grpc.insecure_channel(os.environ["RL_LIMITER"],
                                                    options=(("grpc.max_reconnect_backoff_ms", 1000),)))
manage = httpx.Client(base_url=os.environ["RL_MANAGE"], timeout=5,
                      headers={"Authorization": "Bearer " + os.environ["RL_MANAGEMENT_KEY"]})
app = FastAPI(title="Slug API")


def db():
    return sqlite3.connect(DB)


with db() as c:
    c.execute("CREATE TABLE IF NOT EXISTS users (key_hash TEXT PRIMARY KEY, id TEXT NOT NULL)")


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def slugify(text):
    text = unicodedata.normalize("NFKD", text.lower().replace("đ", "d"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def allow(key, rule, response):
    """Raises if the limiter refuses the call. If the limiter cannot be reached the call is served uncounted:
    our product stays up without it."""
    try:
        r = limiter.Check(pb.CheckRequest(key=key, rule=rule), metadata=CHECK_KEY, timeout=0.2)
    except grpc.RpcError as e:
        if e.code() in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED, grpc.StatusCode.RESOURCE_EXHAUSTED):
            log.warning("limiter unreachable (%s): served uncounted", e.code().name)
            return
        raise  # our own mistake, such as a wrong check key: an error, never free calls
    headers = {"X-RateLimit-Limit": str(r.limit), "X-RateLimit-Remaining": str(r.remaining)}
    if r.allowed:
        response.headers.update(headers)
        return
    if r.reason == pb.REASON_SUSPENDED:
        raise HTTPException(403, "account suspended")
    if r.reason == pb.REASON_UNAVAILABLE:  # Redis is down and this rule refuses then
        raise HTTPException(503, "try again soon")
    headers["Retry-After"] = str(max(1, math.ceil(r.retry_after_ms / 1000)))
    raise HTTPException(429, "quota used up" if r.reason == pb.REASON_QUOTA_EXHAUSTED else "too many calls at once", headers)


def account(x_api_key: str = Header()):
    with db() as c:
        row = c.execute("SELECT id FROM users WHERE key_hash = ?", (digest(x_api_key),)).fetchone()
    if row is None:
        raise HTTPException(401, "unknown API key")
    return row[0]


@app.post("/signup", status_code=201)
def signup(request: Request, response: Response):
    allow(f"ip:{request.client.host}", "login_attempts", response)  # 5 a minute from one address
    user, key = "u_" + secrets.token_hex(6), "slug_" + secrets.token_urlsafe(24)
    try:
        manage.post("/v1/customers", json={"id": user, "plan": "free"}).raise_for_status()
    except httpx.HTTPError as e:
        log.error("signup failed: %s", e)
        raise HTTPException(503, "sign-up is not available, try again soon")
    with db() as c:
        c.execute("INSERT INTO users VALUES (?, ?)", (digest(key), user))
    return {"id": user, "api_key": key, "plan": "free", "note": "the key is shown once"}


@app.get("/v1/slug")
def slug(response: Response, text: str = Query(min_length=1, max_length=500), user: str = Depends(account)):
    allow(user, "customer", response)
    return {"slug": slugify(text)}


@app.get("/v1/usage")
def usage(user: str = Depends(account)):
    try:
        c = manage.get(f"/v1/customers/{user}").raise_for_status().json()
    except httpx.HTTPError as e:
        log.error("usage failed: %s", e)
        raise HTTPException(503, "usage is not available, try again soon")
    u = c["usage"]
    return {"id": user, "plan": c["plan"], "used": u["used"], "limit": u["limit"], "remaining": u["remaining"],
            "overage_used": u["overage_used"], "resets_in_s": u["resets_in_ms"] // 1000}
