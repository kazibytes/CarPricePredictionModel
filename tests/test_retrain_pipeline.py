"""The whole retraining flow on synthetic listings: check -> run (S1-S5) -> promote (S6)."""

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import boto3
import pandas as pd
import pytest
from moto import mock_aws

from synth import raw_listings
from test_database import add_feedback, add_request, connect

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "training"))
from service.model_source import S3ModelProvider  # noqa: E402

from carprice.gate import GateConfig  # noqa: E402
from carprice.predictor import PricePredictor  # noqa: E402
from carprice.sanity import Check  # noqa: E402
from carprice.training import TrainConfig, fit_predictor  # noqa: E402
from retrain.data import LocalBatchSource, clean_and_split  # noqa: E402
from retrain.db import TrainerDb  # noqa: E402
from retrain.runner import (  # noqa: E402
    PromotionRefused,
    check_for_new_data,
    next_version,
    promote_run,
    render_report,
    run_retrain,
)

FAST = {
    "num_leaves": 8,
    "min_child_samples": 5,
    "learning_rate": 0.2,
    "bagging_freq": 1,
    "bagging_fraction": 0.9,
    "seed": 1,
    "verbose": -1,
}
SMALL = {"n_folds": 3, "max_rounds": 80, "early_stopping_rounds": 10}
SANITY_OK = lambda _m, _r: [Check("stub", True, "ok")]  # noqa: E731
SANITY_BAD = lambda _m, _r: [Check("year monotonic", False, "nope")]  # noqa: E731
PERMISSIVE = GateConfig(
    require_improvement=False, max_regression=1.0, segment_tolerance=1.0,
    coverage_band=(0.0, 1.0), bootstrap=100, max_latency_ms=10_000, min_recent_rows=50,
)  # fmt: skip
STRICT = GateConfig(bootstrap=200, max_latency_ms=10_000, min_recent_rows=50)
BUCKET = "carprice-test"


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("world")
    base = raw_listings(1500, seed=0)
    base_csv = root / "base.csv"
    base.to_csv(base_csv, index=False)
    train, _golden, _ = clean_and_split(base)
    champion, _ = fit_predictor(train, TrainConfig(params=FAST, huber_alpha=0.3, **SMALL), "v1.0.0")
    batches = root / "batches"
    batches.mkdir()
    raw_listings(700, seed=1, start="2024-07-01", price_factor=1.25).to_csv(
        batches / "2024-07.csv", index=False
    )
    return {"root": root, "base_csv": base_csv, "champion": champion, "batches": batches}


def do_run(world, out, **kwargs):
    args = {
        "base_csv": world["base_csv"],
        "out_dir": out,
        "champion": world["champion"],
        "batch_source": LocalBatchSource(world["batches"]),
        "train_overrides": SMALL,
        "gate_cfg": PERMISSIVE,
        "sanity": SANITY_OK,
        "halflife_days": 20,
        "git_sha": "abc1234",
        "log": lambda _m: None,
    } | kwargs
    return run_retrain(**args)


def test_next_version_never_collides():
    assert next_version("v1.0.0") == "v1.1.0"
    assert next_version("v1.0.0", ["v1.1.0", "v1.2.0"]) == "v1.3.0"  # rejected candidates count
    assert next_version("v2.4.1", ["v1.9.0"]) == "v2.5.0"
    assert next_version("weird") == "v1.1.0"


def test_check_decides_from_new_rows_since_the_champion(world):
    source = LocalBatchSource(world["batches"])
    out = check_for_new_data(world["champion"], source, world["root"] / "w", min_new_rows=500)
    assert (
        out["should_run"]
        and out["new_rows"] == 700
        and out["new_batches"][0]["key"] == "2024-07.csv"
    )
    low = check_for_new_data(world["champion"], source, world["root"] / "w", min_new_rows=5000)
    assert not low["should_run"] and "below the threshold" in low["reason"]
    forced = check_for_new_data(world["champion"], source, world["root"] / "w", 5000, force=True)
    assert forced["should_run"] and "forced" in forced["reason"]
    none = check_for_new_data(world["champion"], None, world["root"] / "w")
    assert not none["should_run"] and "no new listing batches" in none["reason"]


def test_a_run_produces_a_loadable_candidate_and_an_honest_report(world, tmp_path):
    run = do_run(world, tmp_path / "run")
    assert run["version"] == "v1.1.0" and run["champion_version"] == "v1.0.0"
    assert run["data"]["new_batches"] == [{"key": "2024-07.csv", "rows": 700}]
    assert run["data"]["train_rows"] > 1500 and run["data"]["golden_rows"] > 100
    assert run["feedback"] == {"skipped": "no database configured"}

    model = tmp_path / "run" / "candidate" / "model.json.gz"
    candidate = PricePredictor.load(model)
    assert candidate.version == "v1.1.0" and candidate.metadata["parent_version"] == "v1.0.0"
    meta = candidate.metadata["data"]
    assert meta["batches"][0]["rows"] == 700 and meta["train_sha256"] == run["data"]["train_sha256"]
    assert meta["post_date_max"] >= "2024-07-01"
    assert (tmp_path / "run" / "candidate" / "model.sha256").read_text() == run["candidate"][
        "sha256"
    ]

    report = (tmp_path / "run" / "report.md").read_text(encoding="utf-8")
    assert "candidate v1.1.0 vs champion v1.0.0" in report and "Median error" in report
    assert ("Passed the gate" in report) == run["gate_passed"]
    assert json.loads((tmp_path / "run" / "run.json").read_text())["version"] == "v1.1.0"


def test_the_candidate_beats_the_champion_on_listings_from_after_the_market_moved(world, tmp_path):
    run = do_run(world, tmp_path / "run")
    recent = run["gate_metrics"]["recent"]
    assert (
        recent["rows"] >= 50 and "2024-05-01" <= recent["after"] <= "2024-05-10"
    )  # base data ended in early May
    assert recent["challenger_mdape"] < recent["champion_mdape"] * 0.7  # it learned the +25% prices


def test_the_second_run_does_not_see_old_batches_as_new(world, tmp_path):
    first = do_run(world, tmp_path / "one")
    candidate = PricePredictor.load(tmp_path / "one" / "candidate" / "model.json.gz")
    check = check_for_new_data(candidate, LocalBatchSource(world["batches"]), tmp_path / "w", 1)
    assert not check["should_run"] and check["new_rows"] == 0
    assert first["data"]["new_batches"]


def test_a_failing_gate_blocks_and_says_why(world, tmp_path):
    run = do_run(world, tmp_path / "run", sanity=SANITY_BAD)
    assert not run["gate_passed"]
    failed = [c["name"] for c in run["checks"] if not c["passed"]]
    assert failed == ["behavioural sanity checks pass"]
    report = (tmp_path / "run" / "report.md").read_text(encoding="utf-8")
    assert "Blocked by the gate" in report and "Nothing is published" in report


def test_strict_gate_demands_evidence_of_improvement(world, tmp_path):
    same = replace(world["champion"])  # an "update" that changes nothing must not ship
    run = do_run(
        world,
        tmp_path / "run",
        champion=same,
        batch_source=None,
        gate_cfg=STRICT,
        halflife_days=None,
    )
    delta = run["gate_metrics"]["delta_mdape"]
    if run["gate_passed"]:  # only possible with a clear gain; otherwise the gate must have said no
        assert delta["ci95"][1] < 0
    else:
        assert "clearly better than the champion" in [
            c["name"] for c in run["checks"] if not c["passed"]
        ] or (delta["ci95"][1] > STRICT.max_regression)


def test_unreadable_batches_do_not_stop_the_run(world, tmp_path):
    batches = tmp_path / "batches"
    batches.mkdir()
    (batches / "broken.csv").write_text("a,b\n1,2\n")
    run = do_run(world, tmp_path / "run", batch_source=LocalBatchSource(batches))
    assert run["data"]["rejected_batches"][0]["key"] == "broken.csv"
    assert "missing columns" in run["data"]["rejected_batches"][0]["reason"]


def test_report_renders_without_calibration_data(world, tmp_path):
    run = do_run(world, tmp_path / "run")
    assert "Skipped: no database configured" in render_report(run)


# ---- with a database ----------------------------------------------------------------------------


def test_feedback_is_reviewed_and_the_run_is_recorded(world, clean_pg, tmp_path):
    with connect(clean_pg.admin_dsn) as conn:
        for i, (label, price) in enumerate(
            [("sale_confirmed", 2_850_000), ("user_estimate", 400_000), ("listing_ask", 3_000_000)],
            1,
        ):
            request_id = add_request(conn, n=i)
            add_feedback(
                conn, request_id, n=i, label_type=label, price_pkr=price,
                ratio_to_prediction=price / 3_000_000,
            )  # fmt: skip
    db = TrainerDb(clean_pg.trainer_dsn)
    run = do_run(world, tmp_path / "run", db=db, s3_bucket=BUCKET)

    assert run["feedback"]["reviewed"] == 3
    assert run["feedback"]["by_status"] == {"accepted": 2, "rejected": 1}  # 0.13x is nonsense
    assert run["feedback"]["by_reason"] == {"ratio_extreme": 1}
    assert db.feedback("pending").empty

    with connect(clean_pg.admin_dsn) as conn:
        outcome, snapshot = conn.execute(
            "select outcome, data_snapshot_hash from public.training_runs"
        ).fetchone()
        version, status, s3_uri = conn.execute(
            "select version, status, s3_uri from public.model_versions"
        ).fetchone()
    assert outcome == ("succeeded" if run["gate_passed"] else "gated_out")
    assert snapshot == run["data"]["train_sha256"]
    assert (version, s3_uri) == ("v1.1.0", f"s3://{BUCKET}/models/v1.1.0/model.json.gz")
    assert status == ("candidate" if run["gate_passed"] else "rejected")

    again = do_run(world, tmp_path / "run2", db=db, s3_bucket=BUCKET)
    assert again["version"] == "v1.2.0"  # the earlier candidate's number is not reused


def test_a_crash_is_recorded_as_a_failed_run_and_still_fails_loudly(world, clean_pg, tmp_path):
    db = TrainerDb(clean_pg.trainer_dsn)
    broken = replace(world["champion"], metadata={"version": "v1.0.0"})  # no hyper-parameters
    with pytest.raises(KeyError):
        do_run(world, tmp_path / "run", champion=broken, db=db)
    with connect(clean_pg.admin_dsn) as conn:
        outcome, details = conn.execute(
            "select outcome, details from public.training_runs"
        ).fetchone()
    assert outcome == "failed" and "KeyError" in details["error"]


# ---- promotion ----------------------------------------------------------------------------------


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def keys(s3):
    return {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])}


def test_promotion_publishes_everything_and_the_api_can_load_it(world, s3, clean_pg, tmp_path):
    db = TrainerDb(clean_pg.trainer_dsn)
    with connect(clean_pg.admin_dsn) as conn:  # the champion currently in the registry
        conn.execute(
            "insert into public.model_versions (version, status, s3_uri, approved_at) "
            "values ('v1.0.0', 'champion', 's3://x', now())"
        )
    run = do_run(world, tmp_path / "run", db=db, s3_bucket=BUCKET)
    out = promote_run(tmp_path / "run", s3, BUCKET, db=db, approved_by="alice", log=lambda _m: None)

    assert out["version"] == "v1.1.0" and out["archived"] == "v1.0.0"
    assert {
        "models/latest.json", "models/v1.1.0/model.json.gz", "models/v1.1.0/metrics.json",
        "models/v1.1.0/model.sha256",
        f"datasets/snapshots/{run['data']['train_sha256']}/train_pool.parquet",
        f"datasets/snapshots/{run['data']['golden_sha256']}/golden_test.parquet",
    } <= keys(s3)  # fmt: skip
    assert db.champion()["version"] == "v1.1.0" and db.champion()["approved_by"] == "alice"

    served = S3ModelProvider(BUCKET, cache_dir=tmp_path / "cache", client=s3).load()
    assert served.version == "v1.1.0"
    assert (
        s3.head_object(Bucket=BUCKET, Key="models/v1.1.0/model.json.gz")["ServerSideEncryption"]
        == "AES256"
    )


def test_promotion_can_be_repeated_after_a_partial_failure(world, s3, tmp_path):
    do_run(world, tmp_path / "run")
    first = promote_run(tmp_path / "run", s3, BUCKET, log=lambda _m: None)
    pointer = s3.get_object(Bucket=BUCKET, Key="models/latest.json")["Body"].read()
    second = promote_run(tmp_path / "run", s3, BUCKET, log=lambda _m: None)
    assert first["version"] == second["version"]
    assert json.loads(pointer)["sha256"] == first["pointer"]["sha256"]


def test_a_blocked_candidate_cannot_be_promoted(world, s3, tmp_path):
    do_run(world, tmp_path / "run", sanity=SANITY_BAD)
    with pytest.raises(PromotionRefused, match="did not pass the gate"):
        promote_run(tmp_path / "run", s3, BUCKET, log=lambda _m: None)
    assert keys(s3) == set()


def test_a_candidate_changed_after_gating_is_refused(world, s3, tmp_path):
    do_run(world, tmp_path / "run")
    model = tmp_path / "run" / "candidate" / "model.json.gz"
    model.write_bytes(model.read_bytes() + b"tampered")
    with pytest.raises(PromotionRefused, match="differs from the one that was gated"):
        promote_run(tmp_path / "run", s3, BUCKET, log=lambda _m: None)
    assert keys(s3) == set()


def test_an_existing_version_with_different_content_is_never_overwritten(world, s3, tmp_path):
    do_run(world, tmp_path / "run")
    s3.put_object(Bucket=BUCKET, Key="models/v1.1.0/model.json.gz", Body=b"someone else's model")
    with pytest.raises(PromotionRefused, match="already exists with different content"):
        promote_run(tmp_path / "run", s3, BUCKET, log=lambda _m: None)
    assert "models/latest.json" not in keys(s3)


def test_an_unreachable_api_does_not_undo_a_promotion(world, s3, tmp_path):
    do_run(world, tmp_path / "run")
    out = promote_run(
        tmp_path / "run",
        s3,
        BUCKET,
        reload_url="http://127.0.0.1:1",
        reload_token="t",
        log=lambda _m: None,
    )
    assert str(out["reload"]).startswith("failed") and "models/latest.json" in keys(s3)


# ---- command line -------------------------------------------------------------------------------


def test_cli_check_prints_json_and_writes_github_outputs(world, tmp_path):
    champion_file = tmp_path / "champion.json.gz"
    world["champion"].save(champion_file)
    github_output = tmp_path / "gh_output.txt"
    result = subprocess.run(
        [
            sys.executable, str(REPO / "training" / "run_retrain.py"), "check",
            "--champion-file", str(champion_file), "--batches-dir", str(world["batches"]),
            "--min-new-rows", "500", "--cache-dir", str(tmp_path / "cache"),
        ],
        capture_output=True, text=True, timeout=120,
        env={**__import__("os").environ, "GITHUB_OUTPUT": str(github_output)},
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["should_run"] is True
    lines = github_output.read_text().splitlines()
    assert "should_run=true" in lines and any(
        line.startswith("reason=700 new listings") for line in lines
    )


def test_cli_run_without_a_champion_source_refuses(tmp_path):
    result = subprocess.run(
        [sys.executable, str(REPO / "training" / "run_retrain.py"), "run"],
        capture_output=True, text=True, timeout=60,
        env={**__import__("os").environ, "S3_BUCKET": ""},
    )  # fmt: skip
    assert result.returncode != 0 and "--champion-file" in (result.stderr + result.stdout)


def test_all_frames_are_unaffected_by_pandas_index_state(world):
    # run twice on identical inputs: same data hashes (the snapshot is reproducible)
    a = clean_and_split(pd.read_csv(world["base_csv"]))[0]
    b = clean_and_split(pd.read_csv(world["base_csv"]))[0]
    pd.testing.assert_frame_equal(a, b)
