"""CatBoost on log(price): 5-fold grouped CV on the train pool, then one golden evaluation.

uv run python training/run_catboost.py [--name catboost_v0] [--depth 8] [--lr 0.08]

Model selection uses CV only. The golden set is scored once, by a model refit on the whole
train pool with a fixed iteration count (no early stopping against golden data).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor, Pool

from carprice.features import CATEGORICAL, build_features
from common import (
    ARTIFACTS,
    group_folds,
    load_golden,
    load_train_pool,
    print_summary,
    segment_report,
    summarize,
    write_report,
)

EXTRA_PARAMS: dict = {}


def make_model(args, iterations: int, early_stopping: bool) -> CatBoostRegressor:
    return CatBoostRegressor(
        loss_function="RMSE",
        iterations=iterations,
        learning_rate=args.lr,
        depth=args.depth,
        l2_leaf_reg=args.l2,
        random_seed=42,
        od_type="Iter" if early_stopping else None,
        od_wait=150 if early_stopping else None,
        use_best_model=early_stopping,
        verbose=0,
        allow_writing_files=False,
        **EXTRA_PARAMS,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="catboost_v0")
    parser.add_argument("--depth", type=int, default=8)
    parser.add_argument("--lr", type=float, default=0.08)
    parser.add_argument("--l2", type=float, default=3.0)
    parser.add_argument("--max-iter", type=int, default=3000)
    parser.add_argument(
        "--params-json", type=Path, help="tuned params from tune_catboost.py (overrides flags)"
    )
    args = parser.parse_args()
    if args.params_json:
        tuned = json.loads(args.params_json.read_text())
        args.depth = tuned.pop("depth")
        args.l2 = tuned.pop("l2_leaf_reg")
        args.lr = tuned.pop("learning_rate", args.lr)
        for meta in ("cv_rmsle_subset", "cv_mdape_subset", "best_iterations"):
            tuned.pop(meta, None)
        EXTRA_PARAMS.update(tuned)

    train, golden = load_train_pool(), load_golden()
    X, y = build_features(train), np.log(train["price"].astype("float64"))

    oof = np.zeros(len(train))
    best_iters = []
    for fold, (fit_idx, val_idx) in enumerate(group_folds(train), start=1):
        t0 = time.time()
        fit_pool = Pool(X.iloc[fit_idx], y.iloc[fit_idx], cat_features=CATEGORICAL)
        val_pool = Pool(X.iloc[val_idx], y.iloc[val_idx], cat_features=CATEGORICAL)
        model = make_model(args, args.max_iter, early_stopping=True)
        model.fit(fit_pool, eval_set=val_pool)
        oof[val_idx] = np.exp(model.predict(val_pool))
        best_iters.append(int(model.get_best_iteration()))
        fold_metrics = summarize(train["price"].iloc[val_idx], oof[val_idx])
        print_summary(f"fold {fold} ({time.time() - t0:.0f}s, it={best_iters[-1]})", fold_metrics)

    cv = summarize(train["price"], oof)
    print_summary(f"{args.name} CV", cv)

    final_iters = int(np.mean(best_iters) * 1.1)
    final = make_model(args, final_iters, early_stopping=False)
    final.fit(Pool(X, y, cat_features=CATEGORICAL))
    golden_pred = np.exp(final.predict(Pool(build_features(golden), cat_features=CATEGORICAL)))
    gold = summarize(golden["price"], golden_pred)
    print_summary(f"{args.name} GOLDEN", gold)

    importance = pd.Series(final.get_feature_importance(), index=X.columns).sort_values(
        ascending=False
    )
    print(importance.round(1).to_string())

    ARTIFACTS.mkdir(exist_ok=True)
    final.save_model(str(ARTIFACTS / f"{args.name}.cbm"))
    pd.DataFrame({"source_row": train["source_row"], "pred": oof}).to_parquet(
        ARTIFACTS / f"{args.name}_oof.parquet", index=False
    )
    worst = golden.assign(
        pred=golden_pred, ape=np.abs(golden_pred - golden["price"]) / golden["price"]
    )
    worst.sort_values("ape", ascending=False).head(100).to_csv(
        ARTIFACTS / f"{args.name}_worst_golden.csv", index=False
    )
    write_report(
        args.name,
        {
            "params": vars(args)
            | {"final_iterations": final_iters, "fold_best_iterations": best_iters},
            "cv": cv,
            "golden": gold,
            "feature_importance": importance.round(3).to_dict(),
        },
        segment_report(golden, golden_pred),
    )


if __name__ == "__main__":
    main()
