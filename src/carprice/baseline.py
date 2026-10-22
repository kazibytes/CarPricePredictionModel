"""Baseline 0: median asking price of comparable cars.

Every model must beat this. It also doubles as a sanity fallback for the API. Peer groups,
finest first: (make, model, year) -> (make, model, 3-year bucket) -> (make, model) ->
(make, year bucket) -> make -> global.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LEVELS: list[list[str]] = [
    ["make", "model_name", "model_year"],
    ["make", "model_name", "year_bucket"],
    ["make", "model_name"],
    ["make", "year_bucket"],
    ["make"],
]


class MedianBaseline:
    def __init__(self, min_group: int = 3):
        self.min_group = min_group
        self._tables: list[pd.Series] = []
        self._global = float("nan")

    @staticmethod
    def _prepare(df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(year_bucket=(df["model_year"].astype("float64") // 3))

    def fit(self, df: pd.DataFrame) -> MedianBaseline:
        df = self._prepare(df)
        logp = np.log(df["price"].astype("float64"))
        self._tables = []
        for keys in LEVELS:
            grouped = logp.groupby([df[k] for k in keys])
            medians = grouped.median()
            self._tables.append(medians[grouped.size() >= self.min_group])
        self._global = float(logp.median())
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        df = self._prepare(df)
        pred = pd.Series(np.nan, index=df.index)
        for keys, table in zip(LEVELS, self._tables, strict=True):
            index = pd.MultiIndex.from_frame(df[keys]) if len(keys) > 1 else pd.Index(df[keys[0]])
            looked_up = pd.Series(table.reindex(index).to_numpy(), index=df.index)
            pred = pred.fillna(looked_up)
        return np.exp(pred.fillna(self._global).to_numpy())
