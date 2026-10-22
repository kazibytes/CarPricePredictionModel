"""TrainerDb on a real PostgreSQL with our migrations, connected as the carprice_trainer role."""

import sys
from pathlib import Path

import pandas as pd
import pytest

from test_database import add_feedback, add_request, connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from retrain.db import TrainerDb  # noqa: E402

psycopg = pytest.importorskip("psycopg")


@pytest.fixture
def db(clean_pg):
    return TrainerDb(clean_pg.trainer_dsn)


def seed_feedback(clean_pg, n=3):
    with connect(clean_pg.admin_dsn) as conn:
        for i in range(1, n + 1):
            request_id = add_request(conn, n=i, features='{"make": "Toyota"}')
            add_feedback(conn, request_id, n=i, price_pkr=2_000_000 + i)


def test_pending_feedback_is_returned_with_what_review_needs(clean_pg, db):
    seed_feedback(clean_pg)
    pending = db.feedback("pending")
    assert len(pending) == 3
    assert {
        "id",
        "label_type",
        "price_pkr",
        "ratio_to_prediction",
        "predicted_price",
        "created_at",
    } <= set(pending.columns)
    assert db.feedback("accepted").empty


def test_review_updates_only_pending_rows_and_is_idempotent(clean_pg, db):
    seed_feedback(clean_pg)
    pending = db.feedback("pending")
    review = pd.DataFrame(
        {
            "status": ["accepted", "quarantined", "rejected"],
            "reason_code": ["", "ratio_suspect", "ratio_extreme"],
            "trust_score": [0.9, 0.0, 0.0],
        }
    )
    assert db.apply_review(pending["id"].tolist(), review) == 3
    assert db.feedback("pending").empty
    assert len(db.feedback("accepted")) == 1 and len(db.feedback("quarantined")) == 1

    # a second pass (e.g. a re-run of the workflow) must not overwrite earlier decisions
    flipped = review.assign(status=["rejected", "accepted", "accepted"])
    assert db.apply_review(pending["id"].tolist(), flipped) == 0
    assert len(db.feedback("accepted")) == 1

    with connect(clean_pg.admin_dsn) as conn:
        reason, trust, reviewed = conn.execute(
            "select reason_code, trust_score, reviewed_at from public.feedback "
            "where status = 'quarantined'"
        ).fetchone()
    assert reason == "ratio_suspect" and trust == 0 and reviewed is not None


def test_apply_review_with_nothing_to_do(db):
    assert db.apply_review([], pd.DataFrame(columns=["status", "reason_code", "trust_score"])) == 0


def test_run_lifecycle(clean_pg, db):
    run_id = db.start_run("manual", "abc1234")
    db.finish_run(run_id, "gated_out", "f" * 64, None, {"failures": ["better than the champion"]})
    with connect(clean_pg.admin_dsn) as conn:
        outcome, finished, snapshot, details, trigger, sha = conn.execute(
            "select outcome, finished_at, data_snapshot_hash, details, trigger, git_sha "
            "from public.training_runs where id = %s",
            (run_id,),
        ).fetchone()
    assert (outcome, trigger, sha) == ("gated_out", "manual", "abc1234")
    assert finished is not None and snapshot == "f" * 64
    assert details["failures"] == ["better than the champion"]


def test_failed_runs_record_the_error(clean_pg, db):
    run_id = db.start_run("schedule", None)
    db.finish_run(run_id, "failed", None, None, {"error": "KeyError('params')"})
    with connect(clean_pg.admin_dsn) as conn:
        assert conn.execute("select outcome from public.training_runs").fetchone()[0] == "failed"


def test_registry_promotion_swaps_the_single_champion(clean_pg, db):
    assert db.champion() is None
    for version in ("v1.0.0", "v1.1.0", "v1.2.0"):
        db.register(
            version, "candidate", f"s3://b/models/{version}/model.json.gz", "h", "sha", {"m": 1}
        )
    assert db.promote("v1.0.0", "alice") is None  # first champion: nothing to archive
    assert db.champion()["version"] == "v1.0.0" and db.champion()["approved_by"] == "alice"

    assert db.promote("v1.1.0", "bob") == "v1.0.0"
    champion = db.champion()
    assert (champion["version"], champion["approved_by"]) == ("v1.1.0", "bob")
    assert champion["approved_at"] is not None
    with connect(clean_pg.admin_dsn) as conn:
        statuses = dict(
            conn.execute("select version, status from public.model_versions").fetchall()
        )
    assert statuses == {"v1.0.0": "archived", "v1.1.0": "champion", "v1.2.0": "candidate"}


def test_promoting_the_current_champion_again_changes_nothing(db):
    db.register("v1.1.0", "candidate", "s3://b/x", None, None, {})
    db.promote("v1.1.0", "alice")
    assert db.promote("v1.1.0", "bob") is None
    assert db.champion()["approved_by"] == "alice"


def test_promoting_an_unregistered_version_rolls_back_and_keeps_the_champion(db):
    db.register("v1.0.0", "candidate", "s3://b/x", None, None, {})
    db.promote("v1.0.0", "alice")
    with pytest.raises(LookupError):
        db.promote("v9.9.9", "bob")
    assert db.champion()["version"] == "v1.0.0"  # the archive step was rolled back with the failure


def test_known_versions_and_reregistering_a_candidate(db):
    db.register("v1.1.0", "rejected", "s3://b/x", "h1", "sha", {"a": 1})
    db.register("v1.1.0", "candidate", "s3://b/x", "h1", "sha", {"a": 2})
    assert db.known_versions() == ["v1.1.0"]


def test_the_pipeline_role_cannot_do_more_than_it_should(clean_pg):
    seed_feedback(clean_pg, 1)
    with connect(clean_pg.trainer_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("update public.feedback set price_pkr = 1")  # not a review column
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from public.model_versions")
