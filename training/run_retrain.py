"""Retraining pipeline CLI (used by .github/workflows/retrain.yml; also runnable locally).

  check    is there enough new listing data to justify a run?
  run      S1-S5: assemble data, review feedback, train a candidate, gate it against the champion
  promote  S6: publish an approved candidate (S3 + pointer + registry). Only the approval-gated job runs this.

Local dry run without any cloud account:
  uv run --group train python training/run_retrain.py run --champion-file artifacts/models/v1.0.0/model.json.gz \\
      --batches-dir path/to/new_batches --out artifacts/retrain/dryrun

Environment (in CI): S3_BUCKET, DATABASE_URL (the carprice_trainer role), API_URL + ADMIN_TOKEN (optional
reload), plus the usual AWS_* variables.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # for `service.model_source`
sys.path.insert(0, str(REPO / "training"))

from carprice.gate import GateConfig  # noqa: E402
from carprice.predictor import PricePredictor  # noqa: E402
from retrain.data import LISTINGS_PREFIX, LocalBatchSource, S3BatchSource  # noqa: E402
from retrain.db import TrainerDb  # noqa: E402
from retrain.runner import check_for_new_data, promote_run, run_retrain  # noqa: E402

DEFAULT_BASE = REPO / "datasets" / "pakwheels_pakistan_automobile_dataset.csv"


def github_output(**values) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            for key, value in values.items():
                handle.write(f"{key}={str(value).lower() if isinstance(value, bool) else value}\n")


def step_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def git_sha() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True, cwd=REPO
        ).strip()
    except Exception:
        return os.environ.get("GITHUB_SHA", "")[:7] or None


def s3_client():
    import boto3

    return boto3.client("s3")


def load_champion(args) -> PricePredictor:
    if args.champion_file:
        return PricePredictor.load(args.champion_file)
    if not args.s3_bucket:
        sys.exit("need --champion-file or --s3-bucket (S3_BUCKET)")
    from service.model_source import S3ModelProvider

    return S3ModelProvider(
        args.s3_bucket, "models/", Path(args.cache_dir), client=s3_client()
    ).load()


def batch_source(args):
    if args.batches_dir:
        return LocalBatchSource(args.batches_dir)
    if args.s3_bucket:
        return S3BatchSource(s3_client(), args.s3_bucket, LISTINGS_PREFIX)
    return None


def add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--s3-bucket", default=os.environ.get("S3_BUCKET"))
    p.add_argument("--champion-file", type=Path, help="local model file instead of the S3 pointer")
    p.add_argument("--batches-dir", type=Path, help="local directory of listing CSVs instead of S3")
    p.add_argument("--cache-dir", default=str(REPO / "artifacts" / "model-cache"))
    p.add_argument("--base-csv", type=Path, default=DEFAULT_BASE)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check")
    add_common(check)
    check.add_argument("--min-new-rows", type=int, default=3000)
    check.add_argument("--force", action="store_true")

    run = sub.add_parser("run")
    add_common(run)
    run.add_argument("--out", type=Path, default=None)
    run.add_argument(
        "--trigger", default="manual", choices=["schedule", "manual", "drift", "threshold"]
    )
    run.add_argument("--halflife-days", type=float, default=180)
    run.add_argument("--no-db", action="store_true")
    run.add_argument(
        "--allow-equal", action="store_true", help="do not require a strict improvement"
    )

    promote = sub.add_parser("promote")
    promote.add_argument("--run-dir", type=Path, required=True)
    promote.add_argument("--s3-bucket", default=os.environ.get("S3_BUCKET"))
    promote.add_argument("--approved-by", default=os.environ.get("GITHUB_ACTOR", "unknown"))
    promote.add_argument("--no-db", action="store_true")

    args = parser.parse_args()

    if args.command == "check":
        champion = load_champion(args)
        result = check_for_new_data(
            champion,
            batch_source(args),
            Path(args.cache_dir) / "batches",
            args.min_new_rows,
            args.force,
        )
        print(json.dumps(result, indent=2))
        github_output(should_run=result["should_run"], reason=result["reason"])
        step_summary(
            f"### Retrain check\n**{'Run' if result['should_run'] else 'Skip'}**: {result['reason']}"
        )
        return 0

    if args.command == "run":
        champion = load_champion(args)
        db = (
            None
            if args.no_db or not os.environ.get("DATABASE_URL")
            else TrainerDb(os.environ["DATABASE_URL"])
        )
        out = args.out or REPO / "artifacts" / "retrain" / datetime.now(UTC).strftime(
            "%Y%m%d-%H%M%S"
        )
        gate_cfg = GateConfig(require_improvement=not args.allow_equal)
        result = run_retrain(
            base_csv=args.base_csv,
            out_dir=out,
            champion=champion,
            batch_source=batch_source(args),
            db=db,
            s3_bucket=args.s3_bucket,
            trigger=args.trigger,
            halflife_days=args.halflife_days,
            gate_cfg=gate_cfg,
            git_sha=git_sha(),
        )
        report = (out / "report.md").read_text(encoding="utf-8")
        print(report)
        step_summary(report)
        github_output(gate_passed=result["gate_passed"], version=result["version"], run_dir=out)
        return 0

    if args.command == "promote":
        if not args.s3_bucket:
            sys.exit("--s3-bucket (S3_BUCKET) is required")
        db = (
            None
            if args.no_db or not os.environ.get("DATABASE_URL")
            else TrainerDb(os.environ["DATABASE_URL"])
        )
        outcome = promote_run(
            args.run_dir,
            s3_client(),
            args.s3_bucket,
            db=db,
            approved_by=args.approved_by,
            reload_url=os.environ.get("API_URL"),
            reload_token=os.environ.get("ADMIN_TOKEN"),
        )
        print(json.dumps(outcome, indent=2, default=str))
        step_summary(
            f"### Promoted {outcome['version']}\nPointer moved; previous champion: {outcome['archived']}."
        )
        github_output(version=outcome["version"])
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
