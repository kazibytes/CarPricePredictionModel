"""What moved the price: grouping model columns into the inputs a person typed."""

import math

import numpy as np
import pytest

from carprice.explain import (
    FACTOR_FIELDS,
    effects_in_pkr,
    factor_of,
    group_contributions,
)
from carprice.features import build_features
from carprice.schema import CarInput, to_frame

CAR = CarInput(
    make="Toyota",
    model_name="Corolla",
    variant="GLi",
    model_year=2015,
    mileage=80_000,
    engine_capacity=1300,
    transmission="Manual",
    assembly="Local",
    city="Lahore",
    registered_in="Lahore",
    color="White",
)


@pytest.mark.parametrize("version", [1, 2, 3])
def test_every_model_column_belongs_to_exactly_one_input(version):
    # a new feature without a group would silently lose its contribution: fail loudly instead
    frame = build_features(to_frame([CAR]), version)
    groups = {factor_of(column) for column in frame.columns}
    assert groups <= set(FACTOR_FIELDS)
    assert len(groups) >= 7


def test_a_column_nobody_assigned_is_an_error_not_a_silent_loss():
    with pytest.raises(KeyError, match="no factor group"):
        factor_of("brand_new_feature")


def test_title_word_flags_count_towards_the_model_input():
    assert factor_of("tok_altis") == "model"
    assert factor_of("model_year") == "year"
    assert factor_of("km_per_year") == "mileage"
    assert factor_of("is_ev") == "engine"
    assert factor_of("color_group") == "color"
    assert factor_of("is_registered") == "registered"


def test_contributions_are_summed_per_input_and_nothing_is_lost():
    columns = ["model_year", "age", "mileage", "tok_gli", "make"]
    totals = group_contributions(columns, [0.10, 0.05, -0.02, 0.01, 0.03])
    assert totals["year"] == pytest.approx(0.15)
    assert totals["mileage"] == pytest.approx(-0.02)
    assert totals["model"] == pytest.approx(0.04)
    assert sum(totals.values()) == pytest.approx(0.17)
    assert set(totals) == set(FACTOR_FIELDS)  # inputs with no columns are present, at zero
    assert totals["city"] == 0.0


def test_the_columns_and_contributions_must_line_up():
    with pytest.raises(ValueError):
        group_contributions(["mileage", "age"], [0.1])


def test_an_effect_is_the_price_with_the_input_minus_the_price_without_it():
    price = 5_000_000.0
    effects = effects_in_pkr(price, {"year": 0.2, "mileage": -0.1, "city": 0.0})
    assert effects["year"] == pytest.approx(price - price * math.exp(-0.2))
    assert effects["year"] > 0 > effects["mileage"]
    assert effects["city"] == 0.0
    # removing the effect really gives the price without the input
    assert price - effects["year"] == pytest.approx(price * math.exp(-0.2))


def test_the_explanation_agrees_with_the_estimate(predictor):
    explanation = predictor.explain(CAR)
    price = predictor.predict_one(CAR)["predicted_price"]
    assert set(explanation["effects"]) == set(FACTOR_FIELDS)
    assert explanation["typical_price"] > 0
    # the log contributions plus the starting point rebuild the point estimate
    rebuilt = explanation["typical_price"] * np.exp(
        sum(-math.log(1 - e / price) for e in explanation["effects"].values())
    )
    assert rebuilt == pytest.approx(price, rel=1e-6)


def test_a_newer_car_is_credited_for_its_year(predictor):
    old = predictor.explain(CAR.model_copy(update={"model_year": 2006}))["effects"]["year"]
    new = predictor.explain(CAR.model_copy(update={"model_year": 2021}))["effects"]["year"]
    assert new > old
