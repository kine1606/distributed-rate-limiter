#!/usr/bin/env python3
"""One run of evaluation test 4 as a JSON line: the over-admission measured on the recorded calls
(tests/eval/burst_client.py), against the worst case N x C and the prediction of tests/eval/bound_model.py.

    tests/eval/bound_report.py <events.json> <chunk cap, % of the limit> <scenario> <run>
"""
import json
import sys

from bound_model import exact, over_admission, simulate

LIMIT, RATE = 1000, 100  # the bound_test rule


def report(events, pct, scenario, run):
    n, cap = 1 + max(c[0] for c in events["calls"]), LIMIT * pct // 100
    arrivals = sorted((c[1], c[0]) for c in events["calls"])
    allowed = [c[2] for c in events["calls"] if c[3]]
    predicted = {f"{rtt * 1000:g}ms": simulate(arrivals, n, LIMIT, RATE, cap, rtt) for rtt in (0.0005, 0.001, 0.002)}
    return {
        "pct": pct, "chunk": cap, "scenario": scenario, "run": run, "calls": len(events["calls"]), "errors": events["errors"],
        "send_lag_p99_ms": round(events["send_lag_p99_s"] * 1000, 2), "allowed": len(allowed),
        "measured_over": round(over_admission(allowed, LIMIT, RATE), 1),
        "predicted_over": {k: round(over_admission([t for t, _ in v], LIMIT, RATE), 1) for k, v in predicted.items()},
        "predicted_allowed": len(predicted["1ms"]), "exact_allowed": len(exact(arrivals, LIMIT, RATE)), "worst": n * cap}


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        print(json.dumps(report(json.load(f), int(sys.argv[2]), sys.argv[3], int(sys.argv[4]))))
