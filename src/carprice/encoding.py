"""Feature matrix for LightGBM: `build_features` plus a frozen categorical vocabulary.

The vocabulary (and the "(rare)" grouping of infrequent categories) is learned from the
fit data only and travels with the saved model, so training and inference encode identically.
"""

from __future__ import annotations

import pandas as pd

from carprice.features import CATEGORICAL, build_features

RARE_BELOW = 15  # categories seen fewer times than this in the fit data become "(rare)"
RARE = "(rare)"


class Encoder:
    def __init__(self, version: int = 2, rare_below: int = RARE_BELOW, drop: tuple[str, ...] = ()):
        self.version = version
        self.drop = tuple(drop)
        self.rare_below = rare_below
        self.vocab: dict[str, list[str]] = {}

    def fit(self, df: pd.DataFrame) -> Encoder:
        x = build_features(df, self.version)
        for col in [c for c in CATEGORICAL if c not in self.drop]:
            counts = x[col].value_counts()
            self.vocab[col] = sorted(counts[counts >= self.rare_below].index.tolist()) + [RARE]
        return self

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        x = build_features(df, self.version)
        for col in self.vocab:
            vocab = self.vocab[col]
            values = x[col].where(x[col].isin(vocab), RARE)
            x[col] = values.astype(pd.CategoricalDtype(vocab))
        return x.drop(columns=list(self.drop))

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "rare_below": self.rare_below,
            "drop": list(self.drop),
            "vocab": self.vocab,
        }

    @classmethod
    def from_dict(cls, state: dict) -> Encoder:
        enc = cls(state["version"], state["rare_below"], tuple(state.get("drop", ())))
        enc.vocab = state["vocab"]
        return enc


def monotone_constraints(columns, rules: dict[str, int]) -> list[int]:
    """LightGBM `monotone_constraints` list aligned with `columns` (0 = unconstrained)."""
    return [rules.get(c, 0) for c in columns]
