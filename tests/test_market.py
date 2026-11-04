"""Market facts: aggregates only, small groups suppressed, rounded, and read back correctly."""

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from carprice.market import (
    ALL,
    MIN_BAR,
    MIN_CELL,
    MIN_SIMILAR,
    MIN_YEAR_POINT,
    PRICE_STEP,
    Market,
    build_market,
)

REPO = Path(__file__).resolve().parents[1]
SOURCE = {"period": "test period", "raw_sha256": "abc"}


def listings(rows: list[tuple]) -> pd.DataFrame:
    """rows: (make, model, year, price, mileage, transmission, city, count)"""
    out = []
    for make, model, year, price, mileage, transmission, city, count in rows:
        out += [
            {
                "make": make,
                "model_name": model,
                "model_year": year,
                "price": price + i * 10_000,
                "mileage": mileage,
                "transmission": transmission,
                "city": city,
            }
            for i in range(count)
        ]
    return pd.DataFrame(out)


@pytest.fixture
def market() -> Market:
    df = listings(
        [
            ("Toyota", "Corolla", 2018, 5_000_000, 60_000, "Automatic", "Lahore", 20),
            ("Toyota", "Corolla", 2019, 5_500_000, 40_000, "Automatic", "Lahore", 8),
            ("Toyota", "Corolla", 2017, 4_500_000, 90_000, "Manual", "Karachi", 7),
            ("Toyota", "Corolla", 2020, 6_000_000, 30_000, "Automatic", "Karachi", 12),
            ("Suzuki", "Alto", 2020, 2_000_000, 20_000, "Manual", "Lahore", 40),
            ("Honda", "Civic", 2016, 3_500_000, 80_000, "Automatic", "Islamabad", 5),
        ]
    )
    return Market(build_market(df, SOURCE))


def test_the_source_is_recorded_with_the_listing_count(market):
    assert market.source["period"] == "test period"
    assert market.source["listings"] == 92


class TestYearTrend:
    def test_a_year_needs_enough_listings_to_get_a_bar(self, market):
        trend = {p["year"]: p for p in market.year_trend("Toyota Corolla", 2018)}
        assert 2019 in trend  # exactly MIN_YEAR_POINT listings
        assert 2017 not in trend  # one short
        assert trend[2018]["n"] == 20
        assert MIN_YEAR_POINT == 8

    def test_prices_are_medians_rounded_to_the_nearest_thousand(self, market):
        point = next(p for p in market.year_trend("Toyota Corolla", 2018) if p["year"] == 2018)
        assert point["median"] % PRICE_STEP == 0
        expected = np.median([5_000_000 + i * 10_000 for i in range(20)])
        assert abs(point["median"] - expected) <= PRICE_STEP / 2

    def test_only_years_near_the_cars_own_are_returned_in_order(self, market):
        years = [p["year"] for p in market.year_trend("Toyota Corolla", 2018, span=1)]
        assert years == [2018, 2019]
        assert [p["year"] for p in market.year_trend("Toyota Corolla", 2018, span=9)] == [
            2018,
            2019,
            2020,
        ]

    def test_an_unknown_or_thin_model_has_no_trend(self, market):
        assert market.year_trend("Zzyzx Nothing", 2018) == []
        assert market.year_trend("Honda Civic", 2016) == []  # 5 listings


class TestSimilar:
    def test_neighbouring_years_are_pooled(self, market):
        found = market.similar("Toyota Corolla", 2018)
        assert found is not None
        assert found["n"] == 20 + 8 + 7  # 2017, 2018 and 2019
        assert (found["year_from"], found["year_to"]) == (2017, 2019)
        assert found["p25"] <= found["p50"] <= found["p75"]

    def test_too_few_similar_listings_means_no_statistics(self, market):
        assert market.similar("Honda Civic", 2016) is None
        assert market.similar("Unknown Car", 2018) is None
        assert market.similar("Toyota Corolla", 2000) is None
        assert MIN_SIMILAR == 10


class TestInsights:
    def test_the_overall_view_summarises_everything(self, market):
        view = market.insights()
        assert view is not None
        assert view["n"] == 92
        assert view["automatic_share"] == pytest.approx(45 / 92, abs=0.001)
        assert view["avg_mileage"] % 100 == 0
        assert view["makes"][0] in {"Suzuki", "Toyota"}

    def test_cities_are_sorted_by_price_and_small_cities_are_left_out(self, market):
        cities = market.insights()["by_city"]
        assert [c[1] for c in cities] == sorted((c[1] for c in cities), reverse=True)
        assert "Islamabad" not in {c[0] for c in cities}  # 5 listings < MIN_BAR
        assert all(c[2] >= MIN_BAR for c in cities)

    def test_filters_narrow_the_view_and_listings_by_make_only_appear_unfiltered(self, market):
        toyota = market.insights(make="Toyota")
        assert toyota["n"] == 47
        assert "by_make" not in toyota
        assert {m[0] for m in market.insights()["by_make"]} >= {"Toyota", "Suzuki"}
        lahore = market.insights(city="Lahore")
        assert lahore["n"] == 68
        assert "by_city" not in lahore  # a single city needs no city bars

    def test_a_combination_with_too_few_listings_does_not_exist(self, market):
        assert market.insights(make="Honda") is None  # 5 listings
        assert market.insights(make="Suzuki", city="Karachi") is None
        assert MIN_CELL == 30

    def test_the_filter_options_are_the_most_common_makes_and_cities(self, market):
        options = market.insight_options()
        assert "Toyota" in options["makes"] and "Lahore" in options["cities"]
        assert ALL not in options["makes"]


def test_data_in_another_format_is_refused():
    with pytest.raises(ValueError, match="unsupported"):
        Market({"format": 99})


def test_the_built_data_holds_aggregates_and_nothing_that_identifies_a_listing(market):
    text = json.dumps(market._data)
    for forbidden in ("url", "ad_id", "http", "title", "color", "variant"):
        assert forbidden not in text.lower().replace("transmission", "")
    # numbers and short names only: no free text anywhere
    assert max(len(token) for token in re.findall(r'"([^"]+)"', text)) < 40


class TestTheCommittedFile:
    PATH = REPO / "service" / "data" / "market.json"

    def test_it_loads_and_covers_the_main_models(self):
        built = Market(json.loads(self.PATH.read_text(encoding="utf-8")))
        assert built.source["listings"] > 10_000
        assert built.year_trend("Toyota Corolla", 2018)
        assert built.similar("Toyota Corolla", 2018)["n"] >= MIN_SIMILAR
        assert built.insights() is not None
        assert built.insights(make="Toyota", city="Lahore") is not None

    def test_it_stays_small_enough_to_ship_in_the_image(self):
        assert self.PATH.stat().st_size < 1_000_000

    def test_its_period_matches_the_one_the_web_app_shows_to_users(self):
        data = json.loads(self.PATH.read_text(encoding="utf-8"))
        web = (REPO / "web" / "src" / "lib" / "data.ts").read_text(encoding="utf-8")
        shown = re.search(r'DATA_PERIOD = "([^"]+)"', web)
        assert shown and shown.group(1) == data["source"]["period"]
