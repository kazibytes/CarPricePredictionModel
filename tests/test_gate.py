from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from carprice.gate import (
    GateConfig,
    evaluate_gate,
    paired_bootstrap_delta,
    segment_regressions,
)
from carprice.sanity import Check
from carprice.training import TrainConfig, fit_predictor

FAST = {
    "num_leaves": 8,
    "min_child_samples": 5,
    "learning_rate": 0.2,
    "bagging_freq": 1,
    "bagging_fraction": 0.9,
    "seed": 1,
    "verbose": -1,
}
CFG = TrainConfig(params=FAST, huber_alpha=0.3, n_folds=3, max_rounds=80, early_stopping_rounds=10)
OK = lambda _model, _ref: [Check("stub", True, "ok")]  # noqa: E731
BAD = lambda _model, _ref: [Check("year monotonic", False, "nope")]  # noqa: E731
FAST_GATE = GateConfig(bootstrap=200, max_latency_ms=5_000)


def synthetic(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, 3, n)
    make = np.array(["Toyota", "Honda", "Suzuki"])[pick]
    model = np.array(["Corolla", "Civic", "Alto"])[pick]
    year = rng.integers(2005, 2023, n)
    mileage = rng.integers(5_000, 200_000, n)
    base = np.array([2.5e6, 3e6, 1.2e6])[pick]
    price = base * (1 + (year - 2005) * 0.05) * (1 - mileage / 800_000) * rng.normal(1, 0.05, n)
    return pd.DataFrame(
        {
            "make": make,
            "model_name": model,
            "variant": "GLi",
            "model_year": year,
            "mileage": mileage,
            "engine_capacity": pd.array(rng.choice([660, 1300, 1800], n), dtype="Int64"),
            "fuel_type": "Petrol",
            "transmission": rng.choice(["Manual", "Automatic"], n),
            "assembly": "Local",
            "city": rng.choice(["Lahore", "Karachi"], n),
            "is_registered": True,
            "registered_in": "Lahore",
            "color_group": "white",
            "price": price,
            "listing_group": [f"s{seed}-{i}" for i in range(n)],
            "post_date": pd.Timestamp("2024-04-10") + pd.to_timedelta(rng.integers(0, 120, n), "D"),
        }
    )


@pytest.fixture(scope="module")
def models():
    weak, _ = fit_predictor(synthetic(60, 1), CFG, "weak")  # barely trained: clearly worse
    strong, _ = fit_predictor(synthetic(900, 2), CFG, "strong")
    return weak, strong, synthetic(700, 3)


def names(result, passed):
    return {c.name for c in result.checks if c.passed is passed}


def test_a_clearly_better_model_passes_every_check(models):
    weak, strong, golden = models
    result = evaluate_gate(weak, strong, golden, sanity=OK, cfg=FAST_GATE)
    assert result.passed, [str(c) for c in result.failures]
    assert result.metrics["delta_mdape"]["point"] < 0
    assert result.metrics["challenger"]["mdape"] < result.metrics["champion"]["mdape"]


def test_a_worse_model_is_stopped(models):
    weak, strong, golden = models
    result = evaluate_gate(strong, weak, golden, sanity=OK, cfg=FAST_GATE)
    assert not result.passed
    assert {"not worse than the champion", "clearly better than the champion"} <= names(
        result, False
    )


def test_an_identical_model_is_not_promoted_unless_improvement_is_waived(models):
    _, strong, golden = models
    strict = evaluate_gate(strong, strong, golden, sanity=OK, cfg=FAST_GATE)
    assert names(strict, False) == {"clearly better than the champion"}
    relaxed = evaluate_gate(
        strong, strong, golden, sanity=OK, cfg=replace(FAST_GATE, require_improvement=False)
    )
    assert relaxed.passed


def test_failing_sanity_checks_block_promotion(models):
    weak, strong, golden = models
    result = evaluate_gate(weak, strong, golden, sanity=BAD, cfg=FAST_GATE)
    assert names(result, False) == {"behavioural sanity checks pass"}
    assert "year monotonic" in result.failures[0].detail


def test_a_collapsed_price_range_is_caught(models):
    weak, strong, golden = models
    narrow = replace(strong, conformal_offset=-0.4)  # shrink the band far below 80%
    result = evaluate_gate(weak, narrow, golden, sanity=OK, cfg=FAST_GATE)
    assert "80% range is still honest" in names(result, False)
    assert result.metrics["challenger_coverage"] < 0.76


def test_size_and_latency_limits(models):
    weak, strong, golden = models
    big = evaluate_gate(weak, strong, golden, sanity=OK, model_size_mb=120, cfg=FAST_GATE)
    assert names(big, False) == {"model file is small enough"}
    slow = evaluate_gate(
        weak, strong, golden, sanity=OK, cfg=replace(FAST_GATE, max_latency_ms=0.0001)
    )
    assert names(slow, False) == {"prediction is fast enough"}


def test_recent_listings_are_checked_when_there_are_enough(models):
    weak, strong, golden = models
    cutoff = pd.Timestamp("2024-06-01")
    result = evaluate_gate(weak, strong, golden, recent_after=cutoff, sanity=OK, cfg=FAST_GATE)
    assert result.metrics["recent"]["rows"] == int((golden["post_date"] > cutoff).sum())
    assert "not worse on listings newer than the champion's data" in names(result, True)

    sparse = evaluate_gate(
        weak, strong, golden, recent_after=pd.Timestamp("2030-01-01"), sanity=OK, cfg=FAST_GATE
    )
    assert "recent" not in sparse.metrics  # too few rows to judge: no check, not a failure


def test_bootstrap_separates_real_differences_from_noise():
    rng = np.random.default_rng(0)
    base = rng.gamma(2, 0.03, 4000)
    same = base + rng.normal(0, 0.001, 4000).clip(-0.001)
    _, lo, hi = paired_bootstrap_delta(np.abs(same), base, 300)
    assert lo < 0.002 and hi > -0.002  # indistinguishable
    point, lo, hi = paired_bootstrap_delta(base * 0.8, base, 300)
    assert point < 0 and hi < 0  # a 20% reduction is unmistakable


def test_segment_regression_finds_the_segment_that_got_worse():
    rng = np.random.default_rng(1)
    n = 600
    golden = pd.DataFrame(
        {
            "make": np.where(np.arange(n) % 2 == 0, "Toyota", "Honda"),
            "price": np.full(n, 3_000_000.0),
            "model_year": 2018,
        }
    )
    champion = pd.Series(golden["price"] * rng.normal(1, 0.04, n))
    challenger = champion.copy()
    honda = golden["make"] == "Honda"
    challenger[honda] = golden.loc[honda, "price"] * 1.25  # Honda predictions got 25% worse
    bad = segment_regressions(golden, champion, challenger, GateConfig())
    assert any(b["dimension"] == "make_seg" and b["segment"] == "Honda" for b in bad)
    assert not any(b["segment"] == "Toyota" for b in bad)
    assert segment_regressions(golden, champion, champion, GateConfig()) == []


def fake_deltas(monkeypatch, overall, recent=None):
    """Make the bootstrap return chosen (point, lo, hi) tuples: overall first, then recent."""
    answers = [overall] + ([recent] if recent else [])
    monkeypatch.setattr("carprice.gate.paired_bootstrap_delta", lambda *_a, **_k: answers.pop(0))


def test_a_gain_that_is_within_noise_does_not_justify_switching_models(models, monkeypatch):
    weak, strong, golden = models
    fake_deltas(monkeypatch, overall=(-0.0002, -0.0014, 0.0013))  # what the first real run produced
    result = evaluate_gate(weak, strong, golden, sanity=OK, cfg=FAST_GATE)
    assert names(result, False) == {"clearly better than the champion"}
    assert "within noise" in result.failures[0].detail


def test_a_clear_overall_gain_passes(models, monkeypatch):
    weak, strong, golden = models
    fake_deltas(monkeypatch, overall=(-0.01, -0.012, -0.008))
    result = evaluate_gate(weak, strong, golden, sanity=OK, cfg=FAST_GATE)
    assert result.passed and "a clear gain" in next(
        c.detail for c in result.checks if c.name == "clearly better than the champion"
    )


def test_a_gain_only_on_newer_listings_also_counts(models, monkeypatch):
    weak, strong, golden = models
    fake_deltas(monkeypatch, overall=(-0.0002, -0.0014, 0.0013), recent=(-0.03, -0.045, -0.015))
    cfg = replace(FAST_GATE, min_recent_rows=50)
    result = evaluate_gate(
        weak, strong, golden, recent_after=pd.Timestamp("2024-06-01"), sanity=OK, cfg=cfg
    )
    assert result.passed
    assert "newer listings" in next(
        c.detail for c in result.checks if c.name == "clearly better than the champion"
    )


def test_a_gain_on_newer_listings_cannot_hide_a_loss_overall(models, monkeypatch):
    weak, strong, golden = models
    fake_deltas(monkeypatch, overall=(0.01, 0.008, 0.012), recent=(-0.03, -0.045, -0.015))
    cfg = replace(FAST_GATE, min_recent_rows=50)
    result = evaluate_gate(
        weak, strong, golden, recent_after=pd.Timestamp("2024-06-01"), sanity=OK, cfg=cfg
    )
    assert not result.passed and "not worse than the champion" in names(result, False)
