import numpy as np
import pandas as pd
import pytest

from carprice.baseline import MedianBaseline
from carprice.features import FEATURES, build_features
from carprice.metrics import segment_report, summarize


def listings(n: int = 40) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    return pd.DataFrame(
        {
            "make": ["Toyota"] * (n // 2) + ["Honda"] * (n // 2),
            "model_name": ["Corolla"] * (n // 2) + ["Civic"] * (n // 2),
            "variant": ["GLi"] * n,
            "model_year": rng.integers(2010, 2020, n),
            "mileage": rng.integers(10_000, 150_000, n),
            "engine_capacity": pd.array([1300] * (n - 1) + [None], dtype="Int64"),
            "fuel_type": ["Petrol"] * n,
            "transmission": ["Manual"] * n,
            "assembly": ["Local"] * n,
            "city": ["Lahore"] * n,
            "is_registered": [True] * n,
            "registered_in": ["Lahore"] * (n - 1) + [None],
            "color_group": ["white"] * n,
            "price": rng.integers(2_000_000, 4_000_000, n),
        }
    )


def test_summarize_perfect_and_off_by_ten_percent():
    perfect = summarize([100, 200], [100, 200])
    assert perfect["mdape"] == 0 and perfect["within_10pct"] == 1
    off = summarize([100, 200], [110, 220])
    assert off["mdape"] == pytest.approx(0.10)
    assert off["bias_log"] > 0


def test_baseline_predicts_group_median_and_falls_back():
    train = listings()
    model = MedianBaseline().fit(train)
    preds = model.predict(train)
    assert np.isfinite(preds).all() and (preds > 0).all()

    unseen = train.iloc[:1].assign(make="Tesla", model_name="Model S", model_year=2023)
    assert model.predict(unseen)[0] == pytest.approx(np.exp(np.log(train["price"]).median()))


def test_baseline_beats_global_median_on_separable_groups():
    train = listings(200)
    train.loc[train["make"] == "Honda", "price"] *= 3
    model = MedianBaseline().fit(train)
    honda = train[train["make"] == "Honda"]
    assert summarize(honda["price"], model.predict(honda))["mdape"] < 0.5


def test_build_features_has_expected_columns_and_handles_missing():
    out = build_features(listings())
    assert list(out.columns) == FEATURES
    assert out["engine_capacity"].isna().sum() == 1
    assert (out["registered_in"] == "(none)").sum() == 1
    assert np.isfinite(out["km_per_year"].dropna()).all()


def test_feature_set_3_measures_age_from_2026_and_older_sets_keep_2024():
    frame = listings().assign(model_year=2026, mileage=10_000)
    v2, v3 = build_features(frame, 2), build_features(frame, 3)
    assert (v2["age"] == 0).all()  # 2026 is after the 2024 snapshot: clipped to zero
    older = listings().assign(model_year=2016)
    assert (build_features(older, 2)["age"] == 8).all()
    assert (build_features(older, 3)["age"] == 10).all()
    assert list(v2.columns) == list(v3.columns)  # same columns, only the age reference differs
    assert (v3["age"] == 0).all()
    car_2024 = listings().assign(model_year=2024, mileage=40_000)
    assert (build_features(car_2024, 3)["km_per_year"] == 20_000).all()  # two years old in 2026
    assert (build_features(car_2024, 2)["km_per_year"] == 40_000).all()  # age 0 against 2024


def test_segment_report_covers_dimensions():
    df = listings(400)
    report = segment_report(df, df["price"] * 1.05, min_rows=50)
    assert {"make_seg", "price_band", "age_band"} <= set(report["dimension"])
    assert np.allclose(report["mdape"], 0.05)
