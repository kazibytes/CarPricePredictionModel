"""The shipped model: encoder + LightGBM boosters + conformal offset in one file.

`PricePredictor` is the only inference path; the API and the retraining gate both use it.
The file stores boosters as LightGBM model strings (not pickled objects), so it survives
Python upgrades and only depends on the lightgbm version.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd

from carprice.encoding import RARE, Encoder
from carprice.schema import CarInput, to_frame

FORMAT_VERSION = 1
CURRENCY = "PKR"


@dataclass
class PricePredictor:
    encoder: Encoder
    boosters: dict[str, lgb.Booster]  # keys: "mid" (point), "low" (P10), "high" (P90)
    conformal_offset: float  # log-price units added to both sides of the raw P10..P90 band
    metadata: dict = field(default_factory=dict)

    @property
    def version(self) -> str:
        return self.metadata.get("version", "unversioned")

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """Prices in PKR with columns price_low, price_mid, price_high (low <= mid <= high)."""
        x = self.encoder.transform(df)
        mid = self.boosters["mid"].predict(x)
        low = self.boosters["low"].predict(x) - self.conformal_offset
        high = self.boosters["high"].predict(x) + self.conformal_offset
        low, high = np.minimum(low, mid), np.maximum(high, mid)
        return pd.DataFrame(
            {"price_low": np.exp(low), "price_mid": np.exp(mid), "price_high": np.exp(high)},
            index=df.index,
        )

    def canonicalize(self, car: CarInput) -> CarInput:
        """Match free-text categories to the training spelling ('toyota' -> 'Toyota')."""
        updates = {}
        for field_name, column in (("make", "make"), ("city", "city")):
            known = {v.lower(): v for v in self.encoder.vocab[column] if v != RARE}
            updates[field_name] = known.get(
                getattr(car, field_name).lower(), getattr(car, field_name)
            )
        return car.model_copy(update=updates)

    def warnings_for(self, car: CarInput) -> list[str]:
        warnings = []
        if car.make not in self.encoder.vocab["make"]:
            warnings.append(f"Unknown make '{car.make}': estimate is a generic guess.")
        elif f"{car.make} {car.model_name}" not in self.encoder.vocab["make_model"]:
            warnings.append(f"Rare or unknown model '{car.make} {car.model_name}': low confidence.")
        if car.model_year < 1990:
            warnings.append("Pre-1990 cars are priced by collectors; treat the range as rough.")
        if car.engine_capacity is None:
            warnings.append("Engine size not given; accuracy is lower.")
        return warnings

    def predict_one(self, car: CarInput) -> dict:
        car = self.canonicalize(car)
        row = self.predict(to_frame([car])).iloc[0]
        return {
            "predicted_price": float(row["price_mid"]),
            "price_low": float(row["price_low"]),
            "price_high": float(row["price_high"]),
            "currency": CURRENCY,
            "model_version": self.version,
            "warnings": self.warnings_for(car),
        }

    def save(self, path: str | Path) -> None:
        joblib.dump(
            {
                "format": FORMAT_VERSION,
                "encoder": self.encoder.to_dict(),
                "boosters": {k: b.model_to_string() for k, b in self.boosters.items()},
                "conformal_offset": self.conformal_offset,
                "metadata": self.metadata,
            },
            path,
            compress=3,
        )

    @classmethod
    def load(cls, path: str | Path) -> PricePredictor:
        state = joblib.load(path)
        if state.get("format") != FORMAT_VERSION:
            raise ValueError(f"unsupported model file format: {state.get('format')}")
        return cls(
            encoder=Encoder.from_dict(state["encoder"]),
            boosters={k: lgb.Booster(model_str=s) for k, s in state["boosters"].items()},
            conformal_offset=state["conformal_offset"],
            metadata=state["metadata"],
        )
