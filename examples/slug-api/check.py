#!/usr/bin/env python3
"""Uses the running slug API as its users and its owner do, and compares what we were served with what our
limiter says it counted. Exit 1 on the first thing that is wrong. Needs ./start.sh first; standard library only.

    ./check.py                the walk through, about a minute; it stops and starts the limiter and Redis
    ./check.py soak 60 [20]   steady traffic for 60 minutes at 20 calls a second, then the same comparison
                              (not across the end of a month, when our product's count starts again)
"""
import collections
import concurrent.futures
import json
import os
import pathlib
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SLUG, MANAGE = "http://127.0.0.1:8095", "http://127.0.0.1:8096"
KEYS = pathlib.Path(os.environ.get("XDG_STATE_HOME", pathlib.Path.home() / ".local/state")) / "slug-api.env"
OWNER = {"Authorization": "Bearer " + dict(l.split("=", 1) for l in KEYS.read_text().split())["RL_MANAGEMENT_KEY"]}
served, lock = collections.Counter(), threading.Lock()  # user id -> calls answered 200


def http(method, url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {**(headers or {}), "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, headers, text = r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        status, headers, text = e.code, e.headers, e.read()
    try:
        return status, headers, json.loads(text)
    except ValueError:
        return status, headers, text.decode()


def call(user, text="Xin chào Việt Nam"):
    answer = http("GET", f"{SLUG}/v1/slug?text={urllib.parse.quote(text)}", {"X-Api-Key": user["api_key"]})
    if answer[0] == 200:
        with lock:
            served[user["id"]] += 1
    return answer


def together(n, clients, work):
    with concurrent.futures.ThreadPoolExecutor(clients) as pool:
        return list(pool.map(lambda _: work(), range(n)))


def call_until_quota(user):
    """Calls as a polite client does, waiting as told, until the quota is used up."""
    while True:
        status, headers, body = call(user)
        if status == 429 and body["detail"] == "quota used up":
            return
        if status == 429:
            time.sleep(int(headers["Retry-After"]))
        elif status != 200:
            ok(False, "every answer is 200 or 429", f"{status} {body}")


def signup():
    while True:
        status, headers, body = http("POST", f"{SLUG}/signup")
        if status != 429:
            break
        time.sleep(int(headers["Retry-After"]))  # five a minute from one address
    ok(status == 201, "sign-up gives a key", body if status != 201 else "")
    return body


def owner(method, path, body=None):
    status, _, answer = http(method, MANAGE + path, OWNER, body)
    if status >= 300:
        ok(False, f"{method} {path}", f"{status} {answer}")
    return answer


def uncounted():
    """Calls we served that our product did not count: 0, except for those served while it was down."""
    return sum(served.values()) - (owner("GET", "/v1/usage")["admitted"] - BEFORE)


def ok(condition, what, detail=""):
    print(f"  {'ok  ' if condition else 'FAIL'} {what}{f' ({detail})' if detail != '' else ''}", flush=True)
    if not condition:
        os._exit(1)  # from any thread


def wait(what, condition, seconds=30):
    start = time.monotonic()
    while not condition():
        if time.monotonic() - start > seconds:
            ok(False, what, f"not within {seconds} s")
        time.sleep(0.1)
    ok(True, what, f"after {time.monotonic() - start:.1f} s")


def compose(*args):
    subprocess.run(["docker", "compose", "-p", "slug-api", *args], check=True, capture_output=True)


def walk():
    print("New users")
    ann, bob = signup(), signup()
    status, _, body = call(ann)
    ok((status, body) == (200, {"slug": "xin-chao-viet-nam"}), "the API works", body)
    ok(http("GET", f"{SLUG}/v1/slug?text=x", {"X-Api-Key": "wrong"})[0] == 401, "a wrong key is refused")

    print("The Free plan: 100 calls a day")
    flood = collections.Counter(a[0] for a in together(60, 40, lambda: call(ann)))
    ok(set(flood) == {200, 429}, "60 calls at once: some are told to slow down", dict(flood))
    together(8, 8, lambda: call_until_quota(ann))
    ok(served[ann["id"]] == 100, "8 clients of one user, racing, get exactly 100")
    ok(call(bob)[0] == 200, "another user is not affected")

    print("The owner changes plans while users call")
    owner("PUT", f"/v1/customers/{ann['id']}/plan", {"plan": "pro"})
    ok(call(ann)[0] == 200, "moved to Pro: the very next call works")
    owner("POST", f"/v1/customers/{bob['id']}/suspend")
    ok(call(bob)[0] == 403, "suspended: refused at once")
    owner("POST", f"/v1/customers/{bob['id']}/resume")
    ok(call(bob)[0] == 200, "resumed: works again")

    print("The bill")
    used = http("GET", f"{SLUG}/v1/usage", {"X-Api-Key": ann["api_key"]})[2]["used"]
    owner("PATCH", f"/v1/customers/{ann['id']}/limits", {"daily": used + 10, "allowance": 30})
    before = served[ann["id"]]
    together(4, 4, lambda: call_until_quota(ann))
    ok(served[ann["id"]] - before == 40, "10 calls left and 30 of overage: exactly 40 served")
    lines = {l["item"]: l for l in owner("GET", f"/v1/customers/{ann['id']}/invoice-preview")["lines"]}
    ok(lines["overage"]["units"] == 30, "the invoice bills exactly those 30", lines["overage"])
    ok(uncounted() == 0, "every call we served was counted", f"{sum(served.values())} calls")

    for part in ("limiter", "redis"):
        print(f"{part} goes down")
        calls, free = served[bob["id"]], uncounted()
        compose("stop", part)
        answers = [call(bob) for _ in range(20)]
        ok({a[0] for a in answers} == {200}, "our API still answers, 20 of 20")
        compose("start", part)
        wait("the owner can read usage", lambda: http("GET", MANAGE + "/v1/usage", OWNER)[0] == 200)

        def counting():
            n = uncounted()
            return call(bob)[0] == 200 and uncounted() == n

        wait("calls are counted again", counting)
        made, free = served[bob["id"]] - calls, uncounted() - free
        ok(20 <= free < made, "only the calls made while it was down were free", f"{free} of {made}")


def soak(minutes, rate):
    print(f"{minutes:g} minutes at {rate} calls a second: one busy Pro user, three Free users who soon run out")
    users = [signup() for _ in range(4)]
    owner("PUT", f"/v1/customers/{users[0]['id']}/plan", {"plan": "pro"})
    owner("PATCH", f"/v1/customers/{users[0]['id']}/limits", {"daily": 100_000_000})
    start, sent, answers, took, day = time.monotonic(), 0, collections.Counter(), [], int(time.time() // 86400)

    def one(user):
        t = time.monotonic()
        try:
            status = call(user)[0]
        except OSError as e:  # refused or timed out
            status = type(e).__name__
        with lock:
            answers[status] += 1
            took.append(time.monotonic() - t)

    def report():
        mem = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}"], capture_output=True, text=True)
        mem = ", ".join(l.split("-")[2] + " " + l.split()[1] for l in sorted(mem.stdout.splitlines()) if l.startswith("slug-api-"))
        with lock:
            cut = sorted(took) or [0]
            took.clear()
        print(f"  {(time.monotonic() - start) / 60:6.1f} min  {dict(answers)}  p50 {statistics.median(cut) * 1e3:.1f} ms"
              f"  p99 {cut[int(len(cut) * 0.99)] * 1e3:.1f} ms  {mem}", flush=True)

    every, last = max(10, minutes * 6), start  # ten lines or so
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        while time.monotonic() - start < minutes * 60:
            pool.submit(one, users[0] if sent % 2 else users[1 + sent // 2 % 3])
            sent += 1
            if time.monotonic() - last >= every:
                last = time.monotonic()
                threading.Thread(target=report).start()  # docker stats takes seconds
            time.sleep(max(0, start + sent / rate - time.monotonic()))
    report()
    ok(set(answers) <= {200, 429}, "no error in any answer", dict(answers))
    days = int(time.time() // 86400) - day + 1  # the Free quota starts again at 00:00 UTC
    ok({served[u["id"]] for u in users[1:]} == {100 * days}, "each Free user got exactly 100 a day", f"{days} day(s)")
    ok(uncounted() == 0, "every call we served was counted", f"{sum(served.values())} calls")


if __name__ == "__main__":
    BEFORE = owner("GET", "/v1/usage")["admitted"]
    if sys.argv[1:2] == ["soak"]:
        soak(float(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 20)
    else:
        walk()
    print("All as promised.")
