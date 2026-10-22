"""Optuna search for CatBoost hyperparameters. Uses CV folds of the train pool only.

The golden set is never loaded here. Trials are scored on the first `--folds` of the 5 grouped
folds with a fixed learning rate (cheap ranking); the winner is then confirmed on all 5 folds
by run_catboost.py --params-json. The study is stored in SQLite so it can be resumed.

uv run python -u training/tune_catboost.py --trials 14
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np
import optuna
from catboost import CatBoostRegressor, Pool

from carprice.features import CATEGORICAL, build_features
from common import ARTIFACTS, group_folds, load_train_pool, summarize


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=14)
    parser.add_argument("--folds", type=int, default=2)
    parser.add_argument("--lr", type=float, default=0.1)
    parser.add_argument("--max-iter", type=int, default=2500)
    args = parser.parse_args()

    train = load_train_pool()
    X, y = build_features(train), np.log(train["price"].astype("float64"))
    folds = group_folds(train)[: args.folds]
    ARTIFACTS.mkdir(exist_ok=True)

    def objective(trial: optuna.Trial) -> float:
        params = {
            "depth": trial.suggest_int("depth", 6, 10),
            "l2_leaf_reg": trial.suggest_float("l2_leaf_reg", 1.0, 30.0, log=True),
            "random_strength": trial.suggest_float("random_strength", 0.1, 5.0, log=True),
            "bagging_temperature": trial.suggest_float("bagging_temperature", 0.0, 3.0),
            "border_count": trial.suggest_categorical("border_count", [64, 128, 254]),
            "max_ctr_complexity": trial.suggest_int("max_ctr_complexity", 1, 4),
            "one_hot_max_size": trial.suggest_categorical("one_hot_max_size", [2, 4, 10]),
        }
        t0 = time.time()
        rmsle, mdape, iters = [], [], []
        for fit_idx, val_idx in folds:
            model = CatBoostRegressor(
                loss_function="RMSE",
                iterations=args.max_iter,
                learning_rate=args.lr,
                od_type="Iter",
                od_wait=100,
                random_seed=42,
                verbose=0,
                allow_writing_files=False,
                **params,
            )
            val_pool = Pool(X.iloc[val_idx], y.iloc[val_idx], cat_features=CATEGORICAL)
            model.fit(
                Pool(X.iloc[fit_idx], y.iloc[fit_idx], cat_features=CATEGORICAL),
                eval_set=val_pool,
            )
            m = summarize(train["price"].iloc[val_idx], np.exp(model.predict(val_pool)))
            rmsle.append(m["rmsle"])
            mdape.append(m["mdape"])
            iters.append(int(model.get_best_iteration()))
        trial.set_user_attr("mdape", float(np.mean(mdape)))
        trial.set_user_attr("best_iterations", iters)
        print(
            f"trial {trial.number:>2} {time.time() - t0:>4.0f}s rmsle={np.mean(rmsle):.4f} "
            f"mdape={np.mean(mdape):.4f} it={iters} {params}",
            flush=True,
        )
        return float(np.mean(rmsle))

    study = optuna.create_study(
        study_name="catboost_v1",
        storage=f"sqlite:///{ARTIFACTS / 'optuna_catboost.db'}",
        load_if_exists=True,
        direction="minimize",
        sampler=optuna.samplers.TPESampler(seed=42, n_startup_trials=5),
    )
    study.enqueue_trial(  # the untuned v0 settings, as the reference point
        {
            "depth": 8,
            "l2_leaf_reg": 3.0,
            "random_strength": 1.0,
            "bagging_temperature": 1.0,
            "border_count": 254,
            "max_ctr_complexity": 4,
            "one_hot_max_size": 2,
        }
    )
    remaining = args.trials - len(study.trials)
    if remaining > 0:
        study.optimize(objective, n_trials=remaining)
    best = study.best_trial
    print("BEST", best.number, best.value, best.user_attrs, best.params, flush=True)
    (ARTIFACTS / "catboost_v1_params.json").write_text(
        json.dumps(
            {
                **best.params,
                "learning_rate": args.lr,
                "cv_rmsle_subset": best.value,
                "cv_mdape_subset": best.user_attrs["mdape"],
                "best_iterations": best.user_attrs["best_iterations"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
