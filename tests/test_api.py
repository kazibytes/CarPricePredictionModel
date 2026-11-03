import pytest
from fastapi.testclient import TestClient
from service.app import create_app, round_band
from service.config import Settings
from service.store import JsonlStore, MemoryStore

from carprice.predictor import PricePredictor

CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "variant": "GLi",
    "model_year": 2015,
    "mileage": 80_000,
    "engine_capacity": 1300,
    "fuel_type": "Petrol",
    "transmission": "Manual",
    "assembly": "Local",
    "city": "Lahore",
    "registered_in": "Lahore",
    "client_id": "web-abc123",
}
ADMIN = {"X-Admin-Token": "s3cret"}


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def client(predictor, store):
    settings = Settings(admin_token="s3cret", cors_origins=("http://localhost:5173",))
    with TestClient(create_app(settings, predictor, store)) as c:
        yield c


def predict(client, **overrides):
    return client.post("/predict", json=CAR | overrides)


# --- health / meta -------------------------------------------------------------------------


def test_health_ok_when_model_loaded(client, predictor):
    body = client.get("/health").json()
    assert client.get("/health").status_code == 200
    assert body == {"status": "ok", "model_loaded": True, "model_version": predictor.version}


def test_health_503_without_model(tmp_path):
    settings = Settings(model_path=tmp_path / "missing.json.gz")
    with TestClient(create_app(settings, store=MemoryStore())) as c:
        response = c.get("/health")
        assert response.status_code == 503
        assert response.json()["status"] == "model_not_loaded"
        assert c.post("/predict", json=CAR).status_code == 503
        assert c.get("/meta").status_code == 503


def test_meta_lists_dropdown_values(client):
    meta = client.get("/meta").json()
    assert meta["currency"] == "PKR" and meta["price_basis"] == "asking_price"
    assert "Toyota" in meta["makes"]
    assert "Corolla" in meta["models_by_make"]["Toyota"]
    assert meta["transmissions"] == ["Automatic", "Manual"]
    assert "(rare)" not in meta["makes"] + meta["cities"]
    assert meta["model_year_range"] == [1950, 2026]


# --- predict -------------------------------------------------------------------------------


def test_predict_contract(client, predictor):
    response = predict(client)
    assert response.status_code == 200
    body = response.json()
    assert body["request_id"].startswith("req_") and len(body["request_id"]) == 20
    assert body["currency"] == "PKR" and body["price_basis"] == "asking_price"
    assert body["model_version"] == predictor.version
    assert body["price_low"] <= body["predicted_price"] <= body["price_high"]
    assert body["predicted_price"] % 5_000 == 0


@pytest.mark.parametrize("fuel", ["CNG", "LPG", "PHEV", "REEV", "Electric"])
def test_newer_fuel_types_are_accepted_and_listed(client, fuel):
    assert fuel in client.get("/meta").json()["fuel_types"]
    response = predict(client, fuel_type=fuel, engine_capacity=None)
    assert response.status_code == 200 and response.json()["predicted_price"] > 0


def test_predict_canonicalizes_case(client):
    a, b = predict(client).json(), predict(client, make="toyota", city="lahore").json()
    assert a["predicted_price"] == b["predicted_price"]


def test_predict_unknown_make_warns(client):
    body = predict(client, make="Zzyzx", model_name="Nope").json()
    assert any("Unknown make" in w for w in body["warnings"])


def test_each_prediction_gets_a_unique_id(client):
    ids = {predict(client).json()["request_id"] for _ in range(5)}
    assert len(ids) == 5


@pytest.mark.parametrize(
    "bad",
    [
        {"model_year": 1800},
        {"mileage": -1},
        {"transmission": "CVT"},
        {"engine_capacity": 10},
        {"make": ""},
        {"client_id": "has spaces!"},
    ],
)
def test_predict_rejects_invalid_input(client, bad):
    assert predict(client, **bad).status_code == 422


def test_predict_missing_required_field(client):
    body = {k: v for k, v in CAR.items() if k != "city"}
    assert client.post("/predict", json=body).status_code == 422


def test_predict_is_logged_with_unrounded_values(client, store):
    request_id = predict(client).json()["request_id"]
    record = store.get_prediction(request_id)
    assert record["client_id"] == "web-abc123"
    assert record["features"]["make"] == "Toyota"
    assert isinstance(record["latency_ms"], int) and 0 <= record["latency_ms"] < 5_000
    assert record["price_low"] <= record["predicted_price"] <= record["price_high"]


def test_logging_failure_does_not_break_predict(predictor):
    class BrokenStore(MemoryStore):
        def log_prediction(self, record):
            raise RuntimeError("db down")

    with TestClient(create_app(Settings(), predictor, BrokenStore())) as c:
        assert c.post("/predict", json=CAR).status_code == 200


def test_internal_errors_do_not_leak(predictor, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(PricePredictor, "predict_one", boom)
    with TestClient(create_app(Settings(), predictor, MemoryStore())) as c:
        response = c.post("/predict", json=CAR)
    assert response.status_code == 500
    assert "secret" not in response.text


# --- feedback ------------------------------------------------------------------------------


def feedback(client, request_id, /, **overrides):
    body = {"request_id": request_id, "label_type": "sale_confirmed", "price_pkr": 2_700_000}
    return client.post("/feedback", json=body | overrides)


def test_feedback_roundtrip(client, store):
    request_id = predict(client).json()["request_id"]
    response = feedback(client, request_id, notes="sold last week")
    assert response.status_code == 201
    assert response.json()["feedback_id"].startswith("fb_")
    saved = store.stats()
    assert saved["feedback"] == 1 and saved["feedback_by_label_type"] == {"sale_confirmed": 1}


def test_feedback_unknown_request_id(client):
    assert feedback(client, "req_0123456789abcdef").status_code == 404


def test_feedback_only_once_per_request(client):
    request_id = predict(client).json()["request_id"]
    assert feedback(client, request_id).status_code == 201
    assert feedback(client, request_id, price_pkr=1_000_000).status_code == 409


@pytest.mark.parametrize(
    "bad",
    [
        {"price_pkr": 5_000},
        {"price_pkr": 900_000_000},
        {"label_type": "rumour"},
        {"request_id": "not-an-id"},
        {"notes": "x" * 501},
    ],
)
def test_feedback_validation(client, bad):
    request_id = predict(client).json()["request_id"]
    assert feedback(client, request_id, **bad).status_code == 422


def test_feedback_records_ratio_to_prediction(client, store):
    request_id = predict(client).json()["request_id"]
    feedback(client, request_id, price_pkr=2_000_000)
    record = store._feedback[request_id]
    assert record["ratio_to_prediction"] == pytest.approx(
        2_000_000 / store.get_prediction(request_id)["predicted_price"]
    )
    assert record["status"] == "pending"


# --- admin ---------------------------------------------------------------------------------


def test_admin_requires_token(client):
    assert client.get("/admin/stats").status_code == 401
    assert client.get("/admin/stats", headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.get("/admin/stats", headers=ADMIN).status_code == 200


def test_admin_disabled_without_configured_token(predictor):
    with TestClient(create_app(Settings(admin_token=None), predictor, MemoryStore())) as c:
        assert c.get("/admin/stats", headers=ADMIN).status_code == 404


def test_admin_stats_counts(client):
    request_id = predict(client).json()["request_id"]
    feedback(client, request_id, label_type="user_estimate")
    stats = client.get("/admin/stats", headers=ADMIN).json()
    assert stats["predictions"] == 1 and stats["feedback"] == 1
    assert stats["feedback_by_label_type"] == {"user_estimate": 1}


def test_reload_swaps_model_and_keeps_old_on_failure(predictor, tmp_path):
    path = tmp_path / "model.json.gz"
    predictor.save(path)
    settings = Settings(admin_token="s3cret", model_path=path)
    with TestClient(create_app(settings, predictor, MemoryStore())) as c:
        ok = c.post("/admin/reload-model", headers=ADMIN)
        assert ok.status_code == 200 and ok.json()["current_version"] == predictor.version
        path.write_bytes(b"corrupt")
        bad = c.post("/admin/reload-model", headers=ADMIN)
        assert bad.status_code == 500
        assert c.post("/predict", json=CAR).status_code == 200  # old model still serving
        assert c.post("/admin/reload-model").status_code == 401


# --- misc ----------------------------------------------------------------------------------


def test_cors_allows_configured_origin_only(client):
    ok = client.options(
        "/predict",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
    )
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.options(
        "/predict",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in bad.headers


def test_openapi_documents_public_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    for route in ("/predict", "/feedback", "/health", "/meta", "/admin/stats"):
        assert route in paths


@pytest.mark.parametrize(
    ("low", "mid", "high"),
    [(2_401_000, 2_849_999, 3_100_001), (100_000, 100_000, 100_000), (4_999, 5_000, 5_001)],
)
def test_round_band_keeps_order(low, mid, high):
    a, b, c = round_band(low, mid, high, 5_000)
    assert a <= b <= c
    assert a % 5_000 == b % 5_000 == c % 5_000 == 0
    assert a <= low and c >= high


def test_jsonl_store_persists_across_restart(tmp_path):
    first = JsonlStore(tmp_path)
    first.log_prediction({"request_id": "req_a", "predicted_price": 1.0, "model_version": "v"})
    first.add_feedback({"request_id": "req_a", "label_type": "listing_ask"})
    second = JsonlStore(tmp_path)
    assert second.get_prediction("req_a")["predicted_price"] == 1.0
    assert second.stats()["feedback"] == 1
