"""Market facts for the result page and the Insights page, built from the cleaned listings.

Everything here is an aggregate: medians, quartiles, counts and shares, rounded, and only for groups
with enough listings. No individual listing (and no listing URL, id or text) is ever stored or
returned: the data file is committed with the service and shown to the public.

`build_market` turns the cleaned listings into a plain dict (saved as JSON by
`training/make_market.py`); `Market` answers the questions the API asks of it.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

FORMAT = 1
PRICE_STEP = 1_000  # prices are stored to the nearest 1,000 PKR
MILEAGE_STEP = 100

MIN_YEAR_POINT = 8  # listings of one model and year before its median is shown as a bar
MIN_SIMILAR = 10  # listings before "similar listings" statistics are shown
MIN_CELL = 30  # listings before an Insights filter combination exists at all
MIN_BAR = 10  # listings before a city or year bar is shown inside an Insights cell
TOP_MAKES = 12
TOP_CITIES = 12
CITY_BARS = 8
ALL = "ALL"


def _round(value: float, step: int) -> int:
    return int(round(float(value) / step) * step)


def _quartiles(prices: pd.Series) -> dict[str, int]:
    p25, p50, p75 = np.percentile(prices.to_numpy(dtype=float), [25, 50, 75])
    return {
        "n": int(len(prices)),
        "p25": _round(p25, PRICE_STEP),
        "p50": _round(p50, PRICE_STEP),
        "p75": _round(p75, PRICE_STEP),
    }


def build_market(listings: pd.DataFrame, source: dict[str, Any]) -> dict[str, Any]:
    """`listings` needs make, model_name, model_year, price, mileage, transmission, city."""
    df = listings.assign(make_model=listings["make"] + " " + listings["model_name"])
    return {
        "format": FORMAT,
        "source": source | {"listings": int(len(df))},
        "limits": {
            "min_year_point": MIN_YEAR_POINT,
            "min_similar": MIN_SIMILAR,
            "min_cell": MIN_CELL,
            "min_bar": MIN_BAR,
        },
        "models": _models(df),
        "insights": _insights(df),
    }


def _models(df: pd.DataFrame) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for make_model, group in df.groupby("make_model"):
        by_year: dict[str, Any] = {}
        window: dict[str, Any] = {}
        years = sorted(int(y) for y in group["model_year"].unique())
        for year in years:
            exact = group[group["model_year"] == year]["price"]
            if len(exact) >= MIN_YEAR_POINT:
                by_year[str(year)] = _quartiles(exact)
            near = group[group["model_year"].between(year - 1, year + 1)]["price"]
            if len(near) >= MIN_SIMILAR:
                window[str(year)] = _quartiles(near)
        if by_year or window:
            out[str(make_model)] = {"years": by_year, "window": window}
    return out


def _cell(df: pd.DataFrame, make: str, city: str) -> dict[str, Any] | None:
    part = df
    if make != ALL:
        part = part[part["make"] == make]
    if city != ALL:
        part = part[part["city"] == city]
    if len(part) < MIN_CELL:
        return None
    cell: dict[str, Any] = {
        "n": int(len(part)),
        "median_price": _round(part["price"].median(), PRICE_STEP),
        "avg_mileage": _round(part["mileage"].mean(), MILEAGE_STEP),
        "automatic_share": round(float((part["transmission"] == "Automatic").mean()), 3),
        "by_year": [
            [int(year), _round(g["price"].median(), PRICE_STEP), int(len(g))]
            for year, g in part.groupby("model_year")
            if len(g) >= MIN_BAR
        ],
    }
    if city == ALL:
        cities = [
            [str(name), _round(g["price"].median(), PRICE_STEP), int(len(g))]
            for name, g in part.groupby("city")
            if len(g) >= MIN_BAR
        ]
        cell["by_city"] = sorted(cities, key=lambda r: -r[2])[:CITY_BARS]
        cell["by_city"].sort(key=lambda r: -r[1])
    if make == ALL:
        counts = part["make"].value_counts()
        cell["by_make"] = [[str(name), int(n)] for name, n in counts.items()]
    return cell


def _insights(df: pd.DataFrame) -> dict[str, Any]:
    makes = [str(m) for m in df["make"].value_counts().head(TOP_MAKES).index]
    cities = [str(c) for c in df["city"].value_counts().head(TOP_CITIES).index]
    cells: dict[str, Any] = {}
    for make in [ALL, *makes]:
        for city in [ALL, *cities]:
            cell = _cell(df, make, city)
            if cell is not None:
                cells[f"{make}|{city}"] = cell
    return {"makes": makes, "cities": cities, "cells": cells}


class Market:
    """Read access to a built market dict."""

    def __init__(self, data: dict[str, Any]):
        if data.get("format") != FORMAT:
            raise ValueError(f"unsupported market data format: {data.get('format')}")
        self._data = data
        self._models = {name.lower(): name for name in data["models"]}
        insights = data["insights"]
        self._makes = {name.lower(): name for name in insights["makes"]}
        self._cities = {name.lower(): name for name in insights["cities"]}

    @property
    def source(self) -> dict[str, Any]:
        return self._data["source"]

    def year_trend(self, make_model: str, year: int, span: int = 5) -> list[dict[str, int]]:
        """Median asking price per model year, up to `span` years either side of `year`."""
        years = self._model(make_model).get("years", {})
        points = [
            {"year": int(y), "median": v["p50"], "n": v["n"]}
            for y, v in years.items()
            if abs(int(y) - year) <= span
        ]
        return sorted(points, key=lambda p: p["year"])

    def similar(self, make_model: str, year: int) -> dict[str, int] | None:
        """Quartiles of the same model within a year of `year`; None when there are too few."""
        found = self._model(make_model).get("window", {}).get(str(year))
        if not found:
            return None
        return found | {"year_from": year - 1, "year_to": year + 1}

    def _model(self, make_model: str) -> dict[str, Any]:
        return self._data["models"].get(self._models.get(make_model.lower(), "")) or {}

    def insights(self, make: str = ALL, city: str = ALL) -> dict[str, Any] | None:
        """The view for a filter combination, or None (unknown name or too few listings)."""
        make = ALL if make.lower() == ALL.lower() else self._makes.get(make.lower(), "")
        city = ALL if city.lower() == ALL.lower() else self._cities.get(city.lower(), "")
        block = self._data["insights"]
        cell = block["cells"].get(f"{make}|{city}")
        if cell is None:
            return None
        return {
            "make": make,
            "city": city,
            "makes": block["makes"],
            "cities": block["cities"],
            **cell,
        }

    def insight_options(self) -> dict[str, list[str]]:
        block = self._data["insights"]
        return {"makes": block["makes"], "cities": block["cities"]}
