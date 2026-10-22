"""Orchestration of the retraining stages. Every function here is deterministic given its inputs and
safe to re-run; nothing reaches production except `promote_run`, which only the approval-gated
workflow job calls.

  S1 select   new listing batches + pending feedback
  S2 validate cleaning rules on listings (quarantine, never silent drops); review rules on feedback
  S3 snapshot cleaned train pool + golden set, with content hashes
  S4 train    same recipe and hyper-parameters as the champion, optional recency weighting
  S5 gate     challenger vs champion on the same golden set (src/carprice/gate.py)
  S6 promote  (separate step, after human approval) upload, move the S3 pointer, update the registry
"""

from __future__ import annotations

import hashlib
import json
import re
import traceback
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from carprice.feedback_review import calibration_report, review_feedback
from carprice.gate import GateConfig, evaluate_gate
from carprice.predictor import PricePredictor
from carprice.sanity import Check, run_all
from carprice.training import TrainConfig, fit_predictor, recency_weights
from publish_model import SIDE_FILES, write_pointer
from retrain.data import (
    BatchFile,
    BatchSource,
    assemble_raw,
    clean_and_split,
    new_batches,
    write_snapshot,
)
from retrain.db import TrainerDb

_VERSION = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


class PromotionRefused(RuntimeError):
    """The run did not pass the gate, or the candidate on disk is not the one that was gated."""


def next_version(champion_version: str, known: list[str] | tuple[str, ...] = ()) -> str:
    """v<major>.<max minor seen + 1>.0 — unique even when earlier candidates were rejected."""
    major, minor = 1, 0
    for version in [champion_version, *known]:
        m = _VERSION.match(version)
        if m:
            if int(m.group(1)) > major:
                major, minor = int(m.group(1)), 0
            if int(m.group(1)) == major:
                minor = max(minor, int(m.group(2)))
    return f"v{major}.{minor + 1}.0"


def sha256_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_for_new_data(
    champion: PricePredictor,
    source: BatchSource | None,
    work_dir: Path,
    min_new_rows: int = 3000,
    force: bool = False,
) -> dict:
    """Weekly trigger: is there enough listing data the champion has not seen?"""
    batches = source.fetch_all(work_dir) if source else []
    fresh = new_batches(batches, champion.metadata)
    rows = sum(b.rows for b in fresh)
    if force:
        reason = "forced by the operator"
    elif rows >= min_new_rows:
        reason = f"{rows} new listings (threshold {min_new_rows})"
    elif rows:
        reason = f"only {rows} new listings, below the threshold of {min_new_rows}"
    else:
        reason = "no new listing batches since the champion was trained"
    return {
        "should_run": bool(force or rows >= min_new_rows),
        "reason": reason,
        "new_rows": rows,
        "min_new_rows": min_new_rows,
        "new_batches": [{"key": b.key, "rows": b.rows, "sha256": b.sha256[:12]} for b in fresh],
        "champion_version": champion.version,
    }


def _champion_cutoff(champion: PricePredictor, base_raw: pd.DataFrame) -> pd.Timestamp:
    recorded = champion.metadata.get("data", {}).get("post_date_max")
    if recorded:
        return pd.Timestamp(recorded)
    # the first model was trained on the base export only
    return pd.to_datetime(base_raw["post_date"], format="%m/%d/%Y").max()


def _review_feedback(db: TrainerDb | None, log) -> dict:
    if db is None:
        return {"skipped": "no database configured"}
    pending = db.feedback("pending")
    summary: dict = {"reviewed": len(pending), "by_status": {}, "by_reason": {}}
    if len(pending):
        review = review_feedback(pending)
        db.apply_review(pending["id"].tolist(), review)
        summary["by_status"] = review["status"].value_counts().to_dict()
        summary["by_reason"] = (
            review.loc[review["reason_code"] != "", "reason_code"].value_counts().to_dict()
        )
        log(f"reviewed {len(pending)} feedback rows: {summary['by_status']}")
    accepted = db.feedback("accepted")
    summary["accepted_total"] = len(accepted)
    summary["calibration"] = (
        calibration_report(accepted) if len(accepted) else {"sufficient": False}
    )
    return summary


def run_retrain(
    *,
    base_csv: Path,
    out_dir: Path,
    champion: PricePredictor,
    batch_source: BatchSource | None = None,
    db: TrainerDb | None = None,
    s3_bucket: str | None = None,
    trigger: str = "manual",
    halflife_days: float | None = 180,
    train_overrides: dict | None = None,
    gate_cfg: GateConfig | None = None,
    sanity: Callable[[PricePredictor, pd.DataFrame | None], list[Check]] = run_all,
    git_sha: str | None = None,
    log: Callable[[str], None] = print,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = db.start_run(trigger, git_sha) if db else None
    try:
        run = _run(
            base_csv, out_dir, champion, batch_source, db, s3_bucket, run_id, halflife_days,
            train_overrides or {}, gate_cfg or GateConfig(), sanity, git_sha, trigger, log,
        )  # fmt: skip
    except Exception as exc:
        if db and run_id:
            db.finish_run(
                run_id, "failed", None, None, {"error": repr(exc), "trace": traceback.format_exc()}
            )
        raise
    (out_dir / "run.json").write_text(json.dumps(run, indent=2, default=str))
    (out_dir / "report.md").write_text(render_report(run), encoding="utf-8")
    if db and run_id:
        db.register(
            run["version"],
            "candidate" if run["gate_passed"] else "rejected",
            f"s3://{s3_bucket or '(none)'}/models/{run['version']}/model.json.gz",
            run["data"]["train_sha256"],
            git_sha,
            {
                "gate": run["gate_metrics"],
                "checks": run["checks"],
                "diagnostics": run["diagnostics"],
            },
        )
        db.finish_run(
            run_id,
            "succeeded" if run["gate_passed"] else "gated_out",
            run["data"]["train_sha256"],
            None,
            {
                "version": run["version"],
                "failures": [c["name"] for c in run["checks"] if not c["passed"]],
            },
        )
    return run


def _run(
    base_csv,
    out_dir,
    champion,
    source,
    db,
    s3_bucket,
    run_id,
    halflife,
    overrides,
    gate_cfg,
    sanity,
    git_sha,
    trigger,
    log,
) -> dict:  # noqa: E501
    # S1 + S2 (listings)
    base_raw = pd.read_csv(base_csv)
    batches: list[BatchFile] = source.fetch_all(out_dir / "batches") if source else []
    fresh = new_batches(batches, champion.metadata)
    raw, used, rejected = assemble_raw(base_raw, batches)
    train, golden, cleaned = clean_and_split(raw)
    log(
        f"{len(raw)} raw rows -> {len(cleaned.clean)} clean ({len(cleaned.quarantine)} quarantined); "
        f"train {len(train)}, golden {len(golden)}; {len(fresh)} new batch(es), {len(rejected)} rejected"
    )

    # S2 (feedback)
    feedback = _review_feedback(db, log)

    # S3
    snapshot = write_snapshot(train, golden, out_dir / "snapshot")

    # S4
    known = db.known_versions() if db else []
    version = next_version(champion.version, known)
    cutoff = _champion_cutoff(champion, base_raw)
    data_block = {
        "base_sha256": sha256_path(base_csv),
        "batches": [{"key": b.key, "sha256": b.sha256, "rows": b.rows} for b in used],
        "rejected_batches": rejected,
        "post_date_max": str(max(train["post_date"].max(), golden["post_date"].max()).date()),
        "recency_halflife_days": halflife,
        **snapshot,
    }
    cfg = TrainConfig.from_metadata(champion.metadata, **overrides)
    candidate, diagnostics = fit_predictor(
        train,
        cfg,
        version,
        weights=recency_weights(train["post_date"], halflife),
        metadata={"git_sha": git_sha, "data": data_block, "parent_version": champion.version},
        log=log,
    )
    cand_dir = out_dir / "candidate"
    cand_dir.mkdir(parents=True, exist_ok=True)
    model_path = cand_dir / "model.json.gz"
    candidate.save(model_path)
    digest = sha256_path(model_path)
    (cand_dir / "model.sha256").write_text(digest)
    size_mb = model_path.stat().st_size / 1e6

    # S5
    gate = evaluate_gate(
        champion, candidate, golden, reference=train, recent_after=cutoff,
        model_size_mb=size_mb, cfg=gate_cfg, sanity=sanity,
    )  # fmt: skip
    log(
        f"gate: {'PASS' if gate.passed else 'BLOCKED'} ({', '.join(c.name for c in gate.failures)})"
    )

    run = {
        "run_id": run_id,
        "trigger": trigger,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha,
        "version": version,
        "champion_version": champion.version,
        "champion_data_cutoff": str(cutoff.date()),
        "gate_passed": gate.passed,
        "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in gate.checks],
        "gate_metrics": gate.metrics,
        "diagnostics": diagnostics,
        "data": {
            "raw_rows": len(raw),
            "clean_rows": len(cleaned.clean),
            "quarantine_reasons": cleaned.report["quarantine_reasons"],
            "train_rows": len(train),
            "golden_rows": len(golden),
            "new_batches": [{"key": b.key, "rows": b.rows} for b in fresh],
            "rejected_batches": rejected,
            **snapshot,
        },
        "feedback": feedback,
        "candidate": {
            "sha256": digest,
            "size_mb": round(size_mb, 2),
            "path": "candidate/model.json.gz",
        },
    }
    # side files that travel with the model to S3 (see training/publish_model.py)
    (cand_dir / "metrics.json").write_text(
        json.dumps(
            {k: run[k] for k in ("version", "gate_metrics", "data", "checks")},
            indent=2,
            default=str,
        )
    )
    return run


def render_report(run: dict) -> str:
    verdict = (
        "✅ **Passed the gate: can be promoted**"
        if run["gate_passed"]
        else "⛔ **Blocked by the gate: not promoted**"
    )
    g = run["gate_metrics"]
    ch, cd = g["champion"], g["challenger"]
    d = g["delta_mdape"]
    rows = "\n".join(
        f"| {'✅' if c['passed'] else '❌'} | {c['name']} | {c['detail']} |" for c in run["checks"]
    )
    data = run["data"]
    fb = run["feedback"]
    cal = fb.get("calibration", {})
    cal_line = (
        f"confirmed sales land at **{cal['median_sale_to_estimate']:.1%}** of our estimate "
        f"(95% CI {cal['ci95'][0]:.1%}–{cal['ci95'][1]:.1%}, n={cal['n_sale_confirmed']})"
        if cal.get("sufficient")
        else f"not enough confirmed sales yet ({cal.get('n_sale_confirmed', 0)} so far)"
    )
    batches = ", ".join(f"{b['key']} ({b['rows']} rows)" for b in data["new_batches"]) or "none"
    recent = g.get("recent")
    recent_line = (
        f"\nOn the {recent['rows']} golden listings newer than the champion's data: median error "
        f"{recent['champion_mdape']:.2%} → {recent['challenger_mdape']:.2%}.\n"
        if recent
        else ""
    )
    next_step = (
        "Approve the **promote** job in the workflow run to publish this model; the API picks it up "
        "within minutes."
        if run["gate_passed"]
        else "Nothing is published. Fix the failing checks (or add more data) and run again."
    )
    return f"""# Retraining report — candidate {run["version"]} vs champion {run["champion_version"]}

{verdict}

| | Champion {run["champion_version"]} | Candidate {run["version"]} |
|---|---|---|
| Median error (golden, {g["golden_rows"]} listings) | {ch["mdape"]:.2%} | {cd["mdape"]:.2%} |
| Within 10% | {ch["within_10pct"]:.1%} | {cd["within_10pct"]:.1%} |
| Within 20% | {ch["within_20pct"]:.1%} | {cd["within_20pct"]:.1%} |
| Mean error | {ch["mape"]:.2%} | {cd["mape"]:.2%} |

Change in median error: **{d["point"]:+.2%}** (95% CI {d["ci95"][0]:+.2%} … {d["ci95"][1]:+.2%}).
{recent_line}
## Gate

| | Check | Detail |
|---|---|---|
{rows}

## Data
- New listing batches: {batches}
- {data["raw_rows"]:,} raw rows → {data["clean_rows"]:,} clean → **{data["train_rows"]:,} train / {data["golden_rows"]:,} golden**
- Quarantined by reason: {data["quarantine_reasons"]}
- Rejected batches: {data["rejected_batches"] or "none"}
- Snapshot hashes: train `{data["train_sha256"][:12]}`, golden `{data["golden_sha256"][:12]}`

## Feedback
{("Skipped: " + fb["skipped"]) if "skipped" in fb else f"{fb['reviewed']} new submissions reviewed: {fb['by_status']}; {cal_line}."}

## Next step
{next_step}
"""


# ---- promotion (S6) -----------------------------------------------------------------------------


def remote_sha256(s3, bucket: str, key: str) -> str | None:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    except Exception:  # noqa: BLE001
        return None
    digest = hashlib.sha256()
    for chunk in body.iter_chunks(1 << 20):
        digest.update(chunk)
    return digest.hexdigest()


def promote_run(
    run_dir: Path,
    s3,
    bucket: str,
    db: TrainerDb | None = None,
    approved_by: str = "unknown",
    prefix: str = "models/",
    reload_url: str | None = None,
    reload_token: str | None = None,
    log: Callable[[str], None] = print,
) -> dict:
    """Publish an approved candidate. Safe to run again after a partial failure."""
    run = json.loads((run_dir / "run.json").read_text())
    if not run["gate_passed"]:
        raise PromotionRefused(f"{run['version']} did not pass the gate")
    cand = run_dir / "candidate"
    model = cand / "model.json.gz"
    digest = sha256_path(model)
    if digest != run["candidate"]["sha256"]:
        raise PromotionRefused("the candidate file differs from the one that was gated")
    version, key = run["version"], f"{prefix}{run['version']}/model.json.gz"

    # 1. data snapshots (content-addressed, so re-uploading is harmless)
    for name in ("train_pool", "golden_test"):
        sha = run["data"]["train_sha256" if name == "train_pool" else "golden_sha256"]
        s3.upload_file(
            str(run_dir / "snapshot" / f"{name}.parquet"), bucket, f"datasets/snapshots/{sha}/{name}.parquet",
            ExtraArgs={"ServerSideEncryption": "AES256"},
        )  # fmt: skip

    # 2. model files (immutable: an existing identical copy means an earlier attempt got this far)
    remote = remote_sha256(s3, bucket, key)
    if remote is None:
        extra = {"ServerSideEncryption": "AES256"}
        s3.upload_file(
            str(model), bucket, key, ExtraArgs=extra | {"ContentType": "application/gzip"}
        )
        for name in SIDE_FILES:
            if (cand / name).exists():
                s3.upload_file(
                    str(cand / name), bucket, f"{prefix}{version}/{name}", ExtraArgs=extra
                )
    elif remote != digest:
        raise PromotionRefused(f"s3://{bucket}/{key} already exists with different content")

    # 3. the pointer is the commit point: from here on the API will pick the new model up
    pointer = {
        "version": version,
        "path": key,
        "sha256": digest,
        "published_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_pointer(s3, bucket, prefix, pointer)
    log(f"pointer now at {version}")

    # 4. registry (idempotent; a failure here is repaired by running promote again)
    archived = db.promote(version, approved_by) if db else None

    reload_status = None
    if reload_url and reload_token:
        try:
            req = urllib.request.Request(
                reload_url.rstrip("/") + "/admin/reload-model", method="POST",
                headers={"X-Admin-Token": reload_token},
            )  # fmt: skip
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                reload_status = resp.status
        except Exception as exc:  # noqa: BLE001 - not fatal: the API also polls the pointer
            reload_status = f"failed: {exc}"
    return {"version": version, "archived": archived, "pointer": pointer, "reload": reload_status}
