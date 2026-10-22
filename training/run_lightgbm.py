"""LightGBM on log(price), same protocol as the other contenders (see common.run_benchmark).

uv run python -u training/run_lightgbm.py [--name lightgbm_v0]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from carprice.features import CATEGORICAL, build_features
from common import run_benchmark

RARE_BELOW = 15  # categories seen fewer times than this in the fit data become "(rare)"


def encode(version: int, fit_df: pd.DataFrame, *frames: pd.DataFrame) -> list[pd.DataFrame]:
    """Features with LightGBM category dtype; vocab and rare-grouping come from fit_df only."""
    fit_x = build_features(fit_df, version)
    out_fit = fit_x.copy()
    others = [build_features(f, version) for f in frames]
    for col in CATEGORICAL:
        counts = fit_x[col].value_counts()
        vocab = sorted(counts[counts >= RARE_BELOW].index.tolist()) + ["(rare)"]
        dtype = pd.CategoricalDtype(vocab)
        for frame in (out_fit, *others):
            values = frame[col].where(frame[col].isin(vocab), "(rare)")
            frame[col] = values.astype(dtype)
    return [out_fit, *others]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="lightgbm_v0")
    parser.add_argument("--features", type=int, default=2)
    parser.add_argument("--params-json", type=Path, help="tuned params from tune_lightgbm.py")
    parser.add_argument("--lr", type=float, default=0.05)
    parser.add_argument("--leaves", type=int, default=63)
    parser.add_argument("--min-child", type=int, default=20)
    parser.add_argument("--l2", type=float, default=5.0)
    parser.add_argument("--cat-smooth", type=float, default=20.0)
    parser.add_argument("--max-iter", type=int, default=6000)
    args = parser.parse_args()

    params = {
        "objective": "regression",
        "learning_rate": args.lr,
        "num_leaves": args.leaves,
        "min_child_samples": args.min_child,
        "reg_lambda": args.l2,
        "cat_smooth": args.cat_smooth,
        "min_data_per_group": 30,
        "feature_fraction": 0.8,
        "bagging_fraction": 0.8,
        "bagging_freq": 1,
        "seed": 42,
        "verbose": -1,
    }

    if args.params_json:
        tuned = json.loads(args.params_json.read_text())
        args.features = tuned.pop("features", args.features)
        for meta in ("iterations", "cv_metrics"):
            tuned.pop(meta, None)
        if "huber_alpha" in tuned:
            tuned["alpha"] = tuned.pop("huber_alpha")
        params.update(tuned)

    def cv_fit_predict(fit_df, val_df):
        x_fit, x_val = encode(args.features, fit_df, val_df)
        y_fit, y_val = np.log(fit_df["price"].astype(float)), np.log(val_df["price"].astype(float))
        model = lgb.train(
            params,
            lgb.Dataset(x_fit, y_fit),
            num_boost_round=args.max_iter,
            valid_sets=[lgb.Dataset(x_val, y_val)],
            callbacks=[lgb.early_stopping(200, verbose=False)],
        )
        return np.exp(
            model.predict(x_val, num_iteration=model.best_iteration)
        ), model.best_iteration

    def final_fit_predict(train_df, golden_df, n_iter):
        x_train, x_gold = encode(args.features, train_df, golden_df)
        model = lgb.train(
            params,
            lgb.Dataset(x_train, np.log(train_df["price"].astype(float))),
            num_boost_round=n_iter,
        )
        return np.exp(model.predict(x_gold))

    run_benchmark(args.name, cv_fit_predict, final_fit_predict, vars(args) | params)


if __name__ == "__main__":
    main()
