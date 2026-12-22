#!/usr/bin/env python3
"""Chapter 5's latency table from bench/open_loop.sh: medians of the runs per cell, p99 with its range.

    tools/open_loop_table.py results/<date>_open_loop/summary.txt
    tools/open_loop_table.py --self-check
"""
import json
import statistics as st
import sys


def table(lines):
    cells = {}
    for line in lines:
        if line.startswith("{"):
            d = json.loads(line)
            cells.setdefault(d["cell"], []).append(d["result"])
    out = ["| Rule | Offered | p50 | p99 (min to max) | p999 | Failed or unanswered |", "| --- | --- | --- | --- | --- | --- |"]
    for cell, rs in cells.items():
        rule, rate = cell.rsplit("_", 1)
        p99 = [r["p99_ms"] for r in rs]
        bad = sum(r["errors"] + r["unanswered"] for r in rs)
        out.append(f"| `{rule}` | {int(rate):,}/s | {st.median(r['p50_ms'] for r in rs):.2f} ms | "
                   f"{st.median(p99):.2f} ms ({min(p99):.2f} to {max(p99):.2f}) | "
                   f"{st.median(r['p999_ms'] for r in rs):.2f} ms | {bad} |")
    measured = [(cell, rs) for cell, rs in cells.items() if all("resources" in r for r in rs)]
    if measured:
        out.extend([
            "",
            "| Workload | Completed checks/s | gRPC errors | Timeouts | Skipped | Unverified | Limiter CPU cores | Redis CPU cores | Limiter peak RSS | Redis peak RSS |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for cell, rs in measured:
            throughput = st.median(r["ok"] / r["seconds"] for r in rs)
            errors = sum(r["errors"] for r in rs)
            replies = sum(r["ok"] + r["errors"] for r in rs)
            error_rate = f"{errors / replies:.2%}" if replies else "n/a"
            timeouts = sum(r["error_codes"].get("4", 0) for r in rs)
            skipped = sum(r["skipped"] for r in rs)
            unverified = sum(r["outcomes"].get("unverified", 0) for r in rs)
            resources = [r["resources"] for r in rs]
            limiter_cpu = st.median(r["limiter_cpu_cores"] for r in resources)
            redis_cpu = st.median(r["redis_cpu_cores"] for r in resources)
            limiter_mib = max(r["limiter_peak_rss_bytes"] for r in resources) / 2**20
            redis_mib = max(r["redis_peak_rss_bytes"] for r in resources) / 2**20
            out.append(f"| `{cell}` | {throughput:,.0f} | {errors} ({error_rate}) | {timeouts} | {skipped} | {unverified} | "
                       f"{limiter_cpu:.2f} | {redis_cpu:.2f} | {limiter_mib:.1f} MiB | {redis_mib:.1f} MiB |")
    return "\n".join(out) + "\n"


def self_check():
    runs = [{"cell": "api_default_10000", "result": {"p50_ms": p, "p99_ms": 2 * p, "p999_ms": 3 * p, "errors": 0,
                                                    "unanswered": 0}} for p in (0.1, 0.3, 0.2)]
    text = table(json.dumps(r) for r in runs)
    assert "| `api_default` | 10,000/s | 0.20 ms | 0.40 ms (0.20 to 0.60) | 0.60 ms | 0 |" in text, text
    print("open_loop_table self-check: ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-check"]:
        self_check()
    else:
        with open(sys.argv[1]) as f:
            sys.stdout.write(table(f))
