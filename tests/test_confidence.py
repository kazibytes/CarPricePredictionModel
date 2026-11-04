"""The High/Medium/Low label and the model facts the apps show next to the price."""

import pytest
from fastapi.testclient import TestClient
from service.app import build_model_info, create_app
from service.confidence import (
    HIGH_UP_TO_RELATIVE_WIDTH,
    MEDIUM_UP_TO_RELATIVE_WIDTH,
    confidence_for,
)
from service.config import Settings
from service.store import MemoryStore


@pytest.mark.parametrize(
    ("low", "mid", "high", "expected"),
    [
        (950, 1000, 1050, "high"),  # 10% wide
        (915, 1000, 1085, "high"),  # 17%: the edge belongs to "high"
        (900, 1000, 1100, "medium"),  # 20%
        (850, 1000, 1150, "medium"),  # 30%: the edge belongs to "medium"
        (840, 1000, 1160, "low"),  # 32%
        (500, 1000, 2000, "low"),
        (1000, 1000, 1000, "high"),  # a zero-width band is not a reason to distrust it
    ],
)
def test_the_label_follows_the_width_of_the_range(low, mid, high, expected):
    assert confidence_for(low, mid, high) == expected


def test_a_nonsense_price_is_never_trusted():
    assert confidence_for(0, 0, 0) == "low"
    assert confidence_for(-5, -1, 3) == "low"


def test_the_limits_are_ordered():
    assert 0 < HIGH_UP_TO_RELATIVE_WIDTH < MEDIUM_UP_TO_RELATIVE_WIDTH < 1


@pytest.fixture
def client(predictor):
    with TestClient(create_app(Settings(admin_token="s" * 24), predictor, MemoryStore())) as c:
        yield c


CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "model_year": 2015,
    "mileage": 80_000,
    "transmission": "Manual",
    "assembly": "Local",
    "city": "Lahore",
}


def test_every_estimate_carries_a_label_that_matches_its_own_range(client):
    body = client.post("/predict", json=CAR).json()
    assert body["confidence"] in {"high", "medium", "low"}
    assert body["confidence"] == confidence_for(
        body["price_low"], body["predicted_price"], body["price_high"]
    )


def test_model_info_is_read_from_what_the_model_file_recorded():
    info = build_model_info(
        {
            "n_train": 62151,
            "trained_at": "2026-11-03T13:49:19+00:00",
            "metrics": {"golden_point": {"mdape": 0.0563, "within_10pct": 0.7157}},
        }
    )
    assert info.trained_on_listings == 62151
    assert info.typical_error == pytest.approx(0.0563)
    assert info.within_10pct == pytest.approx(0.7157)
    assert info.trained_at == "2026-11-03T13:49:19+00:00"


def test_model_info_is_null_not_an_error_when_the_model_file_says_nothing():
    info = build_model_info({"version": "old"})
    assert info.trained_on_listings is None
    assert info.typical_error is None
    assert info.within_10pct is None
    assert info.trained_at is None
    assert build_model_info({"metrics": None}).typical_error is None


def test_meta_exposes_the_model_info(client):
    meta = client.get("/meta").json()
    assert set(meta["model_info"]) == {
        "trained_on_listings",
        "typical_error",
        "within_10pct",
        "trained_at",
    }
