"""Read live data and write metrics, as the `carprice_trainer` role (select on requests/feedback and
monitoring_metrics, insert on monitoring_metrics; see supabase/migrations)."""

from __future__ import annotations

import json
from datetime import datetime

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

from carprice.monitoring import Metric


class MonitorDb:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _connect(self):
        return psycopg.connect(self.dsn, autocommit=False, prepare_threshold=None)

    def requests(self, start: datetime, end: datetime) -> list[dict]:
        """Logged predictions in [start, end): features, estimate, time, latency, model version."""
        with self._connect() as conn:
            rows = conn.execute(
                "select features, predicted_price, created_at, latency_ms, model_version "
                "from public.raw_requests where created_at >= %s and created_at < %s order by created_at",
                (start, end),
            ).fetchall()
        return [
            {
                "features": r[0],
                "predicted_price": r[1],
                "created_at": r[2].isoformat(),
                "latency_ms": r[3],
                "model_version": r[4],
            }
            for r in rows
        ]

    def accepted_feedback(self, start: datetime, end: datetime) -> pd.DataFrame:
        with self._connect() as conn:
            cur = conn.execute(
                "select label_type, price_pkr, predicted_price, created_at from public.feedback "
                "where status = 'accepted' and created_at >= %s and created_at < %s",
                (start, end),
            )
            return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])

    def write_metrics(
        self,
        metrics: list[Metric],
        window_start: datetime,
        window_end: datetime,
        model_version: str | None,
    ) -> int:
        rows = [
            (
                window_start,
                window_end,
                model_version,
                m.name,
                m.value,
                m.status,
                Jsonb(json.loads(json.dumps(m.details, default=str))),
            )
            for m in metrics
        ]
        with self._connect() as conn, conn.cursor() as cur:
            # one computed_at for the whole run: now() is fixed within the transaction
            cur.executemany(
                "insert into public.monitoring_metrics "
                "(window_start, window_end, model_version, metric, value, status, details) "
                "values (%s, %s, %s, %s, %s, %s, %s)",
                rows,
            )
            return len(rows)

    def history(self, metrics: list[str], limit: int = 30) -> dict[str, list[float]]:
        """Recent values per metric, oldest first (for sparklines)."""
        out: dict[str, list[float]] = {}
        with self._connect() as conn:
            for name in metrics:
                rows = conn.execute(
                    "select value from public.monitoring_metrics where metric = %s and value is not null "
                    "order by computed_at desc limit %s",
                    (name, limit),
                ).fetchall()
                out[name] = [r[0] for r in reversed(rows)]
        return out
