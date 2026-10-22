"""Monitoring CLI (used by .github/workflows/monitor.yml; also runnable locally).

  uv run --group api --group monitor python training/run_monitor.py run --s3-bucket B --api-url URL

Needs DATABASE_URL (the carprice_trainer role) for the live data, a champion (S3 pointer or
--champion-file) for the reference, and optionally API_URL to probe /health.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "training"))

from monitor.alerts import github_transport, sync_issues  # noqa: E402
from monitor.db import MonitorDb  # noqa: E402
from monitor.reference import build_profile, load_reference_frame  # noqa: E402
from monitor.runner import probe_health, run_monitor  # noqa: E402
from run_retrain import DEFAULT_BASE, github_output, load_champion, s3_client, step_summary  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--s3-bucket", default=os.environ.get("S3_BUCKET"))
    run.add_argument("--champion-file", type=Path)
    run.add_argument("--cache-dir", default=str(REPO / "artifacts" / "model-cache"))
    run.add_argument("--base-csv", type=Path, default=DEFAULT_BASE)
    run.add_argument("--api-url", default=os.environ.get("API_URL"))
    run.add_argument("--window-days", type=float, default=7)
    run.add_argument("--baseline-days", type=float, default=28)
    run.add_argument("--out", type=Path, default=REPO / "artifacts" / "monitor" / "run")
    run.add_argument("--github-issues", action="store_true", help="open/close issues for alerts")
    run.add_argument("--fail-on-alert", action="store_true", help="exit 3 when any metric alerts")
    args = parser.parse_args()

    if not os.environ.get("DATABASE_URL"):
        sys.exit(
            "DATABASE_URL (the carprice_trainer role) is required: monitoring reads the live data"
        )

    champion = load_champion(args)
    s3 = s3_client() if args.s3_bucket else None
    reference, source = load_reference_frame(
        champion, args.base_csv, s3, args.s3_bucket, Path(args.cache_dir)
    )
    print(f"reference: {len(reference)} rows ({source})")

    pointer_version = None
    if s3 is not None and args.s3_bucket:
        try:
            from service.model_source import S3ModelProvider

            pointer_version = S3ModelProvider(
                args.s3_bucket, "models/", Path(args.cache_dir), client=s3
            ).read_pointer()["version"]
        except Exception as exc:  # noqa: BLE001
            print(f"could not read the pointer: {exc}")

    db = MonitorDb(os.environ["DATABASE_URL"])
    result = run_monitor(
        champion=champion,
        profile=build_profile(champion, reference),
        reference_source=source,
        source=db,
        now=datetime.now(UTC),
        out_dir=args.out,
        window_days=args.window_days,
        baseline_days=args.baseline_days,
        probe=probe_health(args.api_url) if args.api_url else None,
        pointer_version=pointer_version,
        db=db,
    )
    report = (args.out / "report.md").read_text(encoding="utf-8")
    print(report)
    step_summary(report)
    github_output(overall=result["overall"], alerts=len(result["alerts"]))

    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if args.github_issues and token and repo:
        from carprice.monitoring import Metric

        metrics = [Metric(**d) for d in result["metrics"]]
        run_url = None
        if os.environ.get("GITHUB_RUN_ID"):
            run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        print("issues:", sync_issues(metrics, repo, github_transport(token), run_url))
    return 3 if args.fail_on_alert and result["alerts"] else 0


if __name__ == "__main__":
    sys.exit(main())
