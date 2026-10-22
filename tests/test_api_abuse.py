"""Rate limiting and abuse protection as the API enforces them."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from service.app import create_app
from service.config import RateLimits, Settings
from service.ratelimit import RateLimiter
from service.store import MemoryStore

CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "variant": "GLi",
    "model_year": 2015,
    "mileage": 80_000,
    "engine_capacity": 1300,
    "transmission": "Manual",
    "assembly": "Local",
    "city": "Lahore",
    "registered_in": "Lahore",
}
ADMIN = {"X-Admin-Token": "s3cret"}


class Clock:
    def __init__(self):
        self.now = 5000.0

    def __call__(self):
        return self.now


def make_client(predictor, limits=None, store=None, **settings):
    clock = Clock()
    limits = limits or RateLimits()
    config = Settings(admin_token="s3cret", rate_limits=limits, **settings)
    limiter = RateLimiter(limits.rules(), clock=clock, enabled=limits.enabled)
    app = create_app(config, predictor, store or MemoryStore(), limiter=limiter)
    return TestClient(app), clock, limiter


def behind_proxy(ip):
    """Headers as Render sends them: it appends the real client address to X-Forwarded-For."""
    return {"X-Forwarded-For": ip}


def post_predict(client, headers=None, **overrides):
    return client.post("/predict", json=CAR | overrides, headers=headers)


# ---- /predict -----------------------------------------------------------------------------------


def test_the_request_after_the_limit_is_refused_with_a_clear_message_and_wait_time(predictor):
    client, clock, _ = make_client(predictor, RateLimits(predict_per_minute=3))
    with client:
        assert [post_predict(client).status_code for _ in range(3)] == [200, 200, 200]
        refused = post_predict(client)
        assert refused.status_code == 429
        wait = int(refused.headers["retry-after"])
        assert 15 <= wait <= 25  # 3 per minute: one token every 20 s
        assert refused.json() == {
            "detail": f"Too many requests. Please wait {wait} seconds and try again."
        }
        clock.now += wait
        assert post_predict(client).status_code == 200


def test_invalid_and_unparsable_requests_count_too_and_are_refused_before_parsing(predictor):
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=2))
    with client:
        assert post_predict(client, mileage=-1).status_code == 422
        assert (
            client.post(
                "/predict", content=b"not json", headers={"content-type": "application/json"}
            ).status_code
            == 422
        )
        refused = client.post("/predict", content=b"\x00\xff garbage")
        assert refused.status_code == 429  # a flood of junk is throttled, not parsed


def test_each_address_has_its_own_budget_and_a_client_cannot_choose_its_address(predictor):
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=2), trusted_proxy_hops=1)
    with client:
        for _ in range(2):
            assert post_predict(client, behind_proxy("198.51.100.1")).status_code == 200
        assert post_predict(client, behind_proxy("198.51.100.1")).status_code == 429
        assert post_predict(client, behind_proxy("198.51.100.2")).status_code == 200  # someone else
        # claiming a fresh address in the part of the header the client controls changes nothing
        spoofed = behind_proxy("1.2.3.4, 5.6.7.8, 198.51.100.1")
        assert post_predict(client, spoofed).status_code == 429


def test_without_trusted_proxies_the_forwarded_header_is_ignored_completely(predictor):
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=2), trusted_proxy_hops=0)
    with client:
        statuses = [
            post_predict(client, behind_proxy(f"198.51.100.{i}")).status_code for i in range(4)
        ]
    assert statuses == [200, 200, 429, 429]  # rotating the header does not help an attacker


def test_the_whole_instance_has_a_ceiling_whoever_is_asking(predictor):
    client, _, limiter = make_client(
        predictor, RateLimits(global_per_minute=5, predict_per_minute=100), trusted_proxy_hops=1
    )
    with client:
        codes = [
            post_predict(client, behind_proxy(f"198.51.100.{i}")).status_code for i in range(8)
        ]
    assert codes == [200] * 5 + [429] * 3 and limiter.denied == {"global": 3}


def test_a_second_key_on_the_self_declared_client_id_stops_address_hopping(predictor):
    client, _, _ = make_client(
        predictor, RateLimits(predict_per_client_per_minute=2), trusted_proxy_hops=1
    )
    with client:
        codes = [
            post_predict(client, behind_proxy(f"198.51.100.{i}"), client_id="web-abc").status_code
            for i in range(4)
        ]
        other = post_predict(client, behind_proxy("198.51.100.99"), client_id="web-xyz")
    assert codes == [200, 200, 429, 429] and other.status_code == 200


def test_slower_traffic_is_never_refused(predictor):
    client, clock, _ = make_client(predictor, RateLimits(predict_per_minute=6))
    with client:
        for _ in range(
            60
        ):  # 1 per 6 seconds = 10/min sustained against a 6/min allowance? no: 6 per 60 s
            clock.now += 10
            assert post_predict(client).status_code == 200


# ---- the other routes ---------------------------------------------------------------------------


def test_health_checks_and_cors_preflights_are_never_limited(predictor):
    client, _, limiter = make_client(
        predictor,
        RateLimits(global_per_minute=1, predict_per_minute=1),
        cors_origins=("https://site.example",),
    )
    with client:
        assert all(client.get("/health").status_code == 200 for _ in range(50))
        preflight = {"Origin": "https://site.example", "Access-Control-Request-Method": "POST"}
        assert all(
            client.options("/predict", headers=preflight).status_code == 200 for _ in range(50)
        )
    assert limiter.denied == {}


def test_meta_is_limited_too(predictor):
    client, _, _ = make_client(predictor, RateLimits(meta_per_minute=2))
    with client:
        assert [client.get("/meta").status_code for _ in range(3)] == [200, 200, 429]


def test_feedback_has_tight_limits_per_address_and_per_client(predictor):
    store = MemoryStore()
    client, _, _ = make_client(
        predictor, RateLimits(feedback_per_hour=2, feedback_per_client_per_hour=100), store=store
    )
    with client:
        ids = [post_predict(client).json()["request_id"] for _ in range(4)]
        body = {"label_type": "user_estimate", "price_pkr": 2_500_000}
        codes = [client.post("/feedback", json=body | {"request_id": i}).status_code for i in ids]
    assert codes == [201, 201, 429, 429]

    client2, _, _ = make_client(
        predictor,
        RateLimits(feedback_per_hour=100, feedback_per_client_per_hour=1),
        trusted_proxy_hops=1,
    )
    with client2:
        a, b = (post_predict(client2, client_id="web-a").json()["request_id"] for _ in range(2))
        first = client2.post("/feedback", json=body | {"request_id": a, "client_id": "web-a"})
        second = client2.post("/feedback", json=body | {"request_id": b, "client_id": "web-a"})
    assert (first.status_code, second.status_code) == (201, 429)


def test_the_admin_token_cannot_be_brute_forced_and_even_the_right_one_waits(predictor):
    client, _, _ = make_client(predictor, RateLimits(admin_per_minute=5))
    with client:
        wrong = [
            client.get("/admin/stats", headers={"X-Admin-Token": f"guess{i}"}).status_code
            for i in range(5)
        ]
        assert wrong == [401] * 5
        assert client.get("/admin/stats", headers={"X-Admin-Token": "guess6"}).status_code == 429
        assert client.get("/admin/stats", headers=ADMIN).status_code == 429


def test_refusals_are_counted_and_visible_to_the_operator(predictor):
    client, clock, _ = make_client(
        predictor, RateLimits(predict_per_minute=1, admin_per_minute=100)
    )
    with client:
        post_predict(client)
        post_predict(client)
        post_predict(client)
        stats = client.get("/admin/stats", headers=ADMIN).json()
    assert stats["rate_limited"] == {"predict": 2}


def test_limiting_can_be_switched_off(predictor):
    client, _, _ = make_client(predictor, RateLimits(enabled=False, predict_per_minute=1))
    with client:
        assert all(post_predict(client).status_code == 200 for _ in range(10))


# ---- what browsers and logs see -------------------------------------------------


def test_a_refusal_carries_cors_headers_so_the_web_app_can_read_it(predictor):
    origin = "https://site.example"
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=1), cors_origins=(origin,))
    with client:
        post_predict(client, headers={"Origin": origin})
        refused = post_predict(client, headers={"Origin": origin})
    assert refused.status_code == 429
    assert refused.headers["access-control-allow-origin"] == origin
    assert "retry-after" in refused.headers["access-control-expose-headers"].lower()


def test_logs_identify_a_blocked_client_by_hash_never_by_address(predictor, caplog):
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=1), trusted_proxy_hops=1)
    with caplog.at_level(logging.WARNING, logger="carprice.api"), client:
        for _ in range(3):
            post_predict(client, behind_proxy("203.0.113.77"))
    lines = [r.getMessage() for r in caplog.records if "rate limit hit" in r.getMessage()]
    assert len(lines) == 1 and "203.0.113.77" not in lines[0] and "client=" in lines[0]


def test_every_response_carries_the_security_headers(predictor):
    client, _, _ = make_client(predictor, RateLimits(predict_per_minute=1))
    with client:
        ok = post_predict(client)
        refused = post_predict(client)
        health = client.get("/health")
    for response in (ok, refused, health):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"


def test_oversized_requests_are_refused(predictor):
    client, _, _ = make_client(predictor, max_body_bytes=2_000)
    with client:
        huge = post_predict(client, variant="x" * 80, color="y" * 40)  # normal size still fine
        assert huge.status_code == 200
        big = client.post(
            "/predict",
            content=b"{" + b" " * 5_000 + b"}",
            headers={"content-type": "application/json"},
        )
        assert big.status_code == 413 and big.json() == {"detail": "Request body too large."}


# ---- feedback integrity -------------------------------------------------------------------------


def feedback(client, request_id, **extra):
    body = {"request_id": request_id, "label_type": "user_estimate", "price_pkr": 2_500_000}
    return client.post("/feedback", json=body | extra)


def test_feedback_must_come_from_the_client_that_made_the_estimate(predictor):
    client, _, _ = make_client(predictor)
    with client:
        request_id = post_predict(client, client_id="web-owner").json()["request_id"]
        stolen = feedback(client, request_id, client_id="web-thief")
        assert stolen.status_code == 403 and "different client" in stolen.json()["detail"]
        assert feedback(client, request_id, client_id="web-owner").status_code == 201


def test_anonymous_estimates_and_anonymous_feedback_still_work(predictor):
    client, _, _ = make_client(predictor)
    with client:
        anon_estimate = post_predict(client).json()["request_id"]
        assert feedback(client, anon_estimate, client_id="web-any").status_code == 201
        owned = post_predict(client, client_id="web-owner").json()["request_id"]
        assert feedback(client, owned).status_code == 201  # no client id sent: nothing to compare


def test_feedback_on_a_very_old_estimate_is_refused(predictor):
    store = MemoryStore()
    old = (datetime.now(UTC) - timedelta(days=120)).isoformat(timespec="seconds")
    recent = (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
    for request_id, created in (("req_00000000000000a1", old), ("req_00000000000000a2", recent)):
        store.log_prediction(
            {
                "request_id": request_id,
                "created_at": created,
                "model_version": "v",
                "client_id": None,
                "features": {},
                "predicted_price": 3e6,
                "price_low": 2.7e6,
                "price_high": 3.3e6,
            }
        )
    client, _, _ = make_client(predictor, store=store, feedback_max_age_days=90)
    with client:
        assert feedback(client, "req_00000000000000a1").status_code == 410
        assert feedback(client, "req_00000000000000a2").status_code == 201


def test_rejected_feedback_does_not_use_up_the_one_allowed_submission(predictor):
    client, _, _ = make_client(predictor)
    with client:
        request_id = post_predict(client, client_id="web-owner").json()["request_id"]
        assert feedback(client, request_id, client_id="web-thief").status_code == 403
        assert feedback(client, request_id, client_id="web-owner").status_code == 201
        assert feedback(client, request_id, client_id="web-owner").status_code == 409


def test_whoami_shows_how_the_service_sees_the_caller_so_proxy_hops_can_be_verified(predictor):
    client, _, _ = make_client(predictor, trusted_proxy_hops=1)
    with client:
        seen = client.get(
            "/admin/whoami", headers=ADMIN | behind_proxy("1.2.3.4, 198.51.100.7")
        ).json()
        assert seen["client_key"] == "198.51.100.7" and seen["trusted_proxy_hops"] == 1
        assert seen["x_forwarded_for"] == "1.2.3.4, 198.51.100.7"
        assert client.get("/admin/whoami").status_code == 401  # admin only


def test_unused_import_guard():
    assert pytest and RateLimits
