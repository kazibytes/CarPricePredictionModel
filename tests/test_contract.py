"""The JSON fixtures in /contract are shared with the web front-end's tests (web/src/**/*.test.*).

If the API changes shape, these tests fail here; if a fixture is edited to match, the front-end
tests (which parse the same files) show what else has to change.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from service.app import create_app
from service.config import RateLimits, Settings
from service.schemas import (
    FeedbackRequest,
    FeedbackResponse,
    InsightsResponse,
    MetaResponse,
    PredictRequest,
    PredictResponse,
)
from service.store import MemoryStore

CONTRACT = Path(__file__).resolve().parents[1] / "contract"


def fixture(name: str) -> dict:
    return json.loads((CONTRACT / name).read_text(encoding="utf-8"))


@pytest.fixture
def client(predictor):
    app = create_app(Settings(), predictor, MemoryStore())
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("predict_request.json", PredictRequest),
        ("predict_response.json", PredictResponse),
        ("feedback_request.json", FeedbackRequest),
        ("feedback_response.json", FeedbackResponse),
        ("meta.json", MetaResponse),
        ("insights.json", InsightsResponse),
    ],
)
def test_fixture_matches_the_pydantic_model_exactly(name, model):
    data = fixture(name)
    parsed = model.model_validate(data)
    # no extra keys in the fixture, and no required key missing from it
    assert set(data) <= set(model.model_fields), f"unknown keys in {name}"
    required = {k for k, f in model.model_fields.items() if f.is_required()}
    assert required <= set(data), f"{name} lacks required keys {required - set(data)}"
    assert parsed.model_dump(mode="json", exclude_none=True).keys() >= required


def test_live_responses_have_exactly_the_fixture_keys(client):
    meta = client.get("/meta").json()
    assert set(meta) == set(fixture("meta.json"))

    request = fixture("predict_request.json")
    predicted = client.post("/predict", json=request)
    assert predicted.status_code == 200
    assert set(predicted.json()) == set(fixture("predict_response.json"))

    insights = client.get("/insights", params={"make": "Toyota"})
    assert insights.status_code == 200
    # a filtered view has no per-make list: exactly the optional keys may differ
    assert set(insights.json()) - {"by_make"} == set(fixture("insights.json")) - {"by_make"}

    feedback = fixture("feedback_request.json") | {"request_id": predicted.json()["request_id"]}
    stored = client.post("/feedback", json=feedback)
    assert stored.status_code == 201
    assert set(stored.json()) == set(fixture("feedback_response.json"))


def test_validation_errors_keep_the_shape_the_ui_parses(client):
    recorded = fixture("validation_error_422.json")
    bad = fixture("predict_request.json") | {"mileage": -5, "model_year": 1800}
    response = client.post("/predict", json=bad)
    assert response.status_code == recorded["status"] == 422
    live = [(d["type"], d["loc"], d["msg"]) for d in response.json()["detail"]]
    saved = [(d["type"], d["loc"], d["msg"]) for d in recorded["body"]["detail"]]
    assert live == saved


def test_rate_limit_responses_keep_the_shape_the_web_app_parses(predictor):
    import re

    from service.ratelimit import RateLimiter

    recorded = fixture("rate_limited_429.json")
    limits = RateLimits(predict_per_minute=1)
    app = create_app(
        Settings(rate_limits=limits), predictor, MemoryStore(), limiter=RateLimiter(limits.rules())
    )
    request = fixture("predict_request.json")
    with TestClient(app) as client:
        client.post("/predict", json=request)
        live = client.post("/predict", json=request)
    assert live.status_code == recorded["status"] == 429
    assert set(live.json()) == set(recorded["body"]) == {"detail"}
    assert re.fullmatch(
        r"Too many requests\. Please wait \d+ seconds and try again\.", live.json()["detail"]
    )
    assert live.headers["retry-after"].isdigit() and recorded["headers"]["retry-after"].isdigit()
