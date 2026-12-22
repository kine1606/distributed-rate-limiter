"""Wrap loadgen and sample the limiter and Redis processes during the load window."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def sample(pid, ports):
    # The command name in /proc/<pid>/stat is parenthesized and can contain spaces.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    limiter_cpu_s = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    # The second statm field reports the resident size in pages.
    rss_pages = int(Path(f"/proc/{pid}/statm").read_text().split()[1])
    limiter_rss = rss_pages * os.sysconf("SC_PAGE_SIZE")
    redis_cpu_s = 0.0
    redis_rss = redis_used = 0
    for port in ports:
        info = subprocess.check_output(
            ["redis-cli", "-e", "-p", port, "INFO", "cpu", "memory"], text=True, timeout=2,
        )
        stats = dict(line.split(":", 1) for line in info.splitlines() if line and not line.startswith("#"))
        redis_cpu_s += float(stats["used_cpu_user"]) + float(stats["used_cpu_sys"])
        redis_rss += int(stats["used_memory_rss"])
        redis_used += int(stats["used_memory"])
    return {
        "at_s": time.monotonic(),
        "limiter_cpu_s": limiter_cpu_s,
        "redis_cpu_s": redis_cpu_s,
        "limiter_rss_bytes": limiter_rss,
        "redis_rss_bytes": redis_rss,
        "redis_used_bytes": redis_used,
    }


def measure(pid, warmup, duration, ports, command):
    samples = []
    with tempfile.TemporaryFile(mode="w+t") as output:
        started = time.monotonic()
        loadgen = subprocess.Popen(command, stdout=output)
        try:
            # Sample inside the scheduled window, leaving room for loadgen startup and drain.
            for second in range(duration):
                due = started + warmup + second + 0.6
                time.sleep(max(0.0, due - time.monotonic()))
                if loadgen.poll() is not None or time.monotonic() >= started + warmup + duration:
                    break
                samples.append(sample(pid, ports))
            status = loadgen.wait(timeout=10)
            output.seek(0)
            result = json.load(output)
        finally:
            if loadgen.poll() is None:
                loadgen.kill()
                loadgen.wait()

    if len(samples) < 2:
        raise ValueError("loadgen ended before two resource samples could be collected")
    first, last = samples[0], samples[-1]
    elapsed = last["at_s"] - first["at_s"]
    for point in samples:
        point["at_s"] = round(point["at_s"] - started, 6)
    result["resources"] = {
        "sample_seconds": round(elapsed, 3),
        "limiter_cpu_cores": round((last["limiter_cpu_s"] - first["limiter_cpu_s"]) / elapsed, 3),
        "redis_cpu_cores": round((last["redis_cpu_s"] - first["redis_cpu_s"]) / elapsed, 3),
        "limiter_peak_rss_bytes": max(point["limiter_rss_bytes"] for point in samples),
        "redis_peak_rss_bytes": max(point["redis_rss_bytes"] for point in samples),
        "redis_peak_used_bytes": max(point["redis_used_bytes"] for point in samples),
        "samples": samples,
    }
    print(json.dumps(result))
    return status


if __name__ == "__main__":
    separator = sys.argv.index("--")
    pid, warmup, duration = map(int, sys.argv[1:4])
    raise SystemExit(measure(pid, warmup, duration, sys.argv[4:separator], sys.argv[separator + 1:]))
