#!/usr/bin/env python3
"""Compares the clocks of Redis servers (TIME) with this machine's monotonic clock, 20 times a second. The
lease bound assumes that Redis time advances with real time: a step refills buckets early (thesis 5.4).

    tests/eval/clock_watch.py <seconds> <host:port> [...]    one JSON line per server, in milliseconds
"""
import json
import socket
import sys
import time


def offset(sock):  # Redis's clock minus ours, taken at the middle of the round trip
    start = time.monotonic()
    sock.sendall(b"TIME\r\n")
    reply = b""
    while reply.count(b"\r\n") < 5:  # *2, $n, seconds, $n, microseconds
        reply += sock.recv(256)
    seconds, micros = reply.split(b"\r\n")[2:5:2]
    return int(seconds) + int(micros) / 1e6 - (start + time.monotonic()) / 2


def summary(offsets):
    steps = [abs(b - a) for a, b in zip(offsets, offsets[1:])]
    return {"samples": len(offsets), "drift_ms": round((offsets[-1] - offsets[0]) * 1000, 3), "largest_step_ms": round(max(steps) * 1000, 3)}


def main():
    seconds, servers = float(sys.argv[1]), sys.argv[2:]
    socks = [socket.create_connection(s.rsplit(":", 1), timeout=5) for s in servers]
    seen, end = [[] for _ in servers], time.monotonic() + seconds
    while time.monotonic() < end:
        for sock, offsets in zip(socks, seen):
            offsets.append(offset(sock))
        time.sleep(0.05)
    for server, offsets in zip(servers, seen):
        print(json.dumps({"redis": server, **summary(offsets)}))


if __name__ == "__main__":
    main()
