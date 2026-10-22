"""Do monotone constraints / fewer location features fix the failed sanity checks, and what do
they cost in accuracy? CV on the train pool only (the golden set is not loaded).

uv run python -u training/experiment_constraints.py
"""

from __future__ import annotations

import json

import lightgbm as lgb
import numpy as np

from carprice.encoding import Encoder, monotone_constraints
from carprice.predictor import PricePredictor
from carprice.sanity import run_all
from common import ARTIFACTS, group_folds, load_train_pool, print_summary, summarize
from train_final import base_params

MONO = {"mileage": -1, "model_year": 1, "age": -1}
VARIANTS = {
    "A_baseline": {"drop": (), "rules": {}},
    "B_mono": {"drop": (), "rules": MONO | {"km_per_year": -1}},
    "C_mono_no_kmpy": {"drop": ("km_per_year",), "rules": MONO},
    "D_mono_no_kmpy_no_regin": {"drop": ("km_per_year", "registered_in"), "rules": MONO},
}


def main() -> None:
    tuned = json.loads((ARTIFACTS / "lightgbm_v1_params.json").read_text())
    params = base_params(tuned) | {"objective": "huber", "alpha": tuned["huber_alpha"]}
    train = load_train_pool()
    y = np.log(train["price"].astype(float)).to_numpy()
    folds = group_folds(train)

    for name, cfg in VARIANTS.items():
        oof, iters = np.zeros(len(train)), []
        for fit_idx, val_idx in folds:
            enc = Encoder(tuned["features"], drop=cfg["drop"]).fit(train.iloc[fit_idx])
            x_fit, x_val = enc.transform(train.iloc[fit_idx]), enc.transform(train.iloc[val_idx])
            p = params | {"monotone_constraints": monotone_constraints(x_fit.columns, cfg["rules"])}
            model = lgb.train(
                p,
                lgb.Dataset(x_fit, y[fit_idx]),
                num_boost_round=8000,
                valid_sets=[lgb.Dataset(x_val, y[val_idx])],
                callbacks=[lgb.early_stopping(150, verbose=False)],
            )
            oof[val_idx] = np.exp(model.predict(x_val, num_iteration=model.best_iteration))
            iters.append(int(model.best_iteration))
        print_summary(f"{name} CV", summarize(train["price"], oof))

        enc = Encoder(tuned["features"], drop=cfg["drop"]).fit(train)
        x = enc.transform(train)
        p = params | {"monotone_constraints": monotone_constraints(x.columns, cfg["rules"])}
        booster = lgb.train(p, lgb.Dataset(x, y), num_boost_round=round(np.mean(iters) * 1.1))
        predictor = PricePredictor(enc, {"mid": booster, "low": booster, "high": booster}, 0.0)
        for check in run_all(predictor, train):
            if "band" not in check.name:
                print("   ", check, flush=True)


if __name__ == "__main__":
    main()
