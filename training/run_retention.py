"""Apply the data-retention policy (docs/privacy.md) by calling public.purge_old_data().

  DATABASE_URL=<carprice_trainer url> uv run --group api python training/run_retention.py            # do it
  DATABASE_URL=...                    uv run --group api python training/run_retention.py --dry-run  # count only

The pipeline role cannot delete or update the tables directly; the SQL function is the one controlled way.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg

DEFAULTS = {"requests_days": 180, "client_id_days": 120, "notes_days": 90}


def purge(
    dsn: str, requests_days: int, client_id_days: int, notes_days: int, dry_run: bool
) -> dict:
    with psycopg.connect(dsn, prepare_threshold=None) as conn:
        row = conn.execute(
            "select requests_deleted, client_ids_cleared, notes_cleared "
            "from public.purge_old_data(%s, %s, %s, %s)",
            (requests_days, client_id_days, notes_days, dry_run),
        ).fetchone()
    return {
        "dry_run": dry_run,
        "requests_deleted" if not dry_run else "requests_would_be_deleted": row[0],
        "client_ids_cleared" if not dry_run else "client_ids_would_be_cleared": row[1],
        "notes_cleared" if not dry_run else "notes_would_be_cleared": row[2],
        "policy_days": {
            "requests": requests_days,
            "client_id": client_id_days,
            "notes": notes_days,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests-days", type=int, default=DEFAULTS["requests_days"])
    parser.add_argument("--client-id-days", type=int, default=DEFAULTS["client_id_days"])
    parser.add_argument("--notes-days", type=int, default=DEFAULTS["notes_days"])
    parser.add_argument(
        "--dry-run", action="store_true", help="count what would change, change nothing"
    )
    args = parser.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("DATABASE_URL (the carprice_trainer role) is required")
    result = purge(dsn, args.requests_days, args.client_id_days, args.notes_days, args.dry_run)
    print(json.dumps(result, indent=2))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("### Data retention\n```json\n" + json.dumps(result, indent=2) + "\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
