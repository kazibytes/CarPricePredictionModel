"""Optuna search for LightGBM. Scored on out-of-fold predictions of the train pool (all 5
grouped folds); the golden set is never loaded.

uv run python -u training/tune_lightgbm.py --trials 60
"""

from __future__ import annotations

import argparse
import json

import lightgbm as lgb
import numpy as np
import optuna

from common import ARTIFACTS, group_folds, load_train_pool, summarize
from run_lightgbm import encode

optuna.logging.set_verbosity(optuna.logging.WARNING)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=60)
    parser.add_argument("--features", type=int, default=2)
    parser.add_argument("--lr", type=float, default=0.04)
    args = parser.parse_args()

    train = load_train_pool()
    y = np.log(train["price"].astype(float)).to_numpy()
    folds = []
    for fit_idx, val_idx in group_folds(train):
        x_fit, x_val = encode(args.features, train.iloc[fit_idx], train.iloc[val_idx])
        folds.append((x_fit, y[fit_idx], x_val, y[val_idx], val_idx))

    def objective(trial: optuna.Trial) -> float:
        params = {
            "objective": trial.suggest_categorical("objective", ["regression", "huber"]),
            "learning_rate": args.lr,
            "num_leaves": trial.suggest_int("num_leaves", 15, 255, log=True),
            "min_child_samples": trial.suggest_int("min_child_samples", 5, 80, log=True),
            "feature_fraction": trial.suggest_float("feature_fraction", 0.4, 1.0),
            "bagging_fraction": trial.suggest_float("bagging_fraction", 0.5, 1.0),
            "bagging_freq": 1,
            "reg_lambda": trial.suggest_float("reg_lambda", 0.1, 50.0, log=True),
            "reg_alpha": trial.suggest_float("reg_alpha", 1e-3, 5.0, log=True),
            "cat_smooth": trial.suggest_float("cat_smooth", 1.0, 100.0, log=True),
            "cat_l2": trial.suggest_float("cat_l2", 1.0, 50.0, log=True),
            "min_data_per_group": trial.suggest_int("min_data_per_group", 10, 200, log=True),
            "max_cat_to_onehot": trial.suggest_int("max_cat_to_onehot", 4, 16),
            "max_bin": trial.suggest_categorical("max_bin", [127, 255, 511]),
            "extra_trees": trial.suggest_categorical("extra_trees", [False, True]),
            "seed": 42,
            "verbose": -1,
        }
        if params["objective"] == "huber":
            params["alpha"] = trial.suggest_float("huber_alpha", 0.1, 0.6)
        oof = np.zeros(len(train))
        iters = []
        for x_fit, y_fit, x_val, y_val, val_idx in folds:
            model = lgb.train(
                params,
                lgb.Dataset(x_fit, y_fit),
                num_boost_round=8000,
                valid_sets=[lgb.Dataset(x_val, y_val)],
                callbacks=[lgb.early_stopping(150, verbose=False)],
            )
            oof[val_idx] = np.exp(model.predict(x_val, num_iteration=model.best_iteration))
            iters.append(int(model.best_iteration))
        m = summarize(train["price"], oof)
        trial.set_user_attr("metrics", m)
        trial.set_user_attr("iterations", iters)
        print(
            f"trial {trial.number:>3} mdape={m['mdape']:.4f} rmsle={m['rmsle']:.4f} "
            f"w10={m['within_10pct']:.4f} it={int(np.mean(iters))} {trial.params}",
            flush=True,
        )
        return m["mdape"]

    study = optuna.create_study(
        study_name="lightgbm_v1",
        storage=f"sqlite:///{ARTIFACTS / 'optuna_lightgbm.db'}",
        load_if_exists=True,
        direction="minimize",
        sampler=optuna.samplers.TPESampler(seed=42, n_startup_trials=15),
    )
    if not study.trials:
        study.enqueue_trial(  # lightgbm_v0 defaults as the reference point
            {
                "objective": "regression",
                "num_leaves": 63,
                "min_child_samples": 20,
                "feature_fraction": 0.8,
                "bagging_fraction": 0.8,
                "reg_lambda": 5.0,
                "reg_alpha": 0.001,
                "cat_smooth": 20.0,
                "cat_l2": 10.0,
                "min_data_per_group": 30,
                "max_cat_to_onehot": 4,
                "max_bin": 255,
                "extra_trees": False,
            }
        )
    remaining = args.trials - len(study.trials)
    if remaining > 0:
        study.optimize(objective, n_trials=remaining)
    best = study.best_trial
    print("BEST", best.number, best.user_attrs["metrics"], flush=True)
    out = {**best.params, "learning_rate": args.lr, "features": args.features}
    out["iterations"] = best.user_attrs["iterations"]
    out["cv_metrics"] = best.user_attrs["metrics"]
    (ARTIFACTS / "lightgbm_v1_params.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
