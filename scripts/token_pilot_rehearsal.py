"""Exercise an empty, disposable token-pilot Compose project over verified HTTPS."""

import argparse
from base64 import b64encode
from contextlib import suppress
import json
from pathlib import Path
import ssl
import statistics
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import httpx


ROOT = Path(__file__).resolve().parents[1]
UI = {"X-Token-UI": "1"}
TLS_ROOT = "/data/caddy/pki/authorities/local/root.crt"

KEY_BACKUP = """
from pathlib import Path
import os, sqlite3, sys, tempfile
with tempfile.TemporaryDirectory() as directory:
    target = Path(directory) / 'backup.db'
    with sqlite3.connect(os.environ['TOKEN_API_KEYS_DB']) as source, sqlite3.connect(target) as destination:
        source.backup(destination)
    sys.stdout.buffer.write(target.read_bytes())
"""

PROVIDER_FIXTURE = """
import json, os, sys
import psycopg
from psycopg.rows import dict_row
with psycopg.connect(os.environ['TOKEN_API_LEDGER_DSN'], row_factory=dict_row) as db:
    notice = db.execute('''
        SELECT p.id AS payment_id, n.id, p.order_id, p.revision, p.status, p.amount_minor, p.currency
        FROM token_sandbox_payments p JOIN token_sandbox_notices n
          ON n.payment_id = p.id AND n.revision = p.revision WHERE p.order_id = %s
    ''', (sys.argv[1],)).fetchone()
    print(json.dumps(notice))
"""

RESTORE_CHECK = """
import asyncio, hmac, json, os, sys
from psycopg.conninfo import make_conninfo
from rltoken.commerce import Commerce
from rltoken.ledger import Ledger

async def run():
    evidence = json.load(sys.stdin)
    fixture = evidence['notice']
    ledger = Ledger(make_conninfo(os.environ['TOKEN_API_LEDGER_DSN'], dbname=sys.argv[1]))
    key = bytes.fromhex(os.environ['TOKEN_API_FINGERPRINT_KEY'])
    await ledger.ready(hmac.digest(key, b'ledger-key-verifier-v1', 'sha256'))
    shop = Commerce(ledger, os.environ['TOKEN_API_CHECKOUT_SECRET'])
    before = await shop.pilot_report()
    assert before['controls']['sales_paused'] and before['controls']['generation_paused']
    assert before['orders'].get('pending') == 1
    assert (before['gifts']['claimed'], before['gifts']['used']) == (1, 1)
    assert (await shop.bonus_report('rehearsal'))['bonus']['granted'] == 1
    assert (await ledger.balance('bob'))['wallet_credits_available'] == '0.0'
    original = await ledger.get('alice', evidence['receipt_id'])
    assert original['state'] == 'settled' and original['response']['credits_charged'] == evidence['charge']

    # This input stands in for a trusted processor record obtained after the backup.
    async with ledger.transaction() as db:
        await db.execute('''
            UPDATE token_sandbox_payments SET status = %(status)s, revision = %(revision)s
            WHERE id = %(payment_id)s AND order_id = %(order_id)s AND revision < %(revision)s
                AND amount_minor = %(amount_minor)s AND currency = %(currency)s
        ''', fixture)
        assert db.rowcount == 1
        await db.execute('''
            INSERT INTO token_sandbox_notices (id, payment_id, revision) VALUES (%(id)s,%(payment_id)s,%(revision)s)
        ''', fixture)
    assert not (await shop.deliver(fixture))['duplicate']
    assert (await shop.deliver(fixture))['duplicate']
    assert (await ledger.balance('bob'))['wallet_credits_available'] == '10000000.0'
    report = await ledger.audit()
    assert report['ok'] and (await shop.audit())['ok']
    assert before['funding']['spent_nanos'] == report['supplier']['spent_nanos']
    print(json.dumps({'paused_after_restore': True, 'one_replayed_grant': True,
                      'original_receipt_preserved': True, 'ledger_clean': True}))

asyncio.run(run())
"""

KEY_RESTORE = """
from base64 import b64decode
from pathlib import Path
import json, sys, tempfile
from rltoken.keys import WorkspaceKeys
evidence = json.load(sys.stdin)
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / 'keys.db'
    path.write_bytes(b64decode(evidence['backup']))
    assert WorkspaceKeys(path).authenticate(evidence['key']) == 'alice'
"""


class Stage:
    def __init__(self, project, env_file):
        self.compose = [
            "docker", "compose", "-p", project, "--env-file", str(env_file),
            "-f", str(ROOT / "docker/docker-compose.token-pilot.yml"),
        ]

    def run(self, *args, data=None):
        return subprocess.run(
            [*self.compose, *args], input=data, capture_output=True, check=True, timeout=40,
        ).stdout

    def execute(self, service, *args, data=None):
        return self.run("exec", "-T", service, *args, data=data)

    def operator(self, *args):
        return json.loads(self.execute("gateway", "python", "-m", "rltoken.ledger_cli", *args))

    def signin_key(self, workspace):
        return json.loads(self.execute(
            "gateway", "python", "-m", "rltoken.keys", "--db", "/var/lib/token-api/keys.db", "issue-signin", workspace,
        ))["signin_key"]

    def https(self):
        host, _, port = self.run("port", "proxy", "443").decode().strip().rpartition(":")
        if host != "127.0.0.1":
            raise SystemExit("the rehearsal requires the loopback-only staging proxy")
        root = self.execute("proxy", "cat", TLS_ROOT).decode()
        return f"https://localhost:{port}", ssl.create_default_context(cadata=root)


def login(client, stage, workspace):
    response = client.post("/v1/shop/session", headers=UI, json={"credential": stage.signin_key(workspace)})
    response.raise_for_status()
    assert "Secure" in response.headers["set-cookie"] and "HttpOnly" in response.headers["set-cookie"]


def quote(client, key="initial", checkout_type="self"):
    return client.post("/v1/shop/orders", headers={**UI, "Idempotency-Key": key},
                       json={"package_id": "standard", "version": 1, "checkout_type": checkout_type})


def pay(client, order, outcome):
    return client.post(order["checkout_url"] + "/pay", headers=UI, json={"outcome": outcome}).raise_for_status().json()


def text(client, key, request):
    return client.post("/v1/text", headers={"Authorization": f"Bearer {key}", "Idempotency-Key": request},
                       json={"input": "A staging request.", "max_output_tokens": 32})


def rehearse_gift(stage, buyer, recipient):
    """Follow one gift payment to the recipient's first charged request."""
    assert quote(buyer, "gift", "gift").json()["error"] == "gifts_unavailable"
    stage.operator("enable-gifts")
    order = quote(buyer, "gift", "gift").raise_for_status().json()
    assert pay(buyer, order, "paid")["gift_status"] == "ready"

    def issue():
        return buyer.post(f"/v1/shop/orders/{order['id']}/gift-code", headers=UI).raise_for_status().json()["claim_code"]

    def claim(code):
        return recipient.post("/v1/shop/gifts/claim", headers=UI, json={"code": code})

    cancelled = issue()
    stage.operator("revoke-gift-code", order["id"])
    assert claim(cancelled).json()["error"] == "gift_not_found"
    assert claim(issue()).raise_for_status().json()["credits"] == order["credits"]
    key = recipient.post("/v1/shop/keys", headers=UI).raise_for_status().json()["api_key"]
    charged = text(recipient, key, "gift-text").raise_for_status().json()["credits_charged"]
    assert buyer.get(f"/v1/shop/orders/{order['id']}").json()["gift_status"] == "claimed"
    assert stage.operator("audit")["ok"] and stage.operator("audit-checkouts")["ok"]
    return {"claimed": True, "recipient_charge": charged}


def rehearse_bonus(stage, client, workspace):
    """Sell a pack with the bonus to a workspace that has used the service and is low on credits."""
    stage.operator("grant", workspace, "rehearsal-credits", "1000")
    stage.operator("set-sales-limits", "6", "1")
    stage.operator("start-bonus", "rehearsal")

    def offer():
        return client.get("/v1/shop/bonus").raise_for_status().json()["bonus"]

    assert offer() is None
    key = client.post("/v1/shop/keys", headers=UI).raise_for_status().json()["api_key"]
    text(client, key, "qualifying-text").raise_for_status()
    assert offer()["bonus_credits"] == 500_000
    order = quote(client, "bonus").raise_for_status().json()
    stage.operator("stop-bonus")
    assert offer() is None and order["bonus_credits"] == 500_000
    assert pay(client, order, "paid")["state"] == "paid"
    report = stage.operator("bonus-report", "rehearsal")
    assert (report["bonus"]["granted"], report["bonus"]["unused_tenths"]) == (1, 5_000_000)
    credits = float(client.get("/v1/shop/balance").raise_for_status().json()["wallet_credits_available"])
    assert 10_500_000 < credits < 10_501_000
    assert stage.operator("audit")["ok"] and stage.operator("audit-checkouts")["ok"]
    return {"granted": True, "offers_shown": report["campaign"]["offers_shown"]}


def rehearse_operations(stage, client, key, receipt):
    """Lower the buyer's daily limit, download the billing records and read the alerts."""
    used = float(client.get("/v1/shop/balance").raise_for_status().json()["daily_credits_charged"])
    # One credit above today's use leaves too little room for any request.
    for credits, status in ((int(used) + 1, 429), (10_000_000, 200)):
        client.put("/v1/shop/daily-limit", headers=UI, json={"credits": credits}).raise_for_status()
        assert text(client, key, f"daily-limit-{status}").status_code == status
    month = time.strftime("%Y-%m", time.gmtime())
    export = client.get("/v1/shop/usage.csv", params={"month": month}).raise_for_status().text
    assert receipt["request_id"] in export
    operator = stage.execute("gateway", "python", "-m", "rltoken.ledger_cli", "export", "usage", month).decode()
    assert receipt["request_id"] in operator and "supplier_spent_usd_nanos" in operator
    orders = stage.execute("gateway", "python", "-m", "rltoken.ledger_cli", "export", "orders", month).decode()
    assert orders.count(",paid,") == 3
    assert stage.operator("alerts")["alerts"] == []
    return {"usage_rows": len(export.splitlines()) - 1, "alerts_clear": True}


def latency(call, n):
    samples = []
    for index in range(n):
        start = time.perf_counter()
        call(index).raise_for_status()
        samples.append((time.perf_counter() - start) * 1000)
    return {"samples": n, "median_ms": round(statistics.median(samples), 2), "max_ms": round(max(samples), 2)}


def wait_ready(client, expected):
    for _ in range(25):
        try:
            reply = client.get("/readyz")
            if reply.status_code == expected:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"readiness did not report HTTP {expected}")


def exercise_outage(stage, client, service):
    stage.run("stop", service)
    try:
        wait_ready(client, 503)
        assert client.get("/livez").status_code == 200
        expected = {"ready": False, "ledger": service != "postgres", "limiter": service == "postgres"}
        assert client.get("/readyz").json() == expected
    finally:
        stage.run("start", service)
    wait_ready(client, 200)


def rehearse(stage):
    report = stage.operator("pilot-report")
    if report["orders"] or report["funding"]["unused_grant_tenths"] or report["funding"]["spent_nanos"]:
        raise SystemExit("use a fresh disposable Compose project for the rehearsal")
    stage.operator("publish-catalog")
    url, tls = stage.https()
    with (
        httpx.Client(base_url=url, verify=tls) as alice,
        httpx.Client(base_url=url, verify=tls) as bob,
        httpx.Client(base_url=url, verify=tls) as carol,
        httpx.Client(base_url=url, verify=tls) as dave,
        TemporaryDirectory(prefix="token-pilot-backup-") as directory,
    ):
        wait_ready(alice, 200)
        blocked = alice.post("/sandbox/v1/admission", content=b" " * 65537,
                             headers={"Content-Type": "application/json"})
        assert blocked.status_code == 413
        login(alice, stage, "alice")
        login(bob, stage, "bob")
        login(carol, stage, "carol")
        login(dave, stage, "dave")
        stage.operator("set-budget", "999999999")
        assert quote(alice).json()["error"] == "pilot_funding_unavailable"
        stage.operator("set-budget", "20000000000")
        order = quote(alice).raise_for_status().json()
        assert pay(alice, order, "paid")["state"] == "paid"
        assert pay(alice, order, "paid")["state"] == "paid"
        key = alice.post("/v1/shop/keys", headers=UI).raise_for_status().json()["api_key"]
        receipt = text(alice, key, "first-text").raise_for_status().json()
        timings = {"pricing": latency(lambda _: alice.get("/v1/pricing"), 8),
                   "paid_text_mock": latency(lambda i: text(alice, key, f"sample-{i}"), 8)}

        gift = rehearse_gift(stage, alice, carol)
        bonus = rehearse_bonus(stage, dave, "dave")
        operations = rehearse_operations(stage, alice, key, receipt)
        stage.operator("pause")
        assert text(alice, key, "pause-probe").json()["error"] == "generation_paused"
        assert alice.get(receipt["status_url"], headers={"Authorization": f"Bearer {key}"}).status_code == 200
        second = quote(bob).raise_for_status().json()
        assert pay(bob, second, "pending")["state"] == "pending"
        stage.operator("pause-sales")
        assert quote(carol).json()["error"] == "sales_paused"
        assert quote(bob).json()["id"] == second["id"]
        stage.operator("simulate-payment", order["id"], "refunded")
        assert alice.get("/v1/shop/balance").raise_for_status().json()["wallet_credits_available"] == "0.0"
        assert stage.operator("audit")["ok"]

        backup = Path(directory) / "ledger.dump"
        backup.write_bytes(stage.execute("postgres", "pg_dump", "-U", "pilot", "-Fc", "pilot"))
        keys = stage.execute("gateway", "python", "-c", KEY_BACKUP)
        # Fulfillment proceeds in the source after the backup even though new sales are paused.
        stage.operator("simulate-payment", second["id"], "paid")
        assert bob.get("/v1/shop/balance").raise_for_status().json()["wallet_credits_available"] == "10000000.0"
        notice = json.loads(stage.execute("gateway", "python", "-c", PROVIDER_FIXTURE, second["id"]))
        proof = json.dumps({"notice": notice, "receipt_id": receipt["request_id"], "charge": receipt["credits_charged"]})
        key_proof = json.dumps({"backup": b64encode(keys).decode(), "key": key})
        restore_db = "rehearsal_" + uuid4().hex
        stage.execute("postgres", "createdb", "-U", "pilot", restore_db)
        try:
            stage.execute("postgres", "pg_restore", "-U", "pilot", "--single-transaction",
                          "--no-owner", "--no-privileges", "-d", restore_db, data=backup.read_bytes())
            recovered = json.loads(stage.execute("gateway", "python", "-c", RESTORE_CHECK, restore_db, data=proof.encode()))
            stage.execute("gateway", "python", "-c", KEY_RESTORE, data=key_proof.encode())
        finally:
            stage.execute("postgres", "dropdb", "-U", "pilot", restore_db)

        for service in ("limiter", "redis", "postgres"):
            exercise_outage(stage, alice, service)
        assert stage.operator("audit")["ok"]
        assert stage.operator("audit-checkouts")["ok"]
        print(json.dumps({"passed": True, "gift": gift, "bonus": bonus, "operations": operations,
                          "restore": recovered, "latency": timings}, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run the rehearsal without Python optimization so its checks stay enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        rehearse(Stage(args.project, args.env_file))
    except subprocess.CalledProcessError as error:
        # Commands never include database connection strings or operator credentials.
        with suppress(UnicodeError):
            print(error.stderr.decode())
        raise SystemExit(f"staging command failed with status {error.returncode}") from None
