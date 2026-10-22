"""Blend the saved contenders in log space. Weights are fit on OOF predictions (CV) only.

uv run python training/blend.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor, Pool
from scipy.optimize import nnls

from carprice.features import CATEGORICAL, build_features
from common import ARTIFACTS, load_golden, load_train_pool, print_summary, summarize

MODELS = ["catboost_v0", "lightgbm_v0", "tf_embed_v0"]


def golden_preds(name: str, golden: pd.DataFrame) -> np.ndarray:
    path = ARTIFACTS / f"{name}_golden_pred.parquet"
    if path.exists():
        return (
            pd.read_parquet(path)
            .set_index("source_row")
            .loc[golden["source_row"], "pred"]
            .to_numpy()
        )
    model = CatBoostRegressor().load_model(str(ARTIFACTS / f"{name}.cbm"))
    return np.exp(model.predict(Pool(build_features(golden), cat_features=CATEGORICAL)))


def main() -> None:
    train, golden = load_train_pool(), load_golden()
    oof = np.column_stack(
        [
            np.log(
                pd.read_parquet(ARTIFACTS / f"{m}_oof.parquet")
                .set_index("source_row")
                .loc[train["source_row"], "pred"]
                .to_numpy()
            )
            for m in MODELS
        ]
    )
    gold = np.column_stack([np.log(golden_preds(m, golden)) for m in MODELS])
    y = np.log(train["price"].astype(float)).to_numpy()

    for i, m in enumerate(MODELS):
        print_summary(f"{m} CV", summarize(train["price"], np.exp(oof[:, i])))
        print_summary(f"{m} GOLDEN", summarize(golden["price"], np.exp(gold[:, i])))

    weights, _ = nnls(oof, y)
    weights = weights / weights.sum()
    print("weights", dict(zip(MODELS, weights.round(3), strict=True)))
    print_summary("blend CV", summarize(train["price"], np.exp(oof @ weights)))
    print_summary("blend GOLDEN", summarize(golden["price"], np.exp(gold @ weights)))
    equal = np.full(len(MODELS), 1 / len(MODELS))
    print_summary("equal blend CV", summarize(train["price"], np.exp(oof @ equal)))
    print_summary("equal blend GOLDEN", summarize(golden["price"], np.exp(gold @ equal)))


if __name__ == "__main__":
    main()
