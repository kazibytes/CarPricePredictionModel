import numpy as np
import pandas as pd
import pytest

from carprice import monitoring as m
from carprice.monitoring import (
    ALERT,
    INFO,
    INSUFFICIENT,
    OK,
    WARN,
    MonitorConfig,
    Profile,
    drift_metrics,
    feedback_metrics,
    health_metrics,
    live_frame,
    make_feature_profile,
    psi,
    unknown_rates,
    volume_metrics,
)
from conftest import training_frame

CFG = MonitorConfig(min_requests=100, min_feedback=20)


def traffic(n, seed, *, old_cars=False, unknown_share=0.0, latency=60):
    """Requests in the clean-data schema, as `live_frame` would produce them."""
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, 3, n)
    year = rng.integers(2005, 2012, n) if old_cars else rng.integers(2012, 2023, n)
    make = np.array(["Toyota", "Honda", "Suzuki"])[pick].astype(object)
    make[rng.random(n) < unknown_share] = "Zzyzx"
    model = np.array(["Corolla", "Civic", "Alto"])[pick]
    return pd.DataFrame(
        {
            "make": make,
            "model_name": model,
            "model_year": year,
            "mileage": rng.integers(5_000, 200_000, n) + (150_000 if old_cars else 0),
            "engine_capacity": pd.array(rng.choice([660, 1300, 1800], n), dtype="Int64"),
            "fuel_type": "Petrol",
            "transmission": rng.choice(["Manual", "Automatic"], n),
            "assembly": "Local",
            "city": rng.choice(["Lahore", "Karachi"], n),
            "is_registered": True,
            "color_group": "white",
            "predicted_price": rng.normal(3_000_000, 600_000, n).clip(500_000)
            * (0.4 if old_cars else 1),
            "created_at": pd.Timestamp("2026-11-01", tz="UTC"),
            "latency_ms": rng.normal(latency, 10, n).clip(1),
        }
    )


@pytest.fixture(scope="module")
def reference():
    ref = traffic(3000, seed=0)
    return Profile.build(ref, ref["predicted_price"])


# ---- PSI ----------------------------------------------------------------------------------------


def test_psi_is_zero_for_identical_distributions_and_grows_with_difference():
    base = np.array([0.1] * 10)
    assert psi(base, base) == pytest.approx(0.0, abs=1e-9)
    small = np.array([0.12, 0.08] + [0.1] * 8)
    big = np.array([0.4, 0.3, 0.1, 0.1, 0.1, 0, 0, 0, 0, 0])
    assert 0 < psi(base, small) < 0.1 < 0.25 < psi(base, big)


def test_psi_survives_empty_bins_and_unnormalised_input():
    value = psi(np.array([5, 5, 0, 0]), np.array([0, 0, 5, 5]))
    assert np.isfinite(value) and value > 1
    assert psi(np.array([1, 1]), np.array([10, 10])) == pytest.approx(0.0, abs=1e-9)


def test_numeric_profile_sees_a_shift_and_ignores_resampling_noise():
    rng = np.random.default_rng(1)
    reference = pd.Series(rng.normal(0, 1, 20_000))
    profile = make_feature_profile(reference, numeric=True)
    assert len(profile.expected) == len(profile.edges) + 2  # bins + a "missing" bin
    assert profile.psi_against_reference(pd.Series(rng.normal(0, 1, 2_000))) < 0.05
    assert profile.psi_against_reference(pd.Series(rng.normal(1, 1, 2_000))) > 0.25


def test_numeric_profile_counts_missing_values_as_their_own_bin():
    values = pd.Series([1.0, 2, 3, 4, 5, 6, 7, 8, 9, 10] * 50)
    profile = make_feature_profile(values, numeric=True)
    with_nulls = pd.concat([values, pd.Series([np.nan] * 250)])
    assert profile.psi_against_reference(with_nulls) > 0.2  # engine size suddenly missing is drift


def test_categorical_profile_puts_new_categories_in_other():
    profile = make_feature_profile(
        pd.Series(["a"] * 500 + ["b"] * 400 + ["c"] * 100), numeric=False
    )
    assert profile.psi_against_reference(pd.Series(["a"] * 50 + ["b"] * 40 + ["c"] * 10)) < 0.01
    assert profile.psi_against_reference(pd.Series(["zzz"] * 100)) > 1  # a brand-new category


def test_profile_covers_features_and_predictions(reference):
    assert set(reference.features) == set(m.NUMERIC_FEATURES) | set(m.CATEGORICAL_FEATURES)
    assert reference.n_rows == 3000 and reference.prediction_median == pytest.approx(
        3_000_000, rel=0.05
    )


# ---- live data ----------------------------------------------------------------------------------


def logged(make="toyota", model="Corolla", **extra):
    features = {
        "make": make,
        "model_name": model,
        "variant": "GLi",
        "model_year": 2015,
        "mileage": 80_000,
        "engine_capacity": 1300,
        "fuel_type": "Petrol",
        "transmission": "Manual",
        "assembly": "Local",
        "city": "lahore",
        "registered_in": "Lahore",
    } | extra
    return {
        "features": features,
        "predicted_price": 2_900_000.0,
        "created_at": "2026-11-01T10:00:00+00:00",
        "latency_ms": 55,
    }


def test_live_frame_canonicalises_and_skips_unreadable_records(predictor):
    records = [
        logged(),
        logged(make="Honda", model="Civic"),
        {"features": {"make": 5}, "predicted_price": 1},
    ]
    frame, skipped = live_frame(records, predictor)
    assert skipped == 1 and len(frame) == 2
    assert (
        frame.loc[0, "make"] == "Toyota" and frame.loc[0, "city"] == "Lahore"
    )  # case matches training
    assert set(m.NUMERIC_FEATURES + m.CATEGORICAL_FEATURES) <= set(frame.columns)
    assert frame["predicted_price"].tolist() == [2_900_000.0] * 2
    assert live_frame([], predictor)[0].empty


def test_unknown_rates_use_the_models_own_vocabulary(predictor):
    records = [logged()] * 6 + [logged(make="Zzyzx", model="X")] * 2 + [logged(model="Prado")] * 2
    frame, _ = live_frame(records, predictor)
    make_rate, model_rate = unknown_rates(frame, predictor)
    assert make_rate == pytest.approx(0.2) and model_rate == pytest.approx(0.4)


# ---- metric families ----------------------------------------------------------------------


def by_name(metrics):
    return {x.name: x for x in metrics}


def test_volume_and_latency_grading():
    fast = by_name(volume_metrics(traffic(300, 1, latency=60), days=7, cfg=CFG))
    assert fast["request_count"].value == 300 and fast["requests_per_day"].value == pytest.approx(
        42.86
    )
    assert fast["latency_p95_ms"].status == OK
    slow = by_name(volume_metrics(traffic(300, 2, latency=900), 7, CFG))["latency_p95_ms"]
    assert slow.status == ALERT
    middling = by_name(volume_metrics(traffic(300, 3, latency=300), 7, CFG))["latency_p95_ms"]
    assert middling.status == WARN
    few = by_name(volume_metrics(traffic(5, 4), 7, CFG))["latency_p95_ms"]
    assert few.status == INSUFFICIENT


def test_drift_needs_enough_requests(reference, predictor):
    out = drift_metrics(reference, traffic(50, 5), None, predictor, CFG)
    assert {x.status for x in out} == {INSUFFICIENT}


def test_same_traffic_next_week_is_not_drift(reference, predictor):
    out = by_name(drift_metrics(reference, traffic(800, 6), traffic(2400, 7), predictor, CFG))
    assert out["input_drift_max_psi_week_over_week"].status == OK
    assert out["input_drift_max_psi_week_over_week"].value < 0.1
    assert out["prediction_psi_week_over_week"].status == OK
    assert out["unknown_make_rate"].status == OK
    assert m.alerts_of(list(out.values())) == []


def test_a_change_in_what_users_ask_about_is_flagged_week_over_week(reference, predictor):
    out = by_name(
        drift_metrics(reference, traffic(800, 8, old_cars=True), traffic(2400, 9), predictor, CFG)
    )
    wow = out["input_drift_max_psi_week_over_week"]
    assert wow.status == ALERT and wow.details["feature"] in {"model_year", "mileage"}
    assert len(wow.details["top_features"]) == 3
    # one drift event, one alert: the per-feature rows explain it but only warn
    assert not [
        x for x in out.values() if x.name.startswith("psi_week_over_week.") and x.status == ALERT
    ]
    assert out[f"psi_week_over_week.{wow.details['feature']}"].status == WARN
    assert out["prediction_psi_week_over_week"].status == ALERT
    assert (
        out["prediction_median_shift"].value < -0.4
        and out["prediction_median_shift"].status == INFO
    )
    # far from the training data: noted as a warning, never paged
    assert out["input_drift_max_psi_vs_training"].status == WARN


def test_without_a_baseline_only_the_training_comparison_runs(reference, predictor):
    out = by_name(drift_metrics(reference, traffic(800, 10), None, predictor, CFG))
    assert out["input_drift_max_psi_week_over_week"].status == INSUFFICIENT
    assert "prediction_psi_week_over_week" not in out
    assert out["input_drift_max_psi_vs_training"].status == OK


def test_many_unknown_cars_raise_an_alert(reference, predictor):
    out = by_name(
        drift_metrics(
            reference, traffic(800, 11, unknown_share=0.5), traffic(2400, 12), predictor, CFG
        )
    )
    assert out["unknown_make_rate"].status == ALERT
    assert out["unknown_make_rate"].value == pytest.approx(0.5, abs=0.05)


def feedback(label, ratios):
    return pd.DataFrame(
        {
            "label_type": label,
            "predicted_price": 3_000_000.0,
            "price_pkr": np.array(ratios) * 3_000_000,
        }
    )


def test_feedback_that_matches_our_estimates_is_fine():
    rng = np.random.default_rng(0)
    frame = pd.concat(
        [
            feedback("listing_ask", rng.normal(1.0, 0.05, 60)),
            feedback("user_estimate", rng.normal(1.02, 0.06, 60)),
            feedback("sale_confirmed", rng.normal(0.93, 0.05, 60)),
        ]
    )
    out = by_name(feedback_metrics(frame, CFG))
    assert out["feedback.listing_ask.mdape"].status == OK
    assert out["feedback.user_estimate.bias_ratio"].status == OK
    assert out["feedback.sale_confirmed.ratio"].status == OK
    assert out["feedback_accepted_count"].value == 180


def test_a_systematic_bias_in_what_users_say_is_flagged():
    rng = np.random.default_rng(1)
    frame = feedback("listing_ask", rng.normal(1.4, 0.05, 60))  # we under-estimate by 40%
    out = by_name(feedback_metrics(frame, CFG))
    assert out["feedback.listing_ask.bias_ratio"].status == ALERT
    assert out["feedback.listing_ask.mdape"].status == ALERT
    assert out["feedback.user_estimate.mdape"].status == INSUFFICIENT


def test_sales_far_below_our_estimate_are_a_warning_then_an_alert():
    rng = np.random.default_rng(2)
    warn = by_name(feedback_metrics(feedback("sale_confirmed", rng.normal(0.78, 0.03, 40)), CFG))
    alert = by_name(feedback_metrics(feedback("sale_confirmed", rng.normal(0.62, 0.03, 40)), CFG))
    assert warn["feedback.sale_confirmed.ratio"].status == WARN
    assert alert["feedback.sale_confirmed.ratio"].status == ALERT


def test_too_little_feedback_is_not_judged():
    out = feedback_metrics(feedback("listing_ask", [5.0] * 5), CFG)
    assert all(x.status in (INFO, INSUFFICIENT) for x in out)


def test_health_probe_results():
    up = by_name(
        health_metrics(
            {"ok": True, "status": 200, "latency_ms": 80, "model_version": "v1.1.0"}, "v1.1.0"
        )
    )
    assert up["api_health"].status == OK and up["serving_version_matches_pointer"].status == OK
    stale = by_name(
        health_metrics({"ok": True, "status": 200, "model_version": "v1.0.0"}, "v1.1.0")
    )
    assert stale["serving_version_matches_pointer"].status == WARN
    down = by_name(
        health_metrics({"ok": False, "status": 503, "error": "model_not_loaded"}, "v1.1.0")
    )
    assert down["api_health"].status == ALERT and "serving_version_matches_pointer" not in down
    assert health_metrics(None, None)[0].status == INFO


def test_overall_status_is_the_worst_metric_and_only_alerts_page():
    metrics = [m.Metric("a", 1, OK), m.Metric("b", 2, WARN), m.Metric("c", None, INSUFFICIENT)]
    assert m.overall_status(metrics) == WARN and m.alerts_of(metrics) == []
    metrics.append(m.Metric("d", 3, ALERT))
    assert m.overall_status(metrics) == ALERT and [x.name for x in m.alerts_of(metrics)] == ["d"]
    assert m.overall_status([]) == OK


def test_a_reference_built_from_training_data_matches_its_own_data(predictor):
    df = training_frame(1500)
    profile = Profile.build(
        df, pd.Series(np.full(len(df), 2_500_000.0) * np.linspace(0.8, 1.2, len(df)))
    )
    for name, fp in profile.features.items():
        assert fp.psi_against_reference(df[name]) < 1e-6, name
    assert INFO == "info"
