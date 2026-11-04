"""What the API adds to an estimate (factors, trend, similar listings) and /insights."""

import pytest
from fastapi.testclient import TestClient
from service.app import create_app, load_market
from service.config import Settings
from service.store import MemoryStore

from carprice.explain import FACTOR_FIELDS

CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "variant": "Altis Grande 1.8",
    "model_year": 2018,
    "mileage": 65_000,
    "engine_capacity": 1800,
    "fuel_type": "Petrol",
    "transmission": "Automatic",
    "assembly": "Local",
    "city": "Lahore",
    "registered_in": "Lahore",
}


def make_client(predictor, **kwargs):
    return TestClient(create_app(Settings(), predictor, MemoryStore(), **kwargs))


@pytest.fixture
def client(predictor):
    with make_client(predictor) as c:
        yield c


class TestFactors:
    def test_each_detail_has_an_effect_largest_first_in_whole_thousands(self, client):
        body = client.post("/predict", json=CAR).json()
        factors = body["factors"]
        assert factors, "an estimate comes with what moved it"
        assert {f["field"] for f in factors} <= set(FACTOR_FIELDS)
        assert len({f["field"] for f in factors}) == len(factors)
        sizes = [abs(f["effect_pkr"]) for f in factors]
        assert sizes == sorted(sizes, reverse=True)
        assert all(f["effect_pkr"] % 1000 == 0 and f["effect_pkr"] != 0 for f in factors)

    def test_the_starting_price_is_a_plausible_typical_listing(self, client):
        body = client.post("/predict", json=CAR).json()
        assert body["typical_price"] and body["typical_price"] % 1000 == 0
        assert 100_000 < body["typical_price"] < 100_000_000

    def test_a_failing_explanation_never_fails_the_estimate(self, predictor, monkeypatch):
        def broken(_car):
            raise RuntimeError("explanation exploded")

        monkeypatch.setattr(predictor, "explain", broken)
        with make_client(predictor) as c:
            response = c.post("/predict", json=CAR)
        assert response.status_code == 200
        body = response.json()
        assert body["factors"] == [] and body["typical_price"] is None
        assert body["predicted_price"] > 0


class TestYearTrendAndSimilar:
    def test_a_well_known_model_gets_a_trend_around_its_year_and_similar_statistics(self, client):
        body = client.post("/predict", json=CAR).json()
        years = [p["year"] for p in body["year_trend"]]
        assert years == sorted(years) and 2018 in years
        assert all(abs(y - 2018) <= 5 for y in years)
        assert all(p["median"] > 0 and p["n"] >= 8 for p in body["year_trend"])
        similar = body["similar"]
        assert similar["n"] >= 10
        assert similar["p25"] <= similar["p50"] <= similar["p75"]
        assert (similar["year_from"], similar["year_to"]) == (2017, 2019)

    def test_the_model_name_is_matched_ignoring_case(self, client):
        body = client.post(
            "/predict", json=CAR | {"make": "toyota", "model_name": "corolla"}
        ).json()
        assert body["year_trend"] and body["similar"]

    def test_a_model_the_market_data_does_not_cover_gets_none_not_an_error(self, client):
        body = client.post("/predict", json=CAR | {"model_name": "Zzyzx"}).json()
        assert body["year_trend"] == []
        assert body["similar"] is None
        assert body["predicted_price"] > 0

    def test_without_market_data_the_estimate_still_works(self, predictor):
        with TestClient(create_app(Settings(market_path=None), predictor, MemoryStore())) as c:
            body = c.post("/predict", json=CAR).json()
            assert body["year_trend"] == [] and body["similar"] is None
            assert body["factors"]  # factors come from the model, not the market file
            assert c.get("/insights").status_code == 503


class TestInsights:
    def test_the_overall_view(self, client):
        body = client.get("/insights").json()
        assert (body["make"], body["city"]) == ("ALL", "ALL")
        assert body["n"] == body["listings"] > 10_000
        assert body["median_price"] > 0 and 0 < body["automatic_share"] < 1
        assert body["by_city"] and body["by_make"] and body["by_year"]
        assert "Toyota" in body["makes"] and "Lahore" in body["cities"]
        assert body["period"]

    def test_filtering_by_make_drops_the_per_make_list_and_keeps_the_cities(self, client):
        body = client.get("/insights", params={"make": "Toyota"}).json()
        assert body["make"] == "Toyota" and 0 < body["n"] < body["listings"]
        assert body["by_make"] is None and body["by_city"]

    def test_filtering_by_city_drops_the_per_city_bars(self, client):
        body = client.get("/insights", params={"city": "Lahore"}).json()
        assert body["by_city"] is None and body["by_make"]

    def test_names_are_matched_ignoring_case_and_answered_in_canonical_form(self, client):
        body = client.get("/insights", params={"make": "toyota", "city": "LAHORE"}).json()
        assert (body["make"], body["city"]) == ("Toyota", "Lahore")

    @pytest.mark.parametrize(
        "params",
        [{"make": "Zzyzx"}, {"city": "Atlantis"}, {"make": "Toyota", "city": "Atlantis"}],
    )
    def test_an_unknown_or_thin_combination_is_a_clear_404(self, client, params):
        response = client.get("/insights", params=params)
        assert response.status_code == 404
        assert "Not enough listings" in response.json()["detail"]

    def test_a_filter_cannot_be_used_to_send_a_huge_string(self, client):
        assert client.get("/insights", params={"make": "x" * 200}).status_code == 422

    def test_every_listed_make_and_city_has_a_page(self, client):
        overall = client.get("/insights").json()
        for make in overall["makes"][:4]:
            assert client.get("/insights", params={"make": make}).status_code == 200
        for city in overall["cities"][:4]:
            assert client.get("/insights", params={"city": city}).status_code == 200


class TestLoading:
    def test_a_missing_or_damaged_file_means_no_market_data_not_a_crash(self, tmp_path):
        assert load_market(None) is None
        assert load_market(tmp_path / "missing.json") is None
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        assert load_market(bad) is None
        wrong = tmp_path / "wrong.json"
        wrong.write_text('{"format": 99}', encoding="utf-8")
        assert load_market(wrong) is None

    def test_the_path_comes_from_the_environment(self, tmp_path):
        assert Settings.from_env({}).market_path is not None
        assert Settings.from_env({"MARKET_PATH": ""}).market_path is None
        assert Settings.from_env({"MARKET_PATH": str(tmp_path / "m.json")}).market_path == (
            tmp_path / "m.json"
        )
