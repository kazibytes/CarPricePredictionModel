"""`Store` backed by Supabase's Postgres (tables from supabase/migrations/).

Talks to the database directly with psycopg instead of through the REST API: one round trip per
call, real constraint errors, and no service-role key in the API process. The API connects as the
least-privileged `carprice_api` role (insert/select only, see 20261022120100_roles_and_rls.sql).

For Supabase use the *pooler* connection string (port 6543, "transaction" mode): it is reachable
over IPv4, which the direct connection is not. Transaction pooling forbids server-side prepared
statements, hence `prepare_threshold=None`.
"""

from __future__ import annotations

from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from service.store import DuplicateFeedback

_FEEDBACK_REQUEST_UNIQUE = "feedback_request_id_key"


class SupabaseStore:
    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 5, timeout: float = 5.0):
        self._pool = ConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            kwargs={"autocommit": True, "prepare_threshold": None},
            check=ConnectionPool.check_connection,  # drop connections the pooler closed while idle
            open=False,
        )
        self._pool.open(wait=False)

    def close(self) -> None:
        self._pool.close()

    def log_prediction(self, record: dict) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                """
                insert into public.raw_requests
                    (request_id, client_id, features, predicted_price, price_low, price_high,
                     model_version, created_at, latency_ms)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (request_id) do nothing
                """,
                (
                    record["request_id"],
                    record.get("client_id"),
                    Jsonb(record["features"]),
                    record["predicted_price"],
                    record["price_low"],
                    record["price_high"],
                    record["model_version"],
                    datetime.fromisoformat(record["created_at"]),
                    record.get("latency_ms"),
                ),
            )

    def get_prediction(self, request_id: str) -> dict | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                select request_id, client_id, features, predicted_price, price_low, price_high,
                       model_version, created_at
                from public.raw_requests where request_id = %s
                """,
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        keys = (
            "request_id",
            "client_id",
            "features",
            "predicted_price",
            "price_low",
            "price_high",
            "model_version",
            "created_at",
        )
        record = dict(zip(keys, row, strict=True))
        record["created_at"] = record["created_at"].isoformat(timespec="seconds")
        return record

    def add_feedback(self, record: dict) -> None:
        try:
            with self._pool.connection() as conn:
                conn.execute(
                    """
                    insert into public.feedback
                        (feedback_id, request_id, client_id, label_type, price_pkr, notes,
                         model_version, predicted_price, ratio_to_prediction, status, created_at)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        record["feedback_id"],
                        record["request_id"],
                        record.get("client_id"),
                        record["label_type"],
                        record["price_pkr"],
                        record.get("notes"),
                        record["model_version"],
                        record["predicted_price"],
                        record["ratio_to_prediction"],
                        record.get("status", "pending"),
                        datetime.fromisoformat(record["created_at"]),
                    ),
                )
        except psycopg.errors.UniqueViolation as exc:
            if exc.diag.constraint_name == _FEEDBACK_REQUEST_UNIQUE:
                raise DuplicateFeedback(record["request_id"]) from None
            raise

    def stats(self) -> dict:
        with self._pool.connection() as conn:
            predictions = conn.execute("select count(*) from public.raw_requests").fetchone()[0]
            by_type = dict(
                conn.execute(
                    "select label_type, count(*) from public.feedback group by label_type"
                ).fetchall()
            )
        return {
            "predictions": predictions,
            "feedback": sum(by_type.values()),
            "feedback_by_label_type": by_type,
        }
