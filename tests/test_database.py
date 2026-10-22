"""The SQL migrations, applied to a real PostgreSQL 16 (embedded via pgserver)."""

import re
from datetime import UTC, datetime

import pytest

from conftest import MIGRATIONS

psycopg = pytest.importorskip("psycopg")
errors = psycopg.errors

TABLES = [
    "raw_requests",
    "feedback",
    "training_runs",
    "training_run_rows",
    "model_versions",
    "monitoring_metrics",
]


def connect(dsn):
    return psycopg.connect(dsn, autocommit=True)


def add_request(conn, n=1, **overrides):
    values = {
        "request_id": f"req_{n:016x}",
        "client_id": "web-1",
        "features": '{"make": "Toyota"}',
        "predicted_price": 3_000_000.0,
        "price_low": 2_700_000.0,
        "price_high": 3_300_000.0,
        "model_version": "v1.0.0",
    } | overrides
    conn.execute(
        "insert into public.raw_requests (request_id, client_id, features, predicted_price, "
        "price_low, price_high, model_version) values (%(request_id)s, %(client_id)s, "
        "%(features)s::jsonb, %(predicted_price)s, %(price_low)s, %(price_high)s, "
        "%(model_version)s)",
        values,
    )
    return values["request_id"]


def add_feedback(conn, request_id, n=1, **overrides):
    values = {
        "feedback_id": f"fb_{n:016x}",
        "request_id": request_id,
        "label_type": "sale_confirmed",
        "price_pkr": 2_800_000,
        "model_version": "v1.0.0",
        "predicted_price": 3_000_000.0,
        "ratio_to_prediction": 0.93,
    } | overrides
    conn.execute(
        "insert into public.feedback (feedback_id, request_id, label_type, price_pkr, "
        "model_version, predicted_price, ratio_to_prediction) values (%(feedback_id)s, "
        "%(request_id)s, %(label_type)s, %(price_pkr)s, %(model_version)s, %(predicted_price)s, "
        "%(ratio_to_prediction)s)",
        values,
    )


# --- migration files -----------------------------------------------------------------------


def test_migration_files_are_ordered_and_well_named():
    names = [p.name for p in sorted(MIGRATIONS.glob("*.sql"))]
    assert names, "no migrations found"
    assert all(re.fullmatch(r"\d{14}_[a-z0-9_]+\.sql", n) for n in names)
    assert len({n[:14] for n in names}) == len(names), "duplicate migration versions"


# --- structure & security --------------------------------------------------------------------


def test_tables_exist_with_row_level_security(pg):
    with connect(pg.admin_dsn) as conn:
        rows = conn.execute(
            "select relname, relrowsecurity from pg_class "
            "where relnamespace = 'public'::regnamespace and relkind = 'r'"
        ).fetchall()
    assert {name: rls for name, rls in rows} == dict.fromkeys(TABLES, True)


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize(
    "relation", [*TABLES, "feedback_quarantine", "training_candidates", "monitoring_latest"]
)
def test_public_supabase_keys_can_read_nothing(clean_pg, role, relation):
    with connect(clean_pg.admin_dsn) as conn:
        conn.execute(f"set role {role}")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"select * from public.{relation}")
        if relation in TABLES:  # views are not deletable at all
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(f"delete from public.{relation}")


def test_api_role_can_append_and_read_but_not_change(clean_pg):
    with connect(clean_pg.api_dsn) as conn:
        request_id = add_request(conn)
        add_feedback(conn, request_id)
        assert conn.execute("select count(*) from public.raw_requests").fetchone()[0] == 1
        assert conn.execute("select count(*) from public.feedback").fetchone()[0] == 1
        for statement in (
            "update public.raw_requests set client_id = 'x'",
            "update public.feedback set status = 'accepted'",
            "delete from public.raw_requests",
            "delete from public.feedback",
            "insert into public.training_runs (trigger) values ('manual')",
            "select * from public.training_runs",
            "insert into public.model_versions (version, s3_uri) values ('v9', 's3://x')",
        ):
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)


def test_trainer_role_reviews_feedback_but_cannot_edit_the_price_or_create_feedback(clean_pg):
    with connect(clean_pg.admin_dsn) as admin:
        request_id = add_request(admin)
        add_feedback(admin, request_id)
    with connect(clean_pg.trainer_dsn) as conn:
        conn.execute(
            "update public.feedback set status = 'accepted', trust_score = 0.9, "
            "reason_code = 'ok', reviewed_at = now()"
        )
        assert conn.execute("select status from public.feedback").fetchone()[0] == "accepted"
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("update public.feedback set price_pkr = 1000000")
        with pytest.raises(errors.InsufficientPrivilege):
            add_request(conn, n=2)
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("delete from public.feedback")
        run_id = conn.execute(
            "insert into public.training_runs (trigger) values ('manual') returning id"
        ).fetchone()[0]
        fb_id = conn.execute("select id from public.feedback").fetchone()[0]
        conn.execute(
            "insert into public.training_run_rows (run_id, feedback_id) values (%s, %s)",
            (run_id, fb_id),
        )
        conn.execute(
            "insert into public.model_versions (version, s3_uri) values ('v1.1.0', 's3://m/v1.1.0')"
        )


# --- constraints ---------------------------------------------------------------------------


def test_request_id_format_and_price_band_are_enforced(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        with pytest.raises(errors.CheckViolation):
            add_request(conn, request_id="req_not-hex")
        with pytest.raises(errors.CheckViolation):
            add_request(conn, price_low=3_500_000.0)  # low above the estimate
        with pytest.raises(errors.CheckViolation):
            add_request(conn, features="[1, 2]")  # features must be an object
        with pytest.raises(errors.CheckViolation):
            add_request(conn, predicted_price=-1.0, price_low=-2.0, price_high=0.0)


def test_one_feedback_per_request_is_enforced_by_the_database(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        request_id = add_request(conn)
        add_feedback(conn, request_id, n=1)
        with pytest.raises(errors.UniqueViolation) as caught:
            add_feedback(conn, request_id, n=2)
        assert caught.value.diag.constraint_name == "feedback_request_id_key"


@pytest.mark.parametrize(
    "bad",
    [
        {"label_type": "rumour"},
        {"price_pkr": 5_000},
        {"price_pkr": 900_000_000},
        {"ratio_to_prediction": 0.0},
        {"feedback_id": "fb_zzz"},
    ],
)
def test_feedback_values_are_validated(clean_pg, bad):
    with connect(clean_pg.admin_dsn) as conn:
        request_id = add_request(conn)
        with pytest.raises(errors.CheckViolation):
            add_feedback(conn, request_id, **bad)


def test_feedback_requires_an_existing_request_and_blocks_deleting_it(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        with pytest.raises(errors.ForeignKeyViolation):
            add_feedback(conn, "req_00000000000000aa")
        request_id = add_request(conn)
        add_feedback(conn, request_id)
        with pytest.raises(errors.ForeignKeyViolation):
            conn.execute("delete from public.raw_requests")


def test_only_one_champion_model_and_it_must_be_approved(clean_pg):
    insert = (
        "insert into public.model_versions (version, status, s3_uri, approved_at) "
        "values (%s, %s, 's3://m', %s)"
    )
    now = datetime.now(UTC)
    with connect(clean_pg.admin_dsn) as conn:
        conn.execute(insert, ("v1", "champion", now))
        conn.execute(insert, ("v0", "archived", None))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert, ("v2", "champion", now))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert, ("v3", "champion", None))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert, ("v4", "nonsense", None))


# --- views ---------------------------------------------------------------------------------


def test_training_candidates_and_quarantine_views(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        for n, status in enumerate(
            ["accepted", "accepted", "accepted", "quarantined", "rejected", "pending"], 1
        ):
            request_id = add_request(conn, n=n)
            add_feedback(conn, request_id, n=n)
            conn.execute(
                "update public.feedback set status = %s where feedback_id = %s",
                (status, f"fb_{n:016x}"),
            )
        ids = dict(conn.execute("select feedback_id, id from public.feedback").fetchall())
        done = conn.execute(
            "insert into public.training_runs (trigger, outcome) values ('manual', 'succeeded') "
            "returning id"
        ).fetchone()[0]
        failed = conn.execute(
            "insert into public.training_runs (trigger, outcome) values ('manual', 'failed') "
            "returning id"
        ).fetchone()[0]
        conn.execute(
            "insert into public.training_run_rows values (%s, %s)", (done, ids["fb_" + f"{1:016x}"])
        )
        conn.execute(
            "insert into public.training_run_rows values (%s, %s)",
            (failed, ids["fb_" + f"{2:016x}"]),
        )

    with connect(clean_pg.trainer_dsn) as conn:
        candidates = {
            r[0] for r in conn.execute("select feedback_id from public.training_candidates")
        }
        quarantined = {
            r[0] for r in conn.execute("select feedback_id from public.feedback_quarantine")
        }
    # #1 was consumed by a succeeded run; #2 only by a failed run, so it is still a candidate
    assert candidates == {f"fb_{2:016x}", f"fb_{3:016x}"}
    assert quarantined == {f"fb_{4:016x}", f"fb_{5:016x}"}


# --- monitoring ----------------------------------------------------------------------------


def add_metric(conn, metric="psi.make", value=0.05, status="ok", computed_at="2026-11-02 06:00+00"):
    conn.execute(
        "insert into public.monitoring_metrics "
        "(computed_at, window_start, window_end, model_version, metric, value, status) "
        "values (%s, '2026-10-26 00:00+00', '2026-11-02 00:00+00', 'v1.0.0', %s, %s, %s)",
        (computed_at, metric, value, status),
    )


def test_latency_is_stored_and_must_not_be_negative(clean_pg):
    with connect(clean_pg.api_dsn) as conn:
        add_request(conn, n=1)
    with connect(clean_pg.admin_dsn) as conn:
        conn.execute("update public.raw_requests set latency_ms = 42")
        assert conn.execute("select latency_ms from public.raw_requests").fetchone()[0] == 42
        with pytest.raises(errors.CheckViolation):
            conn.execute("update public.raw_requests set latency_ms = -1")


def test_the_trainer_role_writes_and_reads_metrics_but_the_api_role_cannot(clean_pg):
    with connect(clean_pg.trainer_dsn) as conn:
        add_metric(conn)
        assert conn.execute("select count(*) from public.monitoring_metrics").fetchone()[0] == 1
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("update public.monitoring_metrics set value = 1")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("delete from public.monitoring_metrics")
    with connect(clean_pg.api_dsn) as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("select * from public.monitoring_metrics")
        with pytest.raises(errors.InsufficientPrivilege):
            add_metric(conn)


def test_metric_values_are_validated_and_unique_per_run(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        add_metric(conn)
        with pytest.raises(errors.UniqueViolation):
            add_metric(conn)  # the same metric twice in one run
        with pytest.raises(errors.CheckViolation):
            add_metric(conn, metric="psi.city", status="fine")
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                "insert into public.monitoring_metrics (window_start, window_end, metric, status) "
                "values ('2026-11-02', '2026-11-01', 'x', 'ok')"
            )


def test_monitoring_latest_shows_the_newest_value_of_each_metric(clean_pg):
    with connect(clean_pg.admin_dsn) as conn:
        add_metric(conn, "psi.make", 0.05, "ok", "2026-11-02 06:00+00")
        add_metric(conn, "psi.make", 0.31, "alert", "2026-11-09 06:00+00")
        add_metric(conn, "latency_p95_ms", 120, "ok", "2026-11-09 06:00+00")
    with connect(clean_pg.trainer_dsn) as conn:
        rows = {
            r[0]: (r[1], r[2])
            for r in conn.execute("select metric, value, status from public.monitoring_latest")
        }
    assert rows == {"psi.make": (0.31, "alert"), "latency_p95_ms": (120, "ok")}
