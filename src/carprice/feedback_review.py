"""Stage S2 for user feedback: decide which submissions can be trusted.

Feedback never enters the asking-price training set (it is a different quantity). What survives
review is used for monitoring and for the sale-vs-ask calibration below, so the rules are
deliberately about abuse and implausibility rather than about the exact price.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

BASE_TRUST = {"sale_confirmed": 0.9, "listing_ask": 0.7, "user_estimate": 0.5}


@dataclass(frozen=True)
class ReviewConfig:
    reject_ratio: tuple[float, float] = (0.25, 4.0)  # price / our estimate outside this: nonsense
    suspect_ratio: tuple[float, float] = (0.5, 2.0)  # outside this: hold for a human
    flood_per_day: int = 10  # more feedback than this from one client per UTC day is held
    repeat_value: int = 5  # the same price sent this many times by one client is held
    min_trust: float = 0.4


def review_feedback(df: pd.DataFrame, cfg: ReviewConfig | None = None) -> pd.DataFrame:
    """Return status / reason_code / trust_score for each row of `df`, in the same index.

    Needs columns: client_id, label_type, price_pkr, ratio_to_prediction, created_at.
    """
    cfg = cfg or ReviewConfig()
    ratio = df["ratio_to_prediction"].astype("float64")
    day = pd.to_datetime(df["created_at"], utc=True).dt.floor("D")
    client = df["client_id"].fillna("(anonymous)")

    reject = (ratio < cfg.reject_ratio[0]) | (ratio > cfg.reject_ratio[1])
    suspect = (ratio < cfg.suspect_ratio[0]) | (ratio > cfg.suspect_ratio[1])
    order = pd.to_datetime(df["created_at"], utc=True).rank(method="first")
    nth_today = order.groupby([client, day]).rank(method="first")
    flood = (client != "(anonymous)") & (nth_today > cfg.flood_per_day)
    repeat = (client != "(anonymous)") & (
        df.groupby([client, df["price_pkr"]])["price_pkr"].transform("size") >= cfg.repeat_value
    )

    base = df["label_type"].map(BASE_TRUST).fillna(0.3)
    trust = (base * (1 - np.minimum(0.5, np.abs(np.log(ratio))))).clip(0, 1)

    status = pd.Series("accepted", index=df.index)
    reason = pd.Series("", index=df.index)
    # later assignments are weaker; apply from least to most severe so the worst wins
    for mask, state, code in (
        (trust < cfg.min_trust, "quarantined", "low_trust"),
        (suspect, "quarantined", "ratio_suspect"),
        (repeat, "quarantined", "repeat_value"),
        (flood, "quarantined", "client_flood"),
        (reject, "rejected", "ratio_extreme"),
    ):
        status[mask], reason[mask] = state, code
    trust = trust.where(status == "accepted", 0.0)
    return pd.DataFrame({"status": status, "reason_code": reason, "trust_score": trust.round(3)})


def calibration_report(
    accepted: pd.DataFrame, min_rows: int = 30, seed: int = 0, bands: bool = True
) -> dict:
    """How much below our (asking-price) estimate do confirmed sales land? Reporting only.

    `accepted` needs label_type, price_pkr and predicted_price. Ratios are sale / estimate.
    """
    sales = accepted[accepted["label_type"] == "sale_confirmed"]
    n = len(sales)
    if n < min_rows:
        return {"n_sale_confirmed": n, "sufficient": False, "min_rows": min_rows}
    ratio = (sales["price_pkr"] / sales["predicted_price"]).to_numpy(dtype="float64")
    rng = np.random.default_rng(seed)
    medians = np.median(rng.choice(ratio, size=(1000, n), replace=True), axis=1)
    report: dict = {
        "n_sale_confirmed": n,
        "sufficient": True,
        "median_sale_to_estimate": float(np.median(ratio)),
        "ci95": [float(np.percentile(medians, 2.5)), float(np.percentile(medians, 97.5))],
        "by_price_band": {},
    }
    if bands:
        edges = [0, 1_000_000, 2_500_000, 5_000_000, 10_000_000, np.inf]
        labels = ["<1M", "1-2.5M", "2.5-5M", "5-10M", ">10M"]
        band = pd.cut(sales["predicted_price"], edges, labels=labels)
        for name, part in sales.assign(band=band).groupby("band", observed=True):
            if len(part) >= min_rows:
                report["by_price_band"][str(name)] = {
                    "n": len(part),
                    "median": float(np.median(part["price_pkr"] / part["predicted_price"])),
                }
    return report
