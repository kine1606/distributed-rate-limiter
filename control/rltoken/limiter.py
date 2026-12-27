"""Async client for the repository's gRPC Check contract."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import grpc
from google.protobuf import descriptor_pb2, message_factory
from grpc_tools import protoc


@cache
def check_contract():
    proto = Path(__file__).resolve().parents[2] / "proto" / "rate_limiter.proto"
    with TemporaryDirectory() as directory:
        descriptor = Path(directory) / "rate_limiter.pb"
        result = protoc.main([
            "grpc_tools.protoc", f"-I{proto.parent}", f"--descriptor_set_out={descriptor}", str(proto),
        ])
        if result != 0:
            raise RuntimeError("could not compile rate_limiter.proto")
        files = descriptor_pb2.FileDescriptorSet.FromString(descriptor.read_bytes())
    schema = files.file[0]
    messages = message_factory.GetMessages(files.file)
    service = next(service for service in schema.service if service.name == "RateLimiter")
    check = next(method for method in service.method if method.name == "Check")
    reasons = next(enum for enum in schema.enum_type if enum.name == "Reason")
    return (
        f"/{schema.package}.{service.name}/{check.name}",
        messages[check.input_type.lstrip(".")],
        messages[check.output_type.lstrip(".")],
        {value.number: value.name for value in reasons.value},
    )


@dataclass(frozen=True)
class CheckDecision:
    status: int
    error: str | None = None
    retry_after: int | None = None


class LimiterClient:
    def __init__(self, channel: grpc.aio.Channel, rule: str, timeout: float, check_key: str | None,
                 readiness_rule: str | None):
        method, self.request_type, response_type, self.reasons = check_contract()
        self.call = channel.unary_unary(
            method,
            request_serializer=self.request_type.SerializeToString,
            response_deserializer=response_type.FromString,
        )
        self.rule = rule
        self.readiness_rule = readiness_rule or rule
        self.timeout = timeout
        self.metadata = (("x-api-key", check_key),) if check_key else ()

    async def check(self, workspace: str, request_id: str, *, rule: str | None = None) -> CheckDecision:
        request = self.request_type(key=f"text:{workspace}", rule=rule or self.rule, cost=1, request_id=request_id)
        try:
            response = await self.call(request, timeout=self.timeout, metadata=self.metadata)
        except grpc.RpcError:
            return CheckDecision(503, "limiter_unavailable")

        reason = self.reasons.get(response.reason)
        if response.allowed and reason == "REASON_OK":
            return CheckDecision(200)
        if not response.allowed and reason in {"REASON_RATE_LIMITED", "REASON_QUOTA_EXHAUSTED"}:
            wait = (response.retry_after_ms + 999) // 1000
            return CheckDecision(429, "rate_limited", wait or None)
        if not response.allowed and reason == "REASON_SUSPENDED":
            return CheckDecision(403, "workspace_suspended")
        return CheckDecision(503, "limiter_unverified" if reason == "REASON_UNVERIFIED" else "limiter_unavailable")

    async def ready(self) -> bool:
        # Customer workspace IDs start with a letter or digit and cannot share this bucket.
        decision = await self.check("_ready", uuid4().hex, rule=self.readiness_rule)
        return decision.status == 200


@asynccontextmanager
async def open_limiter(
    target: str, rule: str, timeout: float, check_key: str | None, readiness_rule: str | None = None,
) -> AsyncIterator[LimiterClient]:
    # gRPC waits longer after each failed connection, up to 2 minutes: capped, so a limiter that is back is used at once
    async with grpc.aio.insecure_channel(target, options=(("grpc.max_reconnect_backoff_ms", 1000),)) as channel:
        yield LimiterClient(channel, rule, timeout, check_key, readiness_rule)
