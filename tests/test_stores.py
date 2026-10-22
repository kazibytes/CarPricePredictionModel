"""The same behaviour contract for every Store, plus the API end to end on the Supabase store."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from service.app import create_app
from service.config import Settings
from service.store import DuplicateFeedback, JsonlStore, MemoryStore, make_store


def prediction(request_id="req_00000000000000a1", **overrides) -> dict:
    return {
        "request_id": request_id,
        "client_id": "web-abc123",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model_version": "v1.0.0",
        "features": {"make": "Toyota", "model_name": "Corolla", "variant": "Altis é 1.8"},
        "predicted_price": 3_012_345.5,
        "price_low": 2_700_000.0,
        "price_high": 3_300_000.0,
        "latency_ms": 12,
    } | overrides


def feedback(request_id="req_00000000000000a1", n=1, **overrides) -> dict:
    return {
        "feedback_id": f"fb_{n:016x}",
        "request_id": request_id,
        "client_id": "web-abc123",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "label_type": "sale_confirmed",
        "price_pkr": 2_800_000,
        "notes": "sold fast",
        "model_version": "v1.0.0",
        "predicted_price": 3_012_345.5,
        "ratio_to_prediction": 2_800_000 / 3_012_345.5,
        "status": "pending",
    } | overrides


@pytest.fixture(params=["memory", "jsonl", "supabase"])
def store(request, tmp_path):
    if request.param == "memory":
        yield MemoryStore()
    elif request.param == "jsonl":
        yield JsonlStore(tmp_path)
    else:
        pg = request.getfixturevalue("clean_pg")
        from service.store_supabase import SupabaseStore

        supabase_store = SupabaseStore(pg.api_dsn, timeout=5)  # as the least-privileged API role
        yield supabase_store
        supabase_store.close()


def test_prediction_roundtrip(store):
    store.log_prediction(prediction())
    got = store.get_prediction("req_00000000000000a1")
    assert got["model_version"] == "v1.0.0"
    assert got["client_id"] == "web-abc123"
    assert got["features"]["variant"] == "Altis é 1.8"
    assert got["predicted_price"] == pytest.approx(3_012_345.5)
    assert got["price_low"] <= got["predicted_price"] <= got["price_high"]


def test_unknown_prediction_is_none(store):
    assert store.get_prediction("req_ffffffffffffffff") is None


def test_logging_the_same_request_twice_is_harmless(store):
    store.log_prediction(prediction())
    store.log_prediction(prediction())
    assert store.stats()["predictions"] == 1


def test_feedback_only_once_per_request(store):
    store.log_prediction(prediction())
    store.add_feedback(feedback(n=1))
    with pytest.raises(DuplicateFeedback):
        store.add_feedback(feedback(n=2, price_pkr=1_000_000))
    assert store.stats()["feedback"] == 1


def test_stats_counts_by_label_type(store):
    for i, label in enumerate(["sale_confirmed", "user_estimate", "user_estimate"], start=1):
        request_id = f"req_{i:016x}"
        store.log_prediction(prediction(request_id))
        store.add_feedback(feedback(request_id, n=i, label_type=label))
    store.log_prediction(prediction("req_00000000000000ff"))
    assert store.stats() == {
        "predictions": 4,
        "feedback": 3,
        "feedback_by_label_type": {"sale_confirmed": 1, "user_estimate": 2},
    }


def test_empty_stats(store):
    assert store.stats() == {"predictions": 0, "feedback": 0, "feedback_by_label_type": {}}


# --- Supabase-specific -----------------------------------------------------------------------


@pytest.fixture
def supabase_store(clean_pg):
    from service.store_supabase import SupabaseStore

    s = SupabaseStore(clean_pg.api_dsn, timeout=5)
    yield s
    s.close()


def test_feedback_row_is_stored_as_pending_with_ratio(supabase_store, clean_pg):
    import psycopg

    supabase_store.log_prediction(prediction())
    supabase_store.add_feedback(feedback())
    with psycopg.connect(clean_pg.admin_dsn) as conn:
        status, ratio, notes, price = conn.execute(
            "select status, ratio_to_prediction, notes, price_pkr from public.feedback"
        ).fetchone()
    assert (status, notes, price) == ("pending", "sold fast", 2_800_000)
    assert ratio == pytest.approx(0.9296, abs=1e-3)


def test_feedback_for_unknown_request_is_rejected_by_the_database(supabase_store):
    import psycopg

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        supabase_store.add_feedback(feedback("req_00000000000000bb"))


def test_make_store_validation(tmp_path):
    with pytest.raises(ValueError, match="DATABASE_URL"):
        make_store("supabase", tmp_path)
    with pytest.raises(ValueError, match="unknown STORE"):
        make_store("mongo", tmp_path)
    assert isinstance(make_store("memory", tmp_path), MemoryStore)


# --- API end to end on the Supabase store ------------------------------------------------------

CAR = {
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
    "client_id": "web-abc123",
}


def test_api_flow_persists_to_postgres(predictor, supabase_store, clean_pg):
    import psycopg

    settings = Settings(admin_token="t")
    with TestClient(create_app(settings, predictor, supabase_store)) as client:
        body = client.post("/predict", json=CAR).json()
        fb = client.post(
            "/feedback",
            json={
                "request_id": body["request_id"],
                "label_type": "user_estimate",
                "price_pkr": 2_500_000,
            },
        )
        assert fb.status_code == 201
        again = client.post(
            "/feedback",
            json={
                "request_id": body["request_id"],
                "label_type": "user_estimate",
                "price_pkr": 2_600_000,
            },
        )
        assert again.status_code == 409
        stats = client.get("/admin/stats", headers={"X-Admin-Token": "t"}).json()
        assert (stats["predictions"], stats["feedback"]) == (1, 1)

    with psycopg.connect(clean_pg.admin_dsn) as conn:
        features, version = conn.execute(
            "select features, model_version from public.raw_requests where request_id = %s",
            (body["request_id"],),
        ).fetchone()
    assert features["make"] == "Toyota" and features["model_year"] == 2015
    assert version == predictor.version


def test_api_degrades_gracefully_when_the_database_is_down(predictor):
    from service.store_supabase import SupabaseStore

    dead = SupabaseStore("postgresql://nobody:x@127.0.0.1:1/postgres", timeout=0.5)
    try:
        with TestClient(create_app(Settings(admin_token="t"), predictor, dead)) as client:
            predicted = client.post("/predict", json=CAR)
            assert predicted.status_code == 200  # serving does not depend on storage
            fb = client.post(
                "/feedback",
                json={
                    "request_id": predicted.json()["request_id"],
                    "label_type": "listing_ask",
                    "price_pkr": 2_500_000,
                },
            )
            assert fb.status_code == 503
            assert "unavailable" in fb.json()["detail"]
            stats = client.get("/admin/stats", headers={"X-Admin-Token": "t"})
            assert stats.status_code == 503
    finally:
        dead.close()
