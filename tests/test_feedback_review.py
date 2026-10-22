import numpy as np
import pandas as pd
import pytest

from carprice.feedback_review import ReviewConfig, calibration_report, review_feedback


def rows(*specs) -> pd.DataFrame:
    """specs: (client, label_type, price, ratio, 'YYYY-MM-DD HH:MM')"""
    return pd.DataFrame(
        [
            {
                "client_id": client,
                "label_type": label,
                "price_pkr": price,
                "ratio_to_prediction": ratio,
                "created_at": pd.Timestamp(when, tz="UTC"),
            }
            for client, label, price, ratio, when in specs
        ]
    )


def one(label="sale_confirmed", ratio=0.95, price=2_800_000, client="web-a"):
    return rows((client, label, price, ratio, "2026-01-05 10:00"))


def test_plausible_feedback_is_accepted_with_a_trust_score():
    out = review_feedback(one())
    assert out.loc[0, "status"] == "accepted" and out.loc[0, "reason_code"] == ""
    assert 0.8 < out.loc[0, "trust_score"] <= 0.9


@pytest.mark.parametrize(
    ("ratio", "status", "reason"),
    [
        (0.9, "accepted", ""),
        (1.9, "accepted", ""),
        (0.45, "quarantined", "ratio_suspect"),
        (2.5, "quarantined", "ratio_suspect"),
        (0.2, "rejected", "ratio_extreme"),
        (5.0, "rejected", "ratio_extreme"),
    ],
)
def test_ratio_to_our_estimate_decides_review(ratio, status, reason):
    out = review_feedback(one(ratio=ratio))
    assert (out.loc[0, "status"], out.loc[0, "reason_code"]) == (status, reason)
    if status != "accepted":
        assert out.loc[0, "trust_score"] == 0.0


def test_label_type_sets_the_base_trust():
    trust = {
        label: review_feedback(one(label=label, ratio=1.0)).loc[0, "trust_score"]
        for label in ("sale_confirmed", "listing_ask", "user_estimate")
    }
    assert trust["sale_confirmed"] > trust["listing_ask"] > trust["user_estimate"]


def test_a_far_from_estimate_opinion_can_fall_below_minimum_trust():
    out = review_feedback(one(label="user_estimate", ratio=1.95), ReviewConfig(min_trust=0.4))
    assert out.loc[0, "reason_code"] == "low_trust"


def test_one_client_flooding_in_a_day_is_held_after_the_limit():
    specs = [
        ("web-spam", "user_estimate", 1_000_000 + i, 1.0, f"2026-01-05 10:{i:02d}")
        for i in range(14)
    ]
    out = review_feedback(rows(*specs), ReviewConfig(flood_per_day=10, repeat_value=99))
    assert (out["status"] == "accepted").sum() == 10
    assert set(out.loc[out["status"] != "accepted", "reason_code"]) == {"client_flood"}
    assert out.loc[10:, "status"].eq("quarantined").all()  # the later ones, not the first ten


def test_flood_limit_resets_each_day_and_is_per_client():
    specs = [
        ("web-a", "user_estimate", 2_000_000 + i, 1.0, f"2026-01-0{1 + i // 3} 10:00")
        for i in range(9)
    ]
    specs += [("web-b", "user_estimate", 3_000_000 + i, 1.0, "2026-01-01 11:00") for i in range(3)]
    out = review_feedback(rows(*specs), ReviewConfig(flood_per_day=3, repeat_value=99))
    assert (out["status"] == "accepted").all()


def test_the_same_price_sent_again_and_again_is_held():
    specs = [
        ("web-a", "user_estimate", 2_500_000, 1.0, f"2026-01-0{i + 1} 10:00") for i in range(5)
    ]
    specs.append(
        ("web-b", "user_estimate", 2_500_000, 1.0, "2026-01-01 10:00")
    )  # other client: fine
    out = review_feedback(rows(*specs), ReviewConfig(repeat_value=5))
    assert out["reason_code"].tolist() == ["repeat_value"] * 5 + [""]


def test_anonymous_feedback_is_not_treated_as_one_client():
    specs = [(None, "user_estimate", 2_500_000, 1.0, "2026-01-05 10:00") for _ in range(12)]
    out = review_feedback(rows(*specs), ReviewConfig(flood_per_day=3, repeat_value=3))
    assert (out["status"] == "accepted").all()


def test_the_worst_reason_wins():
    out = review_feedback(one(ratio=6.0))  # extreme and (via trust) low: reported as the extreme
    assert out.loc[0, "reason_code"] == "ratio_extreme"


def test_review_keeps_the_input_index():
    df = rows(
        *[("web-a", "user_estimate", 2_000_000 + i, 1.0, "2026-01-05 10:00") for i in range(3)]
    )
    df.index = [10, 20, 30]
    assert review_feedback(df).index.tolist() == [10, 20, 30]


def accepted(n=200, mean_ratio=0.93, seed=0):
    rng = np.random.default_rng(seed)
    predicted = rng.uniform(800_000, 12_000_000, n)
    return pd.DataFrame(
        {
            "label_type": "sale_confirmed",
            "predicted_price": predicted,
            "price_pkr": (predicted * rng.normal(mean_ratio, 0.04, n)).round(),
        }
    )


def test_calibration_recovers_the_sale_to_ask_discount():
    report = calibration_report(accepted())
    assert report["sufficient"] and report["n_sale_confirmed"] == 200
    assert report["median_sale_to_estimate"] == pytest.approx(0.93, abs=0.01)
    low, high = report["ci95"]
    assert low <= report["median_sale_to_estimate"] <= high and high - low < 0.03
    assert report["by_price_band"]  # enough rows in several bands


def test_calibration_refuses_to_report_from_too_little_data():
    report = calibration_report(accepted(n=10))
    assert report == {"n_sale_confirmed": 10, "sufficient": False, "min_rows": 30}


def test_calibration_ignores_opinions_and_listing_prices():
    mixed = pd.concat(
        [accepted(60), accepted(300, mean_ratio=1.5).assign(label_type="user_estimate")]
    )
    assert calibration_report(mixed)["median_sale_to_estimate"] == pytest.approx(0.93, abs=0.02)
