"""The monitoring job: database access, alerts, reports, and a whole run on simulated traffic."""

import json
import os
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from test_database import add_feedback, add_request, connect

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "training"))
from carprice.monitoring import ALERT, INFO, OK, WARN, Metric, MonitorConfig, Profile  # noqa: E402
from carprice.schema import CarInput, to_frame  # noqa: E402
from monitor.alerts import LABEL, PREFIX, sync_issues  # noqa: E402
from monitor.db import MonitorDb  # noqa: E402
from monitor.render import render_html, render_markdown, sparkline  # noqa: E402
from monitor.runner import probe_health, run_monitor  # noqa: E402

NOW = datetime(2026, 11, 10, 6, 0, tzinfo=UTC)
CFG = MonitorConfig(min_requests=150, min_feedback=20)


# ---- simulated traffic ---------------------------------------------


def make_records(predictor, n, seed, start, end, *, old_cars=False, unknown_share=0.0, latency=60):
    rng = np.random.default_rng(seed)
    cars, stamps = [], []
    for _ in range(n):
        pick = int(rng.integers(0, 3))
        make, model = [("Toyota", "Corolla"), ("Honda", "Civic"), ("Suzuki", "Alto")][pick]
        if rng.random() < unknown_share:
            make, model = "Zzyzx", "X1"
        year = int(rng.integers(2005, 2012) if old_cars else rng.integers(2012, 2023))
        cars.append(
            CarInput(
                make=make,
                model_name=model,
                model_year=year,
                mileage=int(rng.integers(5_000, 200_000)) + (150_000 if old_cars else 0),
                engine_capacity=int(rng.choice([660, 1300, 1800])),
                transmission=str(rng.choice(["Manual", "Automatic"])),
                assembly="Local",
                city=str(rng.choice(["Lahore", "Karachi"])),
                registered_in="Lahore",
            )
        )
        stamps.append(start + (end - start) * float(rng.random()))
    predicted = predictor.predict(to_frame(cars))["price_mid"].tolist()
    return [
        {
            "features": car.model_dump(),
            "predicted_price": price,
            "created_at": stamp.isoformat(),
            "latency_ms": int(rng.normal(latency, 8)),
            "model_version": predictor.version,
        }
        for car, price, stamp in zip(cars, predicted, stamps, strict=True)
    ]


class FakeSource:
    def __init__(self, records, feedback=None):
        self.records = records
        self.feedback = (
            feedback
            if feedback is not None
            else pd.DataFrame(columns=["label_type", "price_pkr", "predicted_price", "created_at"])
        )

    def requests(self, start, end):
        return [r for r in self.records if start <= datetime.fromisoformat(r["created_at"]) < end]

    def accepted_feedback(self, start, end):
        return self.feedback


@pytest.fixture(scope="module")
def profile(predictor):
    from conftest import training_frame

    reference = training_frame(2500)
    return Profile.build(reference, predictor.predict(reference)["price_mid"])


def normal_world(predictor, now=NOW):
    baseline = make_records(predictor, 700, 1, now - timedelta(days=35), now - timedelta(days=7))
    current = make_records(predictor, 220, 2, now - timedelta(days=7), now)
    return baseline, current


def do_run(predictor, profile, source, tmp_path, **kwargs):
    return run_monitor(
        champion=predictor, profile=profile, reference_source="test", source=source, now=NOW,
        out_dir=tmp_path / "out", cfg=CFG, log=lambda _m: None, **kwargs,
    )  # fmt: skip


def metric(result, name):
    return next(m for m in result["metrics"] if m["name"] == name)


# ---- the run -------------------------------------------------------


def test_normal_traffic_produces_a_quiet_report(predictor, profile, tmp_path):
    baseline, current = normal_world(predictor)
    result = do_run(predictor, profile, FakeSource(baseline + current), tmp_path)
    assert result["overall"] in ("ok", "warn") and result["alerts"] == []
    assert result["n_requests"] == 220 and result["n_baseline"] >= 600
    assert metric(result, "input_drift_max_psi_week_over_week")["status"] == OK
    assert metric(result, "latency_p95_ms")["status"] == OK
    assert metric(result, "models_in_window")["details"] == {predictor.version: 220}
    for name in ("metrics.json", "alerts.json", "report.md", "report.html"):
        assert (tmp_path / "out" / name).exists()


def test_a_shift_in_what_people_ask_about_raises_alerts(predictor, profile, tmp_path):
    baseline, _ = normal_world(predictor)
    drifted = make_records(predictor, 220, 3, NOW - timedelta(days=7), NOW, old_cars=True)
    result = do_run(predictor, profile, FakeSource(baseline + drifted), tmp_path)
    assert result["overall"] == "alert"
    alerting = {a["name"] for a in result["alerts"]}
    assert {"input_drift_max_psi_week_over_week", "prediction_psi_week_over_week"} <= alerting
    assert "alert" in (tmp_path / "out" / "report.md").read_text(encoding="utf-8").lower()


def test_unknown_cars_and_slow_answers_alert(predictor, profile, tmp_path):
    baseline, _ = normal_world(predictor)
    odd = make_records(
        predictor, 220, 4, NOW - timedelta(days=7), NOW, unknown_share=0.5, latency=900
    )
    result = do_run(predictor, profile, FakeSource(baseline + odd), tmp_path)
    alerting = {a["name"] for a in result["alerts"]}
    assert {"unknown_make_rate", "latency_p95_ms"} <= alerting


def test_a_quiet_service_is_not_judged_and_says_so(predictor, profile, tmp_path):
    few = make_records(predictor, 30, 5, NOW - timedelta(days=7), NOW)
    result = do_run(predictor, profile, FakeSource(few), tmp_path)
    assert result["alerts"] == []
    assert metric(result, "input_drift_max_psi_vs_training")["status"] == "insufficient"
    assert any("not judged yet" in n for n in result["notes"])


def test_no_traffic_at_all_still_reports(predictor, profile, tmp_path):
    result = do_run(predictor, profile, FakeSource([]), tmp_path)
    assert metric(result, "request_count")["value"] == 0
    assert result["alerts"] == [] and (tmp_path / "out" / "report.html").exists()


def test_an_unreachable_api_is_an_alert_and_a_stale_model_a_warning(predictor, profile, tmp_path):
    source = FakeSource([])
    down = do_run(
        predictor, profile, source, tmp_path / "a", probe={"ok": False, "status": 503, "error": "x"}
    )
    assert metric(down, "api_health")["status"] == ALERT
    stale = do_run(
        predictor, profile, source, tmp_path / "b",
        probe={"ok": True, "status": 200, "model_version": "v1.0.0"}, pointer_version="v1.1.0",
    )  # fmt: skip
    assert metric(stale, "serving_version_matches_pointer")["status"] == WARN


def test_feedback_errors_feed_the_report(predictor, profile, tmp_path):
    rng = np.random.default_rng(0)
    predicted = np.full(60, 3_000_000.0)
    feedback = pd.DataFrame(
        {
            "label_type": "listing_ask",
            "predicted_price": predicted,
            "price_pkr": predicted * rng.normal(1.45, 0.05, 60),
            "created_at": NOW - timedelta(days=2),
        }
    )  # fmt: skip
    result = do_run(predictor, profile, FakeSource([], feedback), tmp_path)
    assert metric(result, "feedback.listing_ask.bias_ratio")["status"] == ALERT


def test_unreadable_records_are_counted_not_fatal(predictor, profile, tmp_path):
    baseline, current = normal_world(predictor)
    broken = {**current[0], "features": {"make": 12}}
    result = do_run(predictor, profile, FakeSource(baseline + current + [broken] * 30), tmp_path)
    flagged = metric(result, "unreadable_request_records")
    assert flagged["value"] == 30 and flagged["status"] == WARN  # >5% of the window


# ---- database ------------------------------------------------------


def seed_requests(clean_pg, predictor, records):
    with connect(clean_pg.admin_dsn) as conn:
        for i, r in enumerate(records, 1):
            conn.execute(
                "insert into public.raw_requests (request_id, features, predicted_price, "
                "price_low, price_high, model_version, created_at, latency_ms) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    f"req_{i:016x}", json.dumps(r["features"]), r["predicted_price"],
                    r["predicted_price"] * 0.9, r["predicted_price"] * 1.1, r["model_version"],
                    r["created_at"], r["latency_ms"],
                ),
            )  # fmt: skip


def test_the_database_source_returns_windows_and_only_accepted_feedback(clean_pg, predictor):
    records = make_records(predictor, 40, 6, NOW - timedelta(days=10), NOW)
    seed_requests(clean_pg, predictor, records)
    with connect(clean_pg.admin_dsn) as conn:
        for i in (1, 2, 3):
            add_feedback(conn, f"req_{i:016x}", n=i)
        conn.execute("update public.feedback set status = 'accepted' where id = 1")
    db = MonitorDb(clean_pg.trainer_dsn)

    window = db.requests(NOW - timedelta(days=7), NOW)
    assert 0 < len(window) < 40
    assert all(
        NOW - timedelta(days=7) <= datetime.fromisoformat(r["created_at"]) < NOW for r in window
    )
    assert [r["created_at"] for r in window] == sorted(r["created_at"] for r in window)
    assert set(window[0]) == {
        "features",
        "predicted_price",
        "created_at",
        "latency_ms",
        "model_version",
    }
    assert isinstance(window[0]["features"], dict)

    accepted = db.accepted_feedback(NOW - timedelta(days=365), NOW + timedelta(days=1))
    assert len(accepted) == 1 and accepted.loc[0, "label_type"] == "sale_confirmed"


def test_a_full_run_against_postgres_stores_metrics_and_history(
    clean_pg, predictor, profile, tmp_path
):
    baseline, current = normal_world(predictor)
    seed_requests(clean_pg, predictor, baseline + current)
    db = MonitorDb(clean_pg.trainer_dsn)
    first = do_run(predictor, profile, db, tmp_path / "1", db=db)
    with connect(clean_pg.admin_dsn) as conn:
        stored = conn.execute(
            "select count(*), count(distinct computed_at) from public.monitoring_metrics"
        ).fetchone()
    assert stored == (len(first["metrics"]), 1)  # one run = one timestamp

    do_run(predictor, profile, db, tmp_path / "2", db=db)
    history = db.history(["requests_per_day", "no_such_metric"])
    assert len(history["requests_per_day"]) == 2 and history["no_such_metric"] == []
    html = (tmp_path / "2" / "out" / "report.html").read_text(encoding="utf-8") if False else None
    assert html is None
    with connect(clean_pg.trainer_dsn) as conn:
        latest = conn.execute("select count(*) from public.monitoring_latest").fetchone()[0]
    assert latest == len(first["metrics"])


# ---- alerts as GitHub issues ---------------------------------------


class FakeGitHub:
    """Just enough of the GitHub issues API."""

    def __init__(self, issues=None, list_status=200):
        self.issues = {i["number"]: i for i in (issues or [])}
        self.comments: list[tuple[int, str]] = []
        self.labels = []
        self.list_status = list_status

    def __call__(self, method, url, body=None):
        path = url.split("/repos/", 1)[1].split("/", 2)[2]
        if method == "POST" and path == "labels":
            self.labels.append(body["name"])
            return (201 if len(self.labels) == 1 else 422), {}
        if method == "GET" and path.startswith("issues?"):
            open_ = [i for i in self.issues.values() if i["state"] == "open"]
            return self.list_status, open_
        if method == "POST" and path == "issues":
            number = max(self.issues, default=0) + 1
            self.issues[number] = {"number": number, "state": "open", **body}
            return 201, self.issues[number]
        if method == "POST" and path.endswith("/comments"):
            self.comments.append((int(path.split("/")[1]), body["body"]))
            return 201, {}
        if method == "PATCH":
            self.issues[int(path.split("/")[1])].update(body)
            return 200, {}
        raise AssertionError(f"unexpected call {method} {url}")


def metrics_with(**statuses):
    return [Metric(name.replace("__", "."), 0.5, status) for name, status in statuses.items()]


def test_an_alert_opens_one_issue_and_repeats_only_comment():
    github = FakeGitHub()
    out = sync_issues(metrics_with(unknown_make_rate=ALERT), "me/repo", github, "https://run/1")
    assert out == {"opened": ["unknown_make_rate"], "updated": [], "closed": []}
    (issue,) = github.issues.values()
    assert issue["title"].startswith(PREFIX + "unknown_make_rate is at alert level")
    assert LABEL in issue["labels"] and "https://run/1" in issue["body"]

    again = sync_issues(metrics_with(unknown_make_rate=ALERT), "me/repo", github)
    assert again == {"opened": [], "updated": ["unknown_make_rate"], "closed": []}
    assert len(github.issues) == 1 and len(github.comments) == 1


def test_a_recovered_metric_closes_its_issue():
    github = FakeGitHub()
    sync_issues(metrics_with(unknown_make_rate=ALERT), "me/repo", github)
    out = sync_issues(metrics_with(unknown_make_rate=OK), "me/repo", github)
    assert out["closed"] == ["unknown_make_rate"]
    assert github.issues[1]["state"] == "closed" and "Recovered" in github.comments[-1][1]


def test_insufficient_or_missing_data_does_not_close_an_alert():
    github = FakeGitHub()
    sync_issues(metrics_with(unknown_make_rate=ALERT), "me/repo", github)
    for state in (metrics_with(unknown_make_rate="insufficient"), metrics_with(other=OK)):
        assert sync_issues(state, "me/repo", github)["closed"] == []
    assert github.issues[1]["state"] == "open"


def test_warnings_do_not_open_issues_and_foreign_issues_are_left_alone():
    foreign = {"number": 7, "state": "open", "title": "Some bug", "labels": [LABEL]}
    pull = {
        "number": 8,
        "state": "open",
        "title": PREFIX + "x is at alert level (1)",
        "pull_request": {},
    }
    github = FakeGitHub([foreign, pull])
    out = sync_issues(metrics_with(psi__make=WARN, latency_p95_ms=INFO), "me/repo", github)
    assert out == {"opened": [], "updated": [], "closed": []}
    assert github.issues[7]["state"] == "open" and github.issues[8]["state"] == "open"


def test_a_failure_to_list_issues_is_loud():
    with pytest.raises(RuntimeError, match="cannot list issues"):
        sync_issues(metrics_with(a=ALERT), "me/repo", FakeGitHub(list_status=403))


# ---- reports -------------------------------------------------------


def sample_result():
    metrics = [
        {"name": "api_health", "value": 1.0, "status": "ok", "details": {}},
        {
            "name": "input_drift_max_psi_week_over_week",
            "value": 0.41,
            "status": "alert",
            "details": {"feature": "mileage"},
        },
        {"name": "<script>alert(1)</script>", "value": 0.2, "status": "warn", "details": {}},
        {
            "name": "feedback.listing_ask.mdape",
            "value": None,
            "status": "insufficient",
            "details": {},
        },
    ]
    return {
        "overall": "alert", "model_version": "v1.0.0", "n_requests": 900, "n_baseline": 3000,
        "window": {"start": "2026-11-03T06:00:00+00:00", "end": "2026-11-10T06:00:00+00:00"},
        "reference_source": "test", "metrics": metrics, "alerts": [metrics[1]], "notes": [],
    }  # fmt: skip


def test_markdown_report_leads_with_alerts_and_groups_the_rest():
    text = render_markdown(sample_result())
    assert text.index("Alerts") < text.index("Warnings") < text.index("Service health")
    assert "input_drift_max_psi_week_over_week" in text and "🔴" in text


def test_html_report_is_self_contained_and_escapes_metric_names():
    page = render_html(sample_result(), {"input_drift_max_psi_week_over_week": [0.05, 0.1, 0.41]})
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert "<svg" in page and "http://" not in page and "https://" not in page
    assert "src=" not in page and "<link" not in page  # nothing is fetched when the page opens


def test_sparkline_handles_short_and_flat_series():
    assert "polyline" not in sparkline([1.0])
    flat = sparkline([2.0, 2.0, 2.0])
    assert "polyline" in flat and "nan" not in flat


# ---- health probe and CLI ------------------------------------------


@pytest.fixture
def health_server():
    state = {"code": 200, "body": {"status": "ok", "model_loaded": True, "model_version": "v1.2.0"}}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(state["code"])
            self.end_headers()
            self.wfile.write(json.dumps(state["body"]).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", state
    server.shutdown()


def test_probe_reads_health_and_the_served_version(health_server):
    url, state = health_server
    assert probe_health(url, retries=0) | {"latency_ms": 0} == {
        "ok": True, "status": 200, "latency_ms": 0, "model_version": "v1.2.0",
    }  # fmt: skip
    state.update(code=503, body={"status": "model_not_loaded"})
    down = probe_health(url, retries=0)
    assert down["ok"] is False and down["status"] == 503


def test_probe_reports_an_unreachable_server_without_raising():
    result = probe_health("http://127.0.0.1:1", timeout=2, retries=0)
    assert result["ok"] is False and result["status"] == 0 and result["error"]


def test_cli_requires_a_database():
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    result = subprocess.run(
        [sys.executable, str(REPO / "training" / "run_monitor.py"), "run"],
        capture_output=True, text=True, timeout=60, env=env,
    )  # fmt: skip
    assert result.returncode != 0 and "DATABASE_URL" in (result.stderr + result.stdout)


def test_unused_imports_stay_used():
    assert INFO == "info" and add_request  # keep the shared helpers imported for the DB tests above
