import numpy as np
import pandas as pd
import pytest

from carprice.predictor import PricePredictor
from carprice.training import (
    TrainConfig,
    conformal_offset,
    fit_predictor,
    fold_ids,
    recency_weights,
)
from conftest import training_frame

FAST = {
    "num_leaves": 8,
    "min_child_samples": 5,
    "learning_rate": 0.2,
    "bagging_freq": 1,
    "bagging_fraction": 0.9,
    "seed": 1,
    "verbose": -1,
}
CFG = TrainConfig(params=FAST, huber_alpha=0.3, n_folds=3, max_rounds=60, early_stopping_rounds=10)


def frame(n=400):
    df = training_frame(n)
    df["listing_group"] = [f"car-{i}" for i in range(len(df))]
    df["post_date"] = pd.Timestamp("2024-04-10") + pd.to_timedelta(np.arange(len(df)) % 40, "D")
    return df


def test_fold_ids_are_deterministic_and_keep_groups_together():
    groups = pd.Series([f"g{i % 50}" for i in range(500)])
    a, b = fold_ids(groups, 5), fold_ids(groups, 5)
    assert (a == b).all()
    assert pd.Series(a).groupby(groups).nunique().max() == 1
    assert set(a) == {0, 1, 2, 3, 4}


def test_fold_assignment_does_not_depend_on_row_order_or_other_rows():
    groups = pd.Series([f"g{i}" for i in range(300)])
    shuffled = groups.sample(frac=1, random_state=3)
    original = dict(zip(groups, fold_ids(groups, 5), strict=True))
    again = dict(zip(shuffled, fold_ids(shuffled, 5), strict=True))
    assert original == again


def test_recency_weights():
    dates = pd.Series(pd.to_datetime(["2024-06-01", "2024-05-02", "2023-06-01"]))
    w = recency_weights(dates, halflife_days=30)
    assert w[0] == pytest.approx(1.0)
    assert w[1] == pytest.approx(0.5, rel=0.05)
    assert w[2] == 0.05  # floored, old data never vanishes completely
    assert recency_weights(dates, None) is None


def test_conformal_offset_widens_an_overconfident_band_to_nominal_coverage():
    rng = np.random.default_rng(0)
    y = rng.normal(0, 1, 5000)
    low, high = np.full(5000, -0.5), np.full(5000, 0.5)  # covers ~38%, not 80%
    off = conformal_offset(y, low, high)
    covered = np.mean((y >= low - off) & (y <= high + off))
    assert 0.79 <= covered <= 0.82


def test_fit_predictor_returns_a_working_model_with_metadata():
    df = frame()
    predictor, diag = fit_predictor(df, CFG, "v-test", metadata={"data": {"rows": len(df)}})
    assert isinstance(predictor, PricePredictor)
    out = predictor.predict(df.head(50))
    assert (out["price_low"] <= out["price_mid"]).all() and (
        out["price_mid"] <= out["price_high"]
    ).all()
    assert predictor.version == "v-test" and predictor.metadata["data"] == {"rows": len(df)}
    assert predictor.metadata["n_train"] == len(df)
    assert set(predictor.metadata["params"]["iterations"]) == {"mid", "low", "high"}
    assert diag["oof_point"]["mdape"] < 0.2  # the synthetic prices are learnable
    assert abs(diag["oof_coverage_calibrated"] - 0.8) < 0.1


def test_fit_predictor_is_reproducible():
    df = frame()
    a, _ = fit_predictor(df, CFG, "v")
    b, _ = fit_predictor(df, CFG, "v")
    pd.testing.assert_frame_equal(a.predict(df.head(30)), b.predict(df.head(30)))


def test_weights_change_the_model_toward_recent_rows():
    df = frame()
    old = df["post_date"] < pd.Timestamp("2024-04-30")
    df.loc[old, "price"] *= 2.0  # the market moved: older listings were pricier
    flat, _ = fit_predictor(df, CFG, "flat")
    weighted, _ = fit_predictor(df, CFG, "weighted", weights=recency_weights(df["post_date"], 5))
    probe = df[~old].head(80)
    err = lambda p: np.median(np.abs(p.predict(probe)["price_mid"] / probe["price"] - 1))  # noqa: E731
    assert err(weighted) < err(flat)


def test_config_can_be_rebuilt_from_a_trained_models_metadata():
    df = frame()
    predictor, _ = fit_predictor(df, CFG, "v1")
    rebuilt = TrainConfig.from_metadata(predictor.metadata, n_folds=3, max_rounds=40)
    assert rebuilt.params == FAST and rebuilt.huber_alpha == 0.3
    assert rebuilt.for_model("high")["alpha"] == 0.9
    again, _ = fit_predictor(df, rebuilt, "v2")
    assert again.version == "v2"
