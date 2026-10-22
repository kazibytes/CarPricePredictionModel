"""Database side of the pipeline, run as the `carprice_trainer` role (see supabase/migrations).

That role can only: read requests/feedback, update the review columns of feedback, and manage
training_runs and model_versions. Nothing here inserts or deletes requests or feedback.
"""

from __future__ import annotations

import json

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

FEEDBACK_COLUMNS = (
    "id, feedback_id, request_id, client_id, label_type, price_pkr, ratio_to_prediction, "
    "predicted_price, model_version, created_at, status"
)


class TrainerDb:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _connect(self):
        # prepare_threshold=None: safe behind Supabase's transaction pooler
        return psycopg.connect(self.dsn, autocommit=False, prepare_threshold=None)

    # -- feedback ---------------------------------------------------------------------------

    def feedback(self, status: str) -> pd.DataFrame:
        with self._connect() as conn:
            cur = conn.execute(
                f"select {FEEDBACK_COLUMNS} from public.feedback where status = %s order by id",
                (status,),
            )
            columns = [d.name for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=columns)

    def apply_review(self, ids: list[int], review: pd.DataFrame) -> int:
        """Set status/reason/trust on rows that are still pending (so a re-run changes nothing)."""
        rows = [
            (r.status, r.reason_code or None, float(r.trust_score), int(i))
            for i, r in zip(ids, review.itertuples(index=False), strict=True)
        ]
        if not rows:
            return 0
        with self._connect() as conn, conn.cursor() as cur:
            cur.executemany(
                "update public.feedback set status = %s, reason_code = %s, trust_score = %s, "
                "reviewed_at = now() where id = %s and status = 'pending'",
                rows,
            )
            return cur.rowcount

    # -- runs -------------------------------------------------------------------------------

    def start_run(self, trigger: str, git_sha: str | None) -> int:
        with self._connect() as conn:
            return conn.execute(
                "insert into public.training_runs (trigger, git_sha) values (%s, %s) returning id",
                (trigger, git_sha),
            ).fetchone()[0]

    def finish_run(
        self,
        run_id: int,
        outcome: str,
        snapshot_hash: str | None,
        report_uri: str | None,
        details: dict,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "update public.training_runs set finished_at = now(), outcome = %s, "
                "data_snapshot_hash = %s, report_uri = %s, details = %s where id = %s",
                (
                    outcome,
                    snapshot_hash,
                    report_uri,
                    Jsonb(json.loads(json.dumps(details, default=str))),
                    run_id,
                ),
            )

    # -- registry ---------------------------------------------------------------------------

    def known_versions(self) -> list[str]:
        with self._connect() as conn:
            return [r[0] for r in conn.execute("select version from public.model_versions")]

    def champion(self) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "select version, s3_uri, approved_by, approved_at from public.model_versions "
                "where status = 'champion'"
            ).fetchone()
        return (
            dict(zip(("version", "s3_uri", "approved_by", "approved_at"), row, strict=True))
            if row
            else None
        )

    def register(
        self,
        version: str,
        status: str,
        s3_uri: str,
        snapshot_hash: str | None,
        git_sha: str | None,
        metrics: dict,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "insert into public.model_versions "
                "(version, status, s3_uri, data_snapshot_hash, git_sha, metrics) "
                "values (%s, %s, %s, %s, %s, %s) "
                "on conflict (version) do update set status = excluded.status, metrics = excluded.metrics",
                (
                    version,
                    status,
                    s3_uri,
                    snapshot_hash,
                    git_sha,
                    Jsonb(json.loads(json.dumps(metrics, default=str))),
                ),
            )

    def promote(self, version: str, approved_by: str) -> str | None:
        """Make `version` the single champion and archive the previous one. Returns the old champion."""
        with self._connect() as conn:
            old = conn.execute(
                "select version from public.model_versions where status = 'champion'"
            ).fetchone()
            if old and old[0] == version:
                return None  # already champion: promoting twice is a no-op
            if old:
                conn.execute(
                    "update public.model_versions set status = 'archived' where version = %s",
                    (old[0],),
                )
            updated = conn.execute(
                "update public.model_versions set status = 'champion', approved_by = %s, "
                "approved_at = now() where version = %s returning version",
                (approved_by, version),
            ).fetchone()
            if updated is None:
                raise LookupError(f"{version} is not registered")
            return old[0] if old else None
