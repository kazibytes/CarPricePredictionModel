"""The retention policy, executed against a real PostgreSQL with our migrations and roles."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_database import connect

psycopg = pytest.importorskip("psycopg")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "training"))
from run_retention import purge  # noqa: E402


def add_request(conn, n, age_days, client_id="web-abc"):
    conn.execute(
        "insert into public.raw_requests (request_id, client_id, features, predicted_price, "
        "price_low, price_high, model_version, created_at) "
        "values (%s, %s, '{}'::jsonb, 3e6, 2.7e6, 3.3e6, 'v1', now() - make_interval(days => %s))",
        (f"req_{n:016x}", client_id, age_days),
    )
    return f"req_{n:016x}"


def add_feedback(
    conn, n, request_id, age_days, notes="call me on 0300-1234567", client_id="web-abc"
):
    conn.execute(
        "insert into public.feedback (feedback_id, request_id, client_id, label_type, price_pkr, "
        "notes, model_version, predicted_price, ratio_to_prediction, created_at) "
        "values (%s, %s, %s, 'user_estimate', 2800000, %s, 'v1', 3e6, 0.93, "
        "now() - make_interval(days => %s))",
        (f"fb_{n:016x}", request_id, client_id, notes, age_days),
    )


def counts(conn):
    return {
        "requests": conn.execute("select count(*) from public.raw_requests").fetchone()[0],
        "request_client_ids": conn.execute(
            "select count(*) from public.raw_requests where client_id is not null"
        ).fetchone()[0],
        "feedback": conn.execute("select count(*) from public.feedback").fetchone()[0],
        "notes": conn.execute(
            "select count(*) from public.feedback where notes is not null"
        ).fetchone()[0],
        "feedback_client_ids": conn.execute(
            "select count(*) from public.feedback where client_id is not null"
        ).fetchone()[0],
    }


@pytest.fixture
def aged(clean_pg):
    """200 d old unreferenced (goes), 200 d old with feedback (stays), 130 d, 60 d and 5 d old."""
    with connect(clean_pg.admin_dsn) as conn:
        add_request(conn, 1, 200)
        kept = add_request(conn, 2, 200)
        add_feedback(conn, 2, kept, age_days=199)
        add_request(conn, 3, 130)
        recent = add_request(conn, 4, 60)
        add_feedback(conn, 4, recent, age_days=59)
        add_request(conn, 5, 5)
    return clean_pg


def run(pg, **kwargs):
    args = {
        "requests_days": 180,
        "client_id_days": 120,
        "notes_days": 90,
        "dry_run": False,
    } | kwargs
    return purge(pg.trainer_dsn, **args)


def test_old_requests_without_feedback_are_deleted_and_referenced_ones_stay(aged):
    result = run(aged)
    assert result["requests_deleted"] == 1
    with connect(aged.admin_dsn) as conn:
        left = {r[0] for r in conn.execute("select request_id from public.raw_requests")}
    assert left == {f"req_{n:016x}" for n in (2, 3, 4, 5)}  # #1 was 200 d old and unreferenced


def test_client_ids_are_cleared_after_their_shorter_period(aged):
    run(aged)
    with connect(aged.admin_dsn) as conn:
        ids = dict(conn.execute("select request_id, client_id from public.raw_requests").fetchall())
        fb = dict(conn.execute("select feedback_id, client_id from public.feedback").fetchall())
    assert (
        ids[f"req_{2:016x}"] is None and ids[f"req_{3:016x}"] is None
    )  # 200 d and 130 d old: > 120 d
    assert ids[f"req_{4:016x}"] == "web-abc" and ids[f"req_{5:016x}"] == "web-abc"
    assert fb[f"fb_{2:016x}"] is None and fb[f"fb_{4:016x}"] == "web-abc"


def test_feedback_notes_go_after_ninety_days_but_the_feedback_itself_stays(aged):
    run(aged)
    with connect(aged.admin_dsn) as conn:
        notes = dict(conn.execute("select feedback_id, notes from public.feedback").fetchall())
        prices = [r[0] for r in conn.execute("select price_pkr from public.feedback")]
    assert notes[f"fb_{2:016x}"] is None  # 199 days old
    assert notes[f"fb_{4:016x}"] == "call me on 0300-1234567"  # 59 days old: still within 90
    assert prices == [2_800_000, 2_800_000]  # what the review and monitoring jobs need is untouched


def test_a_dry_run_reports_exactly_what_a_real_run_then_does(aged):
    with connect(aged.admin_dsn) as conn:
        before = counts(conn)
    preview = run(aged, dry_run=True)
    with connect(aged.admin_dsn) as conn:
        assert counts(conn) == before  # nothing changed
    real = run(aged)
    assert preview["requests_would_be_deleted"] == real["requests_deleted"] == 1
    assert (
        preview["client_ids_would_be_cleared"] == real["client_ids_cleared"] == 3
    )  # req 2, 3, fb 2
    assert preview["notes_would_be_cleared"] == real["notes_cleared"] == 1


def test_running_it_twice_changes_nothing_the_second_time(aged):
    run(aged)
    again = run(aged)
    assert (
        again["requests_deleted"] == 0
        and again["client_ids_cleared"] == 0
        and again["notes_cleared"] == 0
    )


def test_the_periods_cannot_be_set_dangerously_low(aged):
    for bad in ({"requests_days": 0}, {"client_id_days": 7}, {"notes_days": -1}):
        with pytest.raises(psycopg.errors.RaiseException, match="at least 30 days"):
            run(aged, **bad)
    with connect(aged.admin_dsn) as conn:
        assert counts(conn)["requests"] == 5  # a refused call deletes nothing


def test_the_function_is_callable_only_by_the_pipeline_role(aged):
    with connect(aged.api_dsn) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select * from public.purge_old_data()")
    with connect(aged.admin_dsn) as conn:
        for role in ("anon", "authenticated"):
            conn.execute(f"set role {role}")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("select * from public.purge_old_data()")
            conn.execute("reset role")


def test_the_pipeline_role_still_cannot_delete_directly(aged):
    with connect(aged.trainer_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from public.raw_requests")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("update public.feedback set notes = null")
        assert (
            conn.execute("select count(*) from public.purge_old_data(dry_run => true)").fetchone()[
                0
            ]
            == 1
        )


def test_the_downstream_views_still_work_after_a_purge(aged):
    run(aged)
    with connect(aged.trainer_dsn) as conn:
        conn.execute("select count(*) from public.training_candidates").fetchone()
        conn.execute("select count(*) from public.feedback_quarantine").fetchone()


def test_the_cli_prints_the_result_and_needs_a_database(aged):
    env = {**os.environ, "DATABASE_URL": aged.trainer_dsn}
    ok = subprocess.run(
        [sys.executable, str(REPO / "training" / "run_retention.py"), "--dry-run"],
        capture_output=True, text=True, timeout=60, env=env,
    )  # fmt: skip
    assert ok.returncode == 0 and json.loads(ok.stdout)["dry_run"] is True
    env.pop("DATABASE_URL")
    bad = subprocess.run(
        [sys.executable, str(REPO / "training" / "run_retention.py")],
        capture_output=True, text=True, timeout=60, env=env,
    )  # fmt: skip
    assert bad.returncode != 0 and "DATABASE_URL" in bad.stderr + bad.stdout
