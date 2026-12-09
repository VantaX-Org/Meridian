#!/usr/bin/env python3
"""Load/soak smoke for the unauthenticated endpoints: /health/live, /health/ready, /metrics.

Stdlib only. Point it at a LOCAL or staging API, never prod.
    python3 scripts/soak_smoke.py --base http://127.0.0.1:8000 --workers 16 --seconds 30
Prints per-path count, errors, rps and p50/p95/p99 latency, then the API process RSS growth if --pid is given.
Exit 1 when any path has a 5xx/transport error rate above --max-error-pct (503 from /health/ready counts as an error)."""
from __future__ import annotations

import argparse
import itertools
import statistics
import sys
import threading
import time
import urllib.request

PATHS = ("/health/live", "/health/ready", "/metrics")


def rss_mb(pid: int) -> float | None:
    import subprocess
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return int(out) / 1024 if out else None


def run(base: str, workers: int, seconds: float, timeout: float) -> dict[str, list[tuple[float, bool]]]:
    res: dict[str, list[tuple[float, bool]]] = {p: [] for p in PATHS}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def work(i: int) -> None:
        for path in itertools.cycle(PATHS[i % len(PATHS):] + PATHS[: i % len(PATHS)]):
            if time.monotonic() >= stop:
                return
            t = time.perf_counter()
            try:
                with urllib.request.urlopen(base + path, timeout=timeout) as r:
                    r.read()
                    ok = r.status < 500
            except urllib.error.HTTPError as e:
                ok = e.code < 500
            except Exception:
                ok = False
            with lock:
                res[path].append((time.perf_counter() - t, ok))

    ts = [threading.Thread(target=work, args=(i,)) for i in range(workers)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--pid", type=int, help="API process id, to report RSS before and after")
    ap.add_argument("--max-error-pct", type=float, default=1.0)
    a = ap.parse_args()
    before = rss_mb(a.pid) if a.pid else None
    t0 = time.monotonic()
    res = run(a.base, a.workers, a.seconds, a.timeout)
    wall = time.monotonic() - t0
    bad = False
    print(f"{'path':16}{'n':>8}{'err%':>7}{'rps':>8}{'p50ms':>8}{'p95ms':>8}{'p99ms':>8}")
    for p, rows in res.items():
        lat = sorted(x[0] * 1000 for x in rows) or [0.0]
        err = 100 * sum(not x[1] for x in rows) / max(len(rows), 1)
        q = statistics.quantiles(lat, n=100) if len(lat) > 1 else lat * 99
        print(f"{p:16}{len(rows):>8}{err:>7.2f}{len(rows) / wall:>8.0f}{q[49]:>8.1f}{q[94]:>8.1f}{q[98]:>8.1f}")
        bad |= err > a.max_error_pct
    if a.pid:
        print(f"rss_mb before={before:.0f} after={rss_mb(a.pid):.0f}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
