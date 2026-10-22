"""Behavioural checks a model must pass before it can be promoted (retrain gate, stage S5).

These guard against failures that aggregate metrics miss: a newer car priced below an older
one, a high-mileage car priced above a low-mileage one, a broken price band, or a crash on a
car the model has never seen.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from carprice.predictor import PricePredictor
from carprice.schema import CarInput

# Popular cars with typical specs: (make, model_name, variant, engine_cc, transmission, assembly)
REFERENCE_SPECS = [
    ("Toyota", "Corolla", "GLi 1.3", 1300, "Manual", "Local"),
    ("Honda", "Civic", "VTi Oriel 1.8", 1800, "Automatic", "Local"),
    ("Honda", "City", "1.3 i-VTEC", 1300, "Manual", "Local"),
    ("Suzuki", "Cultus", "VXRi", 1000, "Manual", "Local"),
    ("Suzuki", "Mehran", "VX", 800, "Manual", "Local"),
    ("Toyota", "Vitz", "F 1.0", 1000, "Automatic", "Imported"),
    ("Toyota", "Prado", "TX 2.7", 2700, "Automatic", "Imported"),
]
YEARS = [2006, 2009, 2012, 2015, 2018, 2021]
MILEAGES = [10_000, 50_000, 100_000, 150_000, 250_000]
CITIES = ["Lahore", "Karachi", "Islamabad", "Peshawar"]


@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def __str__(self) -> str:
        return f"[{'PASS' if self.passed else 'FAIL'}] {self.name}: {self.detail}"


def _car(spec, year=2015, mileage=80_000, city="Lahore", **overrides) -> CarInput:
    make, model, variant, cc, transmission, assembly = spec
    fields = {
        "make": make,
        "model_name": model,
        "variant": variant,
        "model_year": year,
        "mileage": mileage,
        "engine_capacity": cc,
        "fuel_type": "Petrol",
        "transmission": transmission,
        "assembly": assembly,
        "city": city,
        "registered_in": city,
    }
    return CarInput(**(fields | overrides))


def _mid(predictor: PricePredictor, cars: list[CarInput]) -> np.ndarray:
    from carprice.schema import to_frame

    return predictor.predict(to_frame(cars))["price_mid"].to_numpy()


def check_year_monotonic(predictor, tolerance=0.05, min_total_gain=1.3) -> Check:
    bad = []
    for spec in REFERENCE_SPECS:
        cars = [_car(spec, year=y, mileage=max(5_000, (2024 - y) * 12_000)) for y in YEARS]
        prices = _mid(predictor, cars)
        steps_ok = all(b >= a * (1 - tolerance) for a, b in zip(prices, prices[1:], strict=False))
        if not steps_ok or prices[-1] / prices[0] < min_total_gain:
            bad.append(f"{spec[0]} {spec[1]}: {np.round(prices / 1e6, 2).tolist()}")
    return Check(
        "newer cars cost more", not bad, "; ".join(bad) or f"{len(REFERENCE_SPECS)} cars ok"
    )


def check_mileage_monotonic(predictor, tolerance=0.08, min_total_drop=0.98) -> Check:
    """Mileage must not raise the price end-to-end, and no single step may jump by > tolerance.

    The thresholds are deliberately loose: within a model-year, asking prices fall only ~1-8%
    per +100k km in the data (Mehran/Cultus ~1%, Corolla ~5%, Prado ~8%), so a tree model
    wobbles by a few percent. We guard against a wrong *direction*, not against noise.
    """
    bad = []
    for spec in REFERENCE_SPECS:
        prices = _mid(predictor, [_car(spec, year=2016, mileage=m) for m in MILEAGES])
        steps_ok = all(b <= a * (1 + tolerance) for a, b in zip(prices, prices[1:], strict=False))
        if not steps_ok or prices[0] / prices[-1] < min_total_drop:
            bad.append(f"{spec[0]} {spec[1]}: {np.round(prices / 1e6, 2).tolist()}")
    return Check(
        "higher mileage costs less", not bad, "; ".join(bad) or f"{len(REFERENCE_SPECS)} cars ok"
    )


def check_band_valid(predictor) -> Check:
    from carprice.schema import to_frame

    cars = [_car(s, year=y) for s in REFERENCE_SPECS for y in YEARS]
    out = predictor.predict(to_frame(cars))
    rel = (out["price_high"] - out["price_low"]) / out["price_mid"]
    ordered = bool(
        ((out["price_low"] <= out["price_mid"]) & (out["price_mid"] <= out["price_high"])).all()
    )
    sane = bool(rel.between(0.02, 2.0).all())
    return Check(
        "price band ordered and sensible",
        ordered and sane,
        f"ordered={ordered}, relative width {rel.min():.2f}..{rel.max():.2f}",
    )


def check_city_effect_small(predictor, max_spread=0.30) -> Check:
    """Data shows city effects of -10%..+8% around the model-year median (max spread ~18%)."""
    worst = 0.0
    for spec in REFERENCE_SPECS:
        prices = _mid(predictor, [_car(spec, city=c) for c in CITIES])
        worst = max(worst, float(prices.max() / prices.min() - 1))
    return Check("city changes price only slightly", worst <= max_spread, f"max spread {worst:.1%}")


def check_unseen_inputs(predictor) -> Check:
    cases = [
        _car(REFERENCE_SPECS[0], make="Zzyzx", model_name="Nonexistent"),
        _car(REFERENCE_SPECS[0], city="Atlantis", registered_in=None),
        _car(REFERENCE_SPECS[0], engine_capacity=None, fuel_type="Unknown"),
        _car(REFERENCE_SPECS[0], model_year=1962, mileage=0),
    ]
    try:
        results = [predictor.predict_one(c) for c in cases]
    except Exception as exc:  # noqa: BLE001
        return Check("unseen inputs do not crash", False, repr(exc))
    finite = all(np.isfinite(r["predicted_price"]) and r["predicted_price"] > 0 for r in results)
    warned = bool(results[0]["warnings"])
    return Check(
        "unseen inputs do not crash", finite and warned, f"finite={finite}, warned={warned}"
    )


def check_reference_cells(
    predictor, reference: pd.DataFrame, max_median=0.08, max_worst=0.35
) -> Check:
    """The median car of each well-populated (model, year) cell is priced near the cell median."""
    df = reference.assign(make_model=reference["make"] + " " + reference["model_name"])
    cells = df.groupby(["make_model", "model_year"]).filter(lambda g: len(g) >= 40)
    errors = []
    for (_, _), g in cells.groupby(["make_model", "model_year"]):
        row = g.iloc[[0]].copy()
        for col in (
            "variant",
            "fuel_type",
            "transmission",
            "assembly",
            "city",
            "registered_in",
            "color_group",
        ):
            row[col] = g[col].mode().iloc[0] if g[col].notna().any() else None
        row["mileage"] = int(g["mileage"].median())
        row["engine_capacity"] = g["engine_capacity"].mode().iloc[0]
        row["is_registered"] = bool(g["is_registered"].mean() > 0.5)
        pred = predictor.predict(row)["price_mid"].iloc[0]
        errors.append(abs(pred / g["price"].median() - 1))
    if not errors:
        return Check("reference cells match market medians", False, "no reference cells found")
    med, worst = float(np.median(errors)), float(np.max(errors))
    return Check(
        "reference cells match market medians",
        med <= max_median and worst <= max_worst,
        f"{len(errors)} cells, median deviation {med:.1%}, worst {worst:.1%}",
    )


def run_all(predictor: PricePredictor, reference: pd.DataFrame | None = None) -> list[Check]:
    checks = [
        check_year_monotonic(predictor),
        check_mileage_monotonic(predictor),
        check_band_valid(predictor),
        check_city_effect_small(predictor),
        check_unseen_inputs(predictor),
    ]
    if reference is not None:
        checks.append(check_reference_cells(predictor, reference))
    return checks
