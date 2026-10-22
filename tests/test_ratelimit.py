"""The rate limiter, client-address resolution and the ASGI middleware, in isolation."""

import logging
import threading

import pytest
from service.config import RateLimits, Settings
from service.netutil import anonymise, client_key
from service.ratelimit import Decision, RateLimiter, Rule
from service.security import SECURITY_HEADERS, BodySizeLimitMiddleware, SecurityHeadersMiddleware
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def limiter(rules, **kwargs):
    clock = Clock()
    return RateLimiter(rules, clock=clock, **kwargs), clock


# ---- token buckets ------------------------------------------------------------------------------


def test_a_burst_up_to_the_limit_is_allowed_then_refused_with_a_wait_time():
    lim, clock = limiter({"s": (Rule(3, 60),)})
    assert [lim.check([("s", "a")]).allowed for _ in range(3)] == [True, True, True]
    refused = lim.check([("s", "a")])
    assert not refused.allowed and refused.scope == "s"
    assert refused.retry_after == pytest.approx(20.0)  # 3 per 60 s = one token every 20 s
    assert refused.retry_after_seconds == 20
    clock.advance(19)
    assert not lim.check([("s", "a")]).allowed
    clock.advance(1.1)
    assert lim.check([("s", "a")]).allowed


def test_tokens_refill_continuously_and_never_pile_up_beyond_the_burst_size():
    lim, clock = limiter({"s": (Rule(4, 40),)})
    for _ in range(4):
        lim.check([("s", "a")])
    clock.advance(10)  # one token
    assert lim.check([("s", "a")]).allowed and not lim.check([("s", "a")]).allowed
    clock.advance(10_000)  # a long quiet spell does not bank a bigger burst
    assert sum(lim.check([("s", "a")]).allowed for _ in range(10)) == 4


def test_every_rule_of_a_scope_must_pass_and_the_longest_wait_is_reported():
    lim, clock = limiter({"s": (Rule(5, 60), Rule(8, 3600))})
    assert sum(lim.check([("s", "a")]).allowed for _ in range(7)) == 5  # minute rule bites first
    clock.advance(60)  # minute bucket is full again, hour bucket has 3 left
    assert sum(lim.check([("s", "a")]).allowed for _ in range(7)) == 3
    refused = lim.check([("s", "a")])
    assert not refused.allowed and refused.retry_after > 60  # waiting on the hourly rule


def test_a_refused_request_costs_nothing_anywhere():
    lim, clock = limiter({"global": (Rule(2, 60),), "client": (Rule(5, 60),)})
    assert lim.check([("global", "*"), ("client", "u")]).allowed
    assert lim.check([("global", "*"), ("client", "u")]).allowed
    for _ in range(10):
        assert not lim.check([("global", "*"), ("client", "u")]).allowed  # global is empty
    clock.advance(60)  # global refills; if refusals had drained u's bucket it would be empty now
    assert sum(lim.check([("global", "*"), ("client", "u")]).allowed for _ in range(2)) == 2
    assert lim.check([("client", "u")]).allowed  # 5 - 4 used = 1 left, untouched by the refusals


def test_keys_and_scopes_are_independent_and_unknown_scopes_are_free():
    lim, _ = limiter({"s": (Rule(1, 60),)})
    assert lim.check([("s", "a")]).allowed and lim.check([("s", "b")]).allowed
    assert not lim.check([("s", "a")]).allowed
    assert all(lim.check([("nothing", "a")]).allowed for _ in range(100))


def test_a_disabled_limiter_never_refuses():
    lim, _ = limiter({"s": (Rule(1, 60),)}, enabled=False)
    assert all(lim.check([("s", "a")]).allowed for _ in range(50))


def test_memory_is_bounded_even_under_a_flood_of_distinct_clients():
    lim, _ = limiter({"s": (Rule(5, 60),)}, max_keys=100)
    for i in range(5000):
        lim.check([("s", f"ip-{i}")], label=f"ip-{i}")
    assert len(lim._buckets) <= 100 and len(lim._last_logged) <= 100


def test_denials_are_counted_per_scope_and_logged_once_a_minute(caplog):
    lim, clock = limiter({"a": (Rule(1, 60),), "b": (Rule(1, 60),)})
    with caplog.at_level(logging.WARNING, logger="carprice.api"):
        for _ in range(6):
            lim.check([("a", "x")], label="tag1")
        lim.check([("b", "x")])
        lim.check([("b", "x")], label="tag1")
        assert lim.denied == {"a": 5, "b": 1}
        assert sum("rate limit hit: scope=a" in r.message for r in caplog.records) == 1
        clock.advance(61)
        lim.check([("a", "x")])  # allowed again (refilled)
        lim.check([("a", "x")], label="tag1")  # refused again, a minute later: logged again
        assert sum("rate limit hit: scope=a" in r.message for r in caplog.records) == 2


def test_concurrent_requests_cannot_overspend_a_bucket():
    lim = RateLimiter({"s": (Rule(100, 3600),)})  # real clock; refill during the test is negligible
    allowed = []

    def hammer():
        allowed.append(sum(lim.check([("s", "a")]).allowed for _ in range(200)))

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(allowed) == 100


def test_decision_waits_are_whole_seconds_of_at_least_one():
    assert Decision(False, 0.01).retry_after_seconds == 1
    assert Decision(False, 20.2).retry_after_seconds == 21


# ---- who is calling -----------------------------------------------------------------------------


def test_without_a_trusted_proxy_only_the_tcp_peer_counts():
    spoof = {"x-forwarded-for": "6.6.6.6"}
    assert client_key(spoof, "203.0.113.9", 0) == "203.0.113.9"
    assert client_key({}, None, 0) == "unknown"


def test_behind_one_proxy_the_last_forwarded_address_is_the_client():
    headers = {"x-forwarded-for": "6.6.6.6, 198.51.100.7"}  # 6.6.6.6 is whatever the client claimed
    assert client_key(headers, "10.0.0.1", 1) == "198.51.100.7"
    assert client_key({"x-forwarded-for": "198.51.100.7"}, "10.0.0.1", 1) == "198.51.100.7"


def test_behind_two_proxies_the_second_from_last_is_the_client():
    headers = {"x-forwarded-for": "1.1.1.1, 198.51.100.7, 10.1.1.1"}
    assert client_key(headers, "10.0.0.1", 2) == "198.51.100.7"


@pytest.mark.parametrize(
    "header", ["", "not-an-ip", "300.1.1.1", "198.51.100.7:8080", ",,", "198.51.100.7, ???"]
)
def test_missing_short_or_malformed_headers_fall_back_to_the_peer(header):
    assert client_key({"x-forwarded-for": header}, "203.0.113.9", 1) == "203.0.113.9"
    assert (
        client_key({"x-forwarded-for": "9.9.9.9"}, "203.0.113.9", 2) == "203.0.113.9"
    )  # too short


def test_ipv6_clients_are_grouped_by_their_64_bit_prefix_and_mapped_v4_is_plain_v4():
    a = client_key({}, "2001:db8:1:2:aaaa:bbbb:cccc:dddd", 0)
    b = client_key({}, "2001:db8:1:2:1111:2222:3333:4444", 0)
    other = client_key({}, "2001:db8:1:3::1", 0)
    assert a == b == "2001:db8:1:2::/64" and other != a
    assert client_key({}, "::ffff:203.0.113.9", 0) == "203.0.113.9"


def test_hashed_log_tags_are_stable_short_and_do_not_contain_the_address():
    tag = anonymise("203.0.113.9")
    assert tag == anonymise("203.0.113.9") and tag != anonymise("203.0.113.10")
    assert len(tag) == 8 and int(tag, 16) >= 0  # hex only: the address cannot be read back


# ---- settings -----------------------------------------------------------------------------------


def test_limits_can_be_set_from_the_environment():
    env = {
        "RATE_PREDICT_PER_MIN": "5",
        "RATE_FEEDBACK_PER_DAY": "7",
        "RATE_GLOBAL_PER_MIN": "100",
        "TRUSTED_PROXY_HOPS": "1",
        "MAX_BODY_BYTES": "2048",
        "FEEDBACK_MAX_AGE_DAYS": "30",
    }
    settings = Settings.from_env(env)
    assert (
        settings.rate_limits.predict_per_minute == 5 and settings.rate_limits.feedback_per_day == 7
    )
    assert settings.rate_limits.rules()["global"] == (Rule(100, 60),)
    assert settings.trusted_proxy_hops == 1 and settings.max_body_bytes == 2048
    assert settings.feedback_max_age_days == 30
    assert Settings.from_env({}).rate_limits == RateLimits() and Settings().trusted_proxy_hops == 0


def test_a_short_admin_token_stops_the_service_from_starting():
    with pytest.raises(ValueError, match="at least 24 characters"):
        Settings.from_env({"ADMIN_TOKEN": "letmein"})
    assert Settings.from_env({"ADMIN_TOKEN": "x" * 24}).admin_token == "x" * 24
    assert (
        Settings.from_env({}).admin_token is None
        and Settings.from_env({"ADMIN_TOKEN": ""}).admin_token is None
    )


@pytest.mark.parametrize("value", ["false", "0", "no", "OFF"])
def test_rate_limiting_can_be_switched_off(value):
    assert Settings.from_env({"RATE_LIMIT_ENABLED": value}).rate_limits.enabled is False
    assert Settings.from_env({}).rate_limits.enabled is True


# ---- ASGI middleware ----------------------------------------------------------------------------


async def echo(request: Request):
    body = await request.body()
    return JSONResponse({"bytes": len(body)}, headers={"cache-control": "max-age=5"})


def tiny_app(limit=100):
    app = Starlette(routes=[Route("/echo", echo, methods=["GET", "POST"])])
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=limit)
    app.add_middleware(SecurityHeadersMiddleware)
    return TestClient(app)


def test_bodies_up_to_the_limit_pass_and_larger_ones_get_413():
    client = tiny_app(100)
    assert client.post("/echo", content=b"x" * 100).json() == {"bytes": 100}
    too_big = client.post("/echo", content=b"x" * 101)
    assert too_big.status_code == 413 and too_big.json() == {"detail": "Request body too large."}


def test_a_client_that_lies_about_or_omits_the_length_cannot_sneak_a_big_body_in():
    client = tiny_app(100)

    def chunks():
        for _ in range(10):
            yield b"y" * 30  # chunked upload: no Content-Length header at all

    assert client.post("/echo", content=chunks()).status_code == 413
    assert client.post("/echo", content=b"z" * 50).status_code == 200


def test_get_requests_are_not_subject_to_the_body_limit():
    assert tiny_app(10).get("/echo").status_code == 200


def test_security_headers_are_added_without_overriding_an_explicit_cache_policy():
    response = tiny_app().get("/echo")
    for name, value in SECURITY_HEADERS:
        if name != b"cache-control":
            assert response.headers[name.decode()] == value.decode()
    assert response.headers["cache-control"] == "max-age=5"
    refused = tiny_app(10).post("/echo", content=b"x" * 50)
    assert refused.status_code == 413 and refused.headers["x-content-type-options"] == "nosniff"
    assert refused.headers["cache-control"] == "no-store"
