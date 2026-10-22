import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from carprice.predictor import PricePredictor
from carprice.schema import CarInput, to_frame
from conftest import training_frame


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
    path = tmp_path / "model.json.gz"
    predictor.save(path)
    loaded = PricePredictor.load(path)
    frame = training_frame(100)
    pd.testing.assert_frame_equal(predictor.predict(frame), loaded.predict(frame))
    assert loaded.version == "test-1"


def test_load_rejects_unknown_format(tmp_path):
    import gzip
    import json

    path = tmp_path / "bad.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump({"format": 999}, handle)
    with pytest.raises(ValueError, match="unsupported"):
        PricePredictor.load(path)


def test_load_refuses_pickle_files(tmp_path):
    """A joblib/pickle file must never be unpickled by the loader."""
    import pickle

    class Boom:
        def __reduce__(self):
            return (pytest.fail, ("pickle payload was executed",))

    path = tmp_path / "evil.joblib"
    path.write_bytes(pickle.dumps(Boom()))
    with pytest.raises(ValueError, match="not a format-2"):
        PricePredictor.load(path)


def test_saved_file_is_plain_gzip_json(predictor, tmp_path):
    import gzip
    import json

    path = tmp_path / "model.json.gz"
    predictor.save(path)
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        state = json.load(handle)
    assert state["format"] == 2 and set(state["boosters"]) == {"mid", "low", "high"}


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
