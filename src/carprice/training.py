"""Reusable training recipe: tuned LightGBM point model + P10/P90 band, conformally calibrated.

This is what the retraining pipeline runs. It mirrors `training/train_final.py` (the script that
produced v1.0.0) but has no scikit-learn dependency, supports recency sample weights, and can derive
its hyper-parameters from the metadata of the model currently in production.

Protocol: for each of three LightGBM models (Huber point model, quantile 0.1, quantile 0.9) run
K-fold CV grouped by listing (early stopping picks the number of rounds), then refit on all rows for
mean(best rounds) * iteration_factor. Out-of-fold P10/P90 predictions give conformity scores whose
(1-a)(1+1/n) quantile widens the band so the nominal 80% coverage is honest.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import lightgbm as lgb
import numpy as np
import pandas as pd

from carprice.encoding import Encoder
from carprice.metrics import summarize
from carprice.predictor import PricePredictor

LOW_Q, HIGH_Q = 0.1, 0.9
NOMINAL = HIGH_Q - LOW_Q
_OBJECTIVE_KEYS = ("objective", "alpha", "metric")


def fold_ids(groups: pd.Series, n_folds: int = 5, seed: str = "carprice-cv-v1") -> np.ndarray:
    """Deterministic fold per listing group (same car never straddles train/validation)."""
    lookup = {
        g: int.from_bytes(hashlib.sha256(f"{seed}|{g}".encode()).digest()[:8], "big") % n_folds
        for g in groups.unique()
    }
    return groups.map(lookup).to_numpy()


def recency_weights(
    post_date: pd.Series, halflife_days: float | None, floor: float = 0.05
) -> np.ndarray | None:
    """Weight 0.5 ** (age / halflife) relative to the newest listing; None = equal weights."""
    if not halflife_days:
        return None
    age_days = (post_date.max() - post_date).dt.days.to_numpy(dtype="float64")
    return np.maximum(0.5 ** (age_days / halflife_days), floor)


@dataclass(frozen=True)
class TrainConfig:
    params: dict  # structural LightGBM params (no objective), e.g. num_leaves, extra_trees
    huber_alpha: float
    feature_version: int = 2
    n_folds: int = 5
    max_rounds: int = 8000
    early_stopping_rounds: int = 150
    iteration_factor: float = 1.1
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_metadata(cls, metadata: dict, **overrides) -> TrainConfig:
        """Reuse the hyper-parameters of an already-trained model (e.g. the champion)."""
        mid = dict(metadata["params"]["mid"])
        alpha = float(mid.pop("alpha"))
        for key in _OBJECTIVE_KEYS:
            mid.pop(key, None)
        return cls(
            params=mid,
            huber_alpha=alpha,
            feature_version=int(metadata.get("feature_version", 2)),
            **overrides,
        )

    def for_model(self, name: str) -> dict:
        if name == "mid":
            return self.params | {"objective": "huber", "alpha": self.huber_alpha}
        q = LOW_Q if name == "low" else HIGH_Q
        return self.params | {"objective": "quantile", "alpha": q, "metric": "quantile"}


def _cv(
    df: pd.DataFrame,
    y: np.ndarray,
    weights: np.ndarray | None,
    params: dict,
    cfg: TrainConfig,
    folds: np.ndarray,
) -> tuple[np.ndarray, float]:
    """Out-of-fold predictions (log price) and the mean early-stopped number of rounds."""
    oof = np.zeros(len(df))
    best = []
    for k in range(cfg.n_folds):
        val = folds == k
        if not val.any() or val.all():
            continue
        fit = ~val
        encoder = Encoder(cfg.feature_version).fit(df[fit])
        x_fit, x_val = encoder.transform(df[fit]), encoder.transform(df[val])
        w_fit = weights[fit] if weights is not None else None
        w_val = weights[val] if weights is not None else None
        model = lgb.train(
            params,
            lgb.Dataset(x_fit, y[fit], weight=w_fit),
            num_boost_round=cfg.max_rounds,
            valid_sets=[lgb.Dataset(x_val, y[val], weight=w_val)],
            callbacks=[lgb.early_stopping(cfg.early_stopping_rounds, verbose=False)],
        )
        oof[val] = model.predict(x_val, num_iteration=model.best_iteration)
        best.append(model.best_iteration or cfg.max_rounds)
    return oof, float(np.mean(best))


def conformal_offset(y: np.ndarray, low: np.ndarray, high: np.ndarray) -> float:
    """CQR: widen [low, high] (log space) so coverage on exchangeable data reaches NOMINAL."""
    scores = np.maximum(low - y, y - high)
    level = min(1.0, NOMINAL * (1 + 1 / len(y)))
    return float(np.quantile(scores, level, method="higher"))


def fit_predictor(
    df: pd.DataFrame,
    cfg: TrainConfig,
    version: str,
    weights: np.ndarray | None = None,
    metadata: dict | None = None,
    log: Callable[[str], None] = lambda _msg: None,
) -> tuple[PricePredictor, dict]:
    """Train the three boosters on `df` (clean-data schema incl. price and listing_group)."""
    y = np.log(df["price"].astype("float64")).to_numpy()
    folds = fold_ids(df["listing_group"], cfg.n_folds)

    oof, rounds = {}, {}
    for name in ("mid", "low", "high"):
        log(f"cross-validating {name} model")
        oof[name], rounds[name] = _cv(df, y, weights, cfg.for_model(name), cfg, folds)
    offset = conformal_offset(y, oof["low"], oof["high"])
    raw_cov = float(np.mean((y >= oof["low"]) & (y <= oof["high"])))
    cal_cov = float(np.mean((y >= oof["low"] - offset) & (y <= oof["high"] + offset)))

    log("final fit on all rows")
    encoder = Encoder(cfg.feature_version).fit(df)
    x = encoder.transform(df)
    final_rounds = {n: max(1, round(r * cfg.iteration_factor)) for n, r in rounds.items()}
    boosters = {
        name: lgb.train(
            cfg.for_model(name),
            lgb.Dataset(x, y, weight=weights),
            num_boost_round=final_rounds[name],
        )
        for name in ("mid", "low", "high")
    }

    predictor = PricePredictor(
        encoder=encoder,
        boosters=boosters,
        conformal_offset=offset,
        metadata={
            "version": version,
            "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "feature_version": cfg.feature_version,
            "label": "PakWheels asking price, PKR",
            "n_train": len(df),
            "params": {
                "mid": cfg.for_model("mid"),
                "iterations": final_rounds,
            },
            "nominal_coverage": NOMINAL,
            **(metadata or {}),
        },
    )
    diagnostics = {
        "oof_point": summarize(df["price"], np.exp(oof["mid"])),
        "oof_coverage_raw": raw_cov,
        "oof_coverage_calibrated": cal_cov,
        "conformal_offset_log": offset,
        "cv_rounds": rounds,
        "final_rounds": final_rounds,
    }
    return predictor, diagnostics
