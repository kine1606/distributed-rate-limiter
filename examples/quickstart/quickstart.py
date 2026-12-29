"""The whole connection to the rate limiter, as a merchant writes it (docs/MERCHANT_GUIDE.md).

    pip install grpcio grpcio-tools httpx
    RL_HOST=limits.example.com RL_CHECK_KEY=rl_... RL_MANAGEMENT_KEY=rlm_... python quickstart.py
"""
import os
import pathlib
import sys
import tempfile

import grpc
import httpx
from grpc_tools import protoc

HOST = os.environ["RL_HOST"]
# The client is generated from rate_limiter.proto at start. In your API, generate it once and keep the two files.
proto, out = pathlib.Path(__file__).resolve().parents[2] / "proto", tempfile.mkdtemp()
if protoc.main(["protoc", f"-I{proto}", f"--python_out={out}", f"--grpc_python_out={out}", f"{proto}/rate_limiter.proto"]):
    sys.exit("cannot generate the client")
sys.path.insert(0, out)
import rate_limiter_pb2 as pb  # noqa: E402
import rate_limiter_pb2_grpc as rpc  # noqa: E402

# Once: a plan, and one customer for each of your users.
manage = httpx.Client(base_url=f"https://{HOST}", headers={"Authorization": "Bearer " + os.environ["RL_MANAGEMENT_KEY"]})
manage.put("/v1/plans/demo", json={"daily": 3, "burst": 10, "refill": 10}).raise_for_status()
made = manage.post("/v1/customers", json={"id": "user-1", "plan": "demo"})
if made.status_code != 409:  # 409: it exists already
    made.raise_for_status()

# One channel for the whole process. The capped delay makes it notice at once that the limiter is back.
limiter = rpc.RateLimiterStub(grpc.secure_channel(
    HOST if ":" in HOST else HOST + ":443", grpc.ssl_channel_credentials(), (("grpc.max_reconnect_backoff_ms", 1000),)))


def check(user):
    """The HTTP status your API should answer before it does the work: 200 means go on."""
    try:
        r = limiter.Check(pb.CheckRequest(key=user, rule="customer"), timeout=0.5,
                          metadata=(("x-api-key", os.environ["RL_CHECK_KEY"]),))
    except grpc.RpcError as e:
        if e.code() in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED, grpc.StatusCode.RESOURCE_EXHAUSTED):
            return 200  # the limiter cannot be reached: your API stays up and this call is not counted
        raise  # a mistake to fix, such as a wrong check key: never free calls
    if r.allowed:
        return 200
    return {pb.REASON_SUSPENDED: 403, pb.REASON_UNAVAILABLE: 503}.get(r.reason, 429)


if __name__ == "__main__":
    print("answers:", *(check("user-1") for _ in range(5)))
    print("used today:", manage.get("/v1/customers/user-1").json()["usage"]["used"])
