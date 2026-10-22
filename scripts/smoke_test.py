"""Smoke-test a running deployment (local or Render). Standard library only.

    python scripts/smoke_test.py https://carprice-api.onrender.com [--admin-token T] [--no-feedback]

Exits non-zero on the first failed check. /feedback writes one real row to the database; pass
--no-feedback to skip that.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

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
    "client_id": "smoke-test",
}


def call(base: str, method: str, path: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label} {detail}")
    if not ok:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--admin-token")
    parser.add_argument("--no-feedback", action="store_true")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    t0 = time.time()
    status, body = call(base, "GET", "/health")
    check("health", status == 200 and body["model_loaded"], f"({time.time() - t0:.1f}s) {body}")

    status, meta = call(base, "GET", "/meta")
    check("meta", status == 200 and "Toyota" in meta["makes"], f"{len(meta['makes'])} makes")

    t0 = time.time()
    status, pred = call(base, "POST", "/predict", CAR)
    ok = status == 200 and pred["price_low"] <= pred["predicted_price"] <= pred["price_high"]
    check(
        "predict",
        ok,
        f"({time.time() - t0:.2f}s) PKR {pred.get('predicted_price'):,}" if ok else str(pred),
    )
    check(
        "predict is PKR asking price",
        pred["currency"] == "PKR" and pred["price_basis"] == "asking_price",
    )

    status, _ = call(base, "POST", "/predict", CAR | {"mileage": -5})
    check("invalid input rejected", status == 422)

    if not args.no_feedback:
        body = {
            "request_id": pred["request_id"],
            "label_type": "user_estimate",
            "price_pkr": pred["predicted_price"],
        }
        status, fb = call(base, "POST", "/feedback", body)
        check("feedback stored", status == 201, str(fb))
        status, _ = call(base, "POST", "/feedback", body)
        check("second feedback refused", status == 409)

    if args.admin_token:
        status, stats = call(
            base, "GET", "/admin/stats", headers={"X-Admin-Token": args.admin_token}
        )
        check("admin stats", status == 200, str(stats))
    status, _ = call(base, "GET", "/admin/stats")
    check("admin closed without token", status in (401, 404))
    print("all checks passed")


if __name__ == "__main__":
    main()
