"""A small load test for POST /predict. Standard library only.

    python scripts/load_test.py https://carprice-api.onrender.com --concurrency 8 --seconds 30

Rate limiting WILL refuse most of this traffic (one address, far above 30/min). To measure the model and
the instance, switch limiting off for the duration of the test and back on afterwards:
Render -> Environment -> RATE_LIMIT_ENABLED=false (the service restarts), run the test, then delete the
variable. Never leave it off. See docs/RUNBOOK.md ("Load test").

Exit status 1 when the p95 latency or the error rate misses the targets (--p95-ms, --max-error-rate).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "variant": "Altis Grande 1.8",
    "model_year": 2018,
    "mileage": 65_000,
    "engine_capacity": 1800,
    "fuel_type": "Petrol",
    "transmission": "Automatic",
    "assembly": "Local",
    "city": "Lahore",
    "registered_in": "Lahore",
}


def percentile(sorted_values: list[float], q: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return float("nan")
    rank = max(1, math.ceil(q / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def one_request(url: str, timeout: float) -> tuple[int, float]:
    body = json.dumps(CAR | {"mileage": CAR["mileage"] + int(time.time() * 1000) % 5000}).encode()
    request = urllib.request.Request(
        url.rstrip("/") + "/predict",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            return response.status, time.perf_counter() - started
    except urllib.error.HTTPError as exc:
        return exc.code, time.perf_counter() - started
    except Exception:  # noqa: BLE001 - timeouts, resets: counted as status 0
        return 0, time.perf_counter() - started


def run(url: str, concurrency: int, seconds: float, timeout: float = 30.0) -> dict:
    results: list[tuple[int, float]] = []
    lock = threading.Lock()
    deadline = time.perf_counter() + seconds

    def worker() -> None:
        while time.perf_counter() < deadline:
            outcome = one_request(url, timeout)
            with lock:
                results.append(outcome)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker) for _ in range(concurrency)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return summarise(results, time.perf_counter() - started, concurrency)


def summarise(results: list[tuple[int, float]], elapsed: float, concurrency: int) -> dict:
    statuses = Counter(code for code, _ in results)
    ok = sorted(latency * 1000 for code, latency in results if code == 200)
    total = len(results)
    errors = sum(n for code, n in statuses.items() if code not in (200, 429))
    return {
        "concurrency": concurrency,
        "requests": total,
        "seconds": round(elapsed, 1),
        "throughput_rps": round(total / elapsed, 1) if elapsed else 0.0,
        "statuses": dict(sorted(statuses.items())),
        "rate_limited_share": round(statuses.get(429, 0) / total, 3) if total else 0.0,
        "error_rate": round(errors / total, 4) if total else 1.0,
        "latency_ms": {
            "p50": round(percentile(ok, 50), 1),
            "p95": round(percentile(ok, 95), 1),
            "p99": round(percentile(ok, 99), 1),
            "max": round(ok[-1], 1) if ok else float("nan"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--p95-ms", type=float, default=300, help="target for the 95th percentile")
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    args = parser.parse_args()

    result = run(args.url, args.concurrency, args.seconds)
    print(json.dumps(result, indent=2))
    if result["rate_limited_share"] > 0.05:
        print(
            f"\n{result['rate_limited_share']:.0%} of requests were rate limited: the latency numbers\n"
            "describe refusals, not predictions. Turn limiting off for the test (see this file's docstring).",
            file=sys.stderr,
        )
        return 2
    p95 = result["latency_ms"]["p95"]
    ok = p95 <= args.p95_ms and result["error_rate"] <= args.max_error_rate
    print(
        f"\n{'PASS' if ok else 'FAIL'}: p95 {p95} ms (target {args.p95_ms}), errors {result['error_rate']:.2%}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
