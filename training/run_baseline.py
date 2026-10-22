"""Baseline 0: 5-fold grouped CV on the train pool, then one evaluation on the golden set.

uv run python training/run_baseline.py
"""

from __future__ import annotations

import numpy as np

from carprice.baseline import MedianBaseline
from common import (
    group_folds,
    load_golden,
    load_train_pool,
    print_summary,
    segment_report,
    summarize,
    write_report,
)


def main() -> None:
    train = load_train_pool()
    golden = load_golden()

    oof = np.zeros(len(train))
    for fit_idx, val_idx in group_folds(train):
        model = MedianBaseline().fit(train.iloc[fit_idx])
        oof[val_idx] = model.predict(train.iloc[val_idx])
    cv = summarize(train["price"], oof)
    print_summary("baseline0 CV (train pool)", cv)

    final = MedianBaseline().fit(train)
    golden_pred = final.predict(golden)
    gold = summarize(golden["price"], golden_pred)
    print_summary("baseline0 GOLDEN", gold)

    write_report(
        "baseline0",
        {"cv": cv, "golden": gold},
        segment_report(golden, golden_pred).assign(split="golden"),
    )


if __name__ == "__main__":
    main()
