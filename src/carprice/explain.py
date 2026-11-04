"""What moved the price: per-column contributions, grouped into the details a person typed.

LightGBM can split one prediction (in log-price units) into a starting point plus one
contribution per column (`pred_contrib`). The model has ~110 columns, many derived from the same
input (the year gives `model_year`, `age` and `is_classic`), so the contributions are summed per
input.

Each input is reported as its effect in rupees *on this price*: the estimate with it, minus the
estimate without it (its contribution set to zero). That is exact, always defined, and reads the
way people ask the question ("without the model year this car would be 4 lacs cheaper"). The
effects do not add up to the price difference from a typical car, because the model multiplies
factors.
"""

from __future__ import annotations

import math

# Order matters only for ties; the API sorts by size.
FACTOR_FIELDS = (
    "model",
    "year",
    "mileage",
    "engine",
    "transmission",
    "assembly",
    "city",
    "registered",
    "color",
)

_GROUPS: dict[str, str] = {}
for _field, _columns in {
    "model": ("make", "model_name", "make_model", "variant", "title_displacement"),
    "year": ("model_year", "age", "is_classic"),
    "mileage": ("mileage", "km_per_year", "mileage_round"),
    "engine": ("engine_capacity", "engine_vs_title", "is_ev", "fuel_type"),
    "transmission": ("transmission",),
    "assembly": ("assembly",),
    "city": ("city",),
    "registered": ("registered_in", "is_registered"),
    "color": ("color_group",),
}.items():
    for _column in _columns:
        _GROUPS[_column] = _field


def factor_of(column: str) -> str:
    """The input a model column belongs to. Title-word flags (`tok_...`) come from the variant."""
    if column.startswith("tok_"):
        return "model"
    try:
        return _GROUPS[column]
    except KeyError:
        raise KeyError(
            f"model column '{column}' has no factor group (see carprice/explain.py)"
        ) from None


def group_contributions(columns: list[str], contributions: list[float]) -> dict[str, float]:
    """Sum per-column contributions (the bias term already removed) into one number per input."""
    totals = dict.fromkeys(FACTOR_FIELDS, 0.0)
    for column, value in zip(columns, contributions, strict=True):
        totals[factor_of(column)] += float(value)
    return totals


def effects_in_pkr(price: float, log_contributions: dict[str, float]) -> dict[str, float]:
    """Price with the input minus price without it, in rupees: price * (1 - exp(-c))."""
    return {field: price * (1.0 - math.exp(-c)) for field, c in log_contributions.items()}
