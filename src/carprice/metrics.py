"""Evaluation metrics. All functions take prices in PKR (not log space)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def summarize(y_true, y_pred) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype="float64")
    y_pred = np.asarray(y_pred, dtype="float64")
    ape = np.abs(y_pred - y_true) / y_true
    return {
        "n": int(len(y_true)),
        "mdape": float(np.median(ape)),
        "mape": float(np.mean(ape)),
        "within_10pct": float(np.mean(ape <= 0.10)),
        "within_20pct": float(np.mean(ape <= 0.20)),
        "rmsle": float(np.sqrt(np.mean((np.log(y_pred) - np.log(y_true)) ** 2))),
        "mae_pkr": float(np.mean(np.abs(y_pred - y_true))),
        # signed: > 0 means the model over-predicts on average (in log space, so scale-free)
        "bias_log": float(np.mean(np.log(y_pred) - np.log(y_true))),
    }


def segment_report(frame: pd.DataFrame, y_pred, min_rows: int = 100) -> pd.DataFrame:
    """Metrics by make (top makes), price band and age band. `frame` needs price/make/model_year."""
    df = frame.assign(pred=np.asarray(y_pred, dtype="float64"))
    df["price_band"] = pd.cut(
        df["price"],
        [0, 1_000_000, 2_500_000, 5_000_000, 10_000_000, np.inf],
        labels=["<1M", "1-2.5M", "2.5-5M", "5-10M", ">10M"],
    )
    df["age_band"] = pd.cut(
        2024 - df["model_year"].astype("float64"),
        [-1, 1, 5, 10, 20, np.inf],
        labels=["0-1y", "2-5y", "6-10y", "11-20y", ">20y"],
    )
    top_makes = df["make"].value_counts().loc[lambda s: s >= min_rows].index
    df["make_seg"] = df["make"].where(df["make"].isin(top_makes), "(other makes)")

    rows = []
    for dim in ("make_seg", "price_band", "age_band"):
        for value, part in df.groupby(dim, observed=True):
            if len(part) >= 30:
                rows.append(
                    {"dimension": dim, "segment": str(value)}
                    | summarize(part["price"], part["pred"])
                )
    return pd.DataFrame(rows)
