"""Helpers shared by the Phase 3 experiment scripts."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from carprice.metrics import segment_report, summarize

REPO = Path(__file__).resolve().parents[1]
# Override to keep a different data snapshot (e.g. data/2026) apart from the default one.
DATA = Path(os.environ.get("CARPRICE_DATA_DIR", REPO / "data"))
ARTIFACTS = Path(os.environ.get("CARPRICE_ARTIFACTS_DIR", REPO / "artifacts"))
N_FOLDS = 5
CV_SEED = 42


def load_train_pool() -> pd.DataFrame:
    return pd.read_parquet(DATA / "train_pool.parquet")


def load_golden() -> pd.DataFrame:
    return pd.read_parquet(DATA / "golden_test.parquet")


def group_folds(df: pd.DataFrame, n_splits: int = N_FOLDS, seed: int = CV_SEED):
    """GroupKFold on listing_group with a seeded shuffle of group order (deterministic)."""
    groups = df["listing_group"]
    unique = groups.unique()
    order = np.random.default_rng(seed).permutation(len(unique))
    rank = pd.Series(order, index=unique)
    return list(GroupKFold(n_splits=n_splits).split(df, groups=groups.map(rank)))


def write_report(name: str, payload: dict, segments: pd.DataFrame | None = None) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / f"{name}.json").write_text(json.dumps(payload, indent=2, default=str))
    if segments is not None:
        segments.to_csv(ARTIFACTS / f"{name}_segments.csv", index=False)


def print_summary(title: str, metrics: dict) -> None:
    print(
        f"{title:<28} n={metrics['n']:>6}  MdAPE={metrics['mdape']:.3f}  "
        f"MAPE={metrics['mape']:.3f}  "
        f"w10%={metrics['within_10pct']:.3f}  w20%={metrics['within_20pct']:.3f}  "
        f"RMSLE={metrics['rmsle']:.3f}  bias={metrics['bias_log']:+.3f}"
    )


def run_benchmark(name, cv_fit_predict, final_fit_predict, params) -> dict:
    """Shared protocol: grouped 5-fold CV on the train pool, then one golden evaluation.

    cv_fit_predict(fit_df, val_df) -> (predicted prices for val_df, iterations/epochs used)
    final_fit_predict(train_df, golden_df, n_iter) -> predicted prices for golden_df
    The final model is refit on the whole train pool for round(mean(best) * 1.1) iterations,
    so nothing is early-stopped against golden data.
    """
    import time

    train, golden = load_train_pool(), load_golden()
    oof = np.zeros(len(train))
    used = []
    for fold, (fit_idx, val_idx) in enumerate(group_folds(train), start=1):
        t0 = time.time()
        pred, n_iter = cv_fit_predict(train.iloc[fit_idx], train.iloc[val_idx])
        oof[val_idx] = pred
        used.append(int(n_iter))
        fold_metrics = summarize(train["price"].iloc[val_idx], pred)
        print_summary(f"fold {fold} ({time.time() - t0:.0f}s, it={n_iter})", fold_metrics)
    cv = summarize(train["price"], oof)
    print_summary(f"{name} CV", cv)

    final_iters = max(1, round(float(np.mean(used)) * 1.1))
    golden_pred = final_fit_predict(train, golden, final_iters)
    gold = summarize(golden["price"], golden_pred)
    print_summary(f"{name} GOLDEN", gold)

    ARTIFACTS.mkdir(exist_ok=True)
    pd.DataFrame({"source_row": train["source_row"], "pred": oof}).to_parquet(
        ARTIFACTS / f"{name}_oof.parquet", index=False
    )
    pd.DataFrame({"source_row": golden["source_row"], "pred": golden_pred}).to_parquet(
        ARTIFACTS / f"{name}_golden_pred.parquet", index=False
    )
    write_report(
        name,
        {
            "params": params | {"final_iterations": final_iters, "fold_iterations": used},
            "cv": cv,
            "golden": gold,
        },
        segment_report(golden, golden_pred),
    )
    return {"cv": cv, "golden": gold}


__all__ = [
    "ARTIFACTS",
    "run_benchmark",
    "group_folds",
    "load_golden",
    "load_train_pool",
    "print_summary",
    "segment_report",
    "summarize",
    "write_report",
]
