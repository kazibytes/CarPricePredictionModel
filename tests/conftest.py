"""Shared fixtures: a tiny but real PricePredictor trained on synthetic listings."""

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest

from carprice.encoding import Encoder
from carprice.predictor import PricePredictor


def training_frame(n: int = 600) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    make_model = rng.choice([("Toyota", "Corolla"), ("Honda", "Civic"), ("Suzuki", "Alto")], n)
    year = rng.integers(2005, 2023, n)
    mileage = rng.integers(5_000, 200_000, n)
    base = np.where(
        make_model[:, 1] == "Alto", 1.2e6, np.where(make_model[:, 1] == "Civic", 3e6, 2.5e6)
    )
    price = base * (1 + (year - 2005) * 0.05) * (1 - mileage / 800_000) * rng.normal(1, 0.05, n)
    return pd.DataFrame(
        {
            "make": make_model[:, 0],
            "model_name": make_model[:, 1],
            "variant": "GLi",
            "model_year": year,
            "mileage": mileage,
            "engine_capacity": pd.array(rng.choice([660, 1300, 1800], n), dtype="Int64"),
            "fuel_type": "Petrol",
            "transmission": rng.choice(["Manual", "Automatic"], n),
            "assembly": "Local",
            "city": rng.choice(["Lahore", "Karachi"], n),
            "is_registered": True,
            "registered_in": "Lahore",
            "color_group": "white",
            "price": price,
        }
    )


@pytest.fixture(scope="session")
def predictor() -> PricePredictor:
    df = training_frame()
    encoder = Encoder(version=2, rare_below=1).fit(df)
    x, y = encoder.transform(df), np.log(df["price"])
    params = {"num_leaves": 8, "min_child_samples": 5, "verbose": -1, "seed": 0}
    boosters = {
        "mid": lgb.train(params | {"objective": "regression"}, lgb.Dataset(x, y), 60),
        "low": lgb.train(params | {"objective": "quantile", "alpha": 0.1}, lgb.Dataset(x, y), 60),
        "high": lgb.train(params | {"objective": "quantile", "alpha": 0.9}, lgb.Dataset(x, y), 60),
    }
    return PricePredictor(encoder, boosters, 0.02, {"version": "test-1"})
