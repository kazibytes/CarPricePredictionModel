import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from carprice.encoding import Encoder
from carprice.predictor import PricePredictor
from carprice.schema import CarInput, to_frame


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


@pytest.fixture(scope="module")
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


def car(**overrides) -> CarInput:
    fields = {
        "make": "Toyota",
        "model_name": "Corolla",
        "variant": "GLi",
        "model_year": 2015,
        "mileage": 80_000,
        "engine_capacity": 1300,
        "transmission": "Manual",
        "assembly": "Local",
        "city": "Lahore",
        "registered_in": "Lahore",
    }
    return CarInput(**(fields | overrides))


def test_band_is_ordered_and_positive(predictor):
    out = predictor.predict(training_frame(200))
    assert (out["price_low"] > 0).all()
    assert (out["price_low"] <= out["price_mid"]).all()
    assert (out["price_mid"] <= out["price_high"]).all()


def test_save_load_roundtrip_is_identical(predictor, tmp_path):
    path = tmp_path / "model.joblib"
    predictor.save(path)
    loaded = PricePredictor.load(path)
    frame = training_frame(100)
    pd.testing.assert_frame_equal(predictor.predict(frame), loaded.predict(frame))
    assert loaded.version == "test-1"


def test_load_rejects_unknown_format(tmp_path):
    import joblib

    path = tmp_path / "bad.joblib"
    joblib.dump({"format": 999}, path)
    with pytest.raises(ValueError, match="unsupported"):
        PricePredictor.load(path)


def test_predict_one_contract(predictor):
    result = predictor.predict_one(car(make="toyota", city="lahore"))
    assert result["currency"] == "PKR"
    assert result["model_version"] == "test-1"
    assert result["price_low"] <= result["predicted_price"] <= result["price_high"]
    assert result["warnings"] == []


def test_unknown_make_warns_but_still_predicts(predictor):
    result = predictor.predict_one(car(make="Zzyzx", model_name="Nope"))
    assert np.isfinite(result["predicted_price"])
    assert any("Unknown make" in w for w in result["warnings"])


def test_missing_engine_and_classic_year_warn(predictor):
    result = predictor.predict_one(car(engine_capacity=None, model_year=1975))
    assert len(result["warnings"]) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"model_year": 1800},
        {"mileage": -5},
        {"transmission": "CVT"},
        {"engine_capacity": 50},
        {"make": ""},
    ],
)
def test_request_validation_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        car(**bad)


def test_to_frame_marks_unregistered_and_normalises_city():
    frame = to_frame([car(registered_in=None, city="  lahore ")])
    assert not frame.loc[0, "is_registered"]
    assert pd.isna(frame.loc[0, "registered_in"])
    assert frame.loc[0, "city"] == "Lahore"
