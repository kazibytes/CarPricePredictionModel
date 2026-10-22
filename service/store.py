"""Where prediction logs and feedback go.

`Store` is the seam for persistence: the API only talks to this protocol. Phase 5 adds a
Supabase implementation with the same methods; these two cover tests and local development.
"""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Protocol


class DuplicateFeedback(Exception):
    """A request_id may receive feedback only once."""


class Store(Protocol):
    def log_prediction(self, record: dict) -> None: ...
    def get_prediction(self, request_id: str) -> dict | None: ...
    def add_feedback(self, record: dict) -> None: ...
    def stats(self) -> dict: ...


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._predictions: dict[str, dict] = {}
        self._feedback: dict[str, dict] = {}

    def log_prediction(self, record: dict) -> None:
        with self._lock:
            self._predictions[record["request_id"]] = record

    def get_prediction(self, request_id: str) -> dict | None:
        with self._lock:
            return self._predictions.get(request_id)

    def add_feedback(self, record: dict) -> None:
        with self._lock:
            if record["request_id"] in self._feedback:
                raise DuplicateFeedback(record["request_id"])
            self._feedback[record["request_id"]] = record

    def stats(self) -> dict:
        with self._lock:
            by_type: dict[str, int] = defaultdict(int)
            for fb in self._feedback.values():
                by_type[fb["label_type"]] += 1
            return {
                "predictions": len(self._predictions),
                "feedback": len(self._feedback),
                "feedback_by_label_type": dict(by_type),
            }


class JsonlStore(MemoryStore):
    """MemoryStore that also appends every record to JSON-lines files and reloads them on start.

    Single-process only (no cross-process locking): fine for local development, not for
    several uvicorn workers.
    """

    def __init__(self, directory: Path) -> None:
        super().__init__()
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._pred_file = self._dir / "predictions.jsonl"
        self._fb_file = self._dir / "feedback.jsonl"
        for path, target, key in (
            (self._pred_file, self._predictions, "request_id"),
            (self._fb_file, self._feedback, "request_id"),
        ):
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        record = json.loads(line)
                        target[record[key]] = record

    @staticmethod
    def _append(path: Path, record: dict) -> None:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")

    def log_prediction(self, record: dict) -> None:
        super().log_prediction(record)
        with self._lock:
            self._append(self._pred_file, record)

    def add_feedback(self, record: dict) -> None:
        super().add_feedback(record)
        with self._lock:
            self._append(self._fb_file, record)


def make_store(kind: str, directory: Path, dsn: str | None = None) -> Store:
    if kind == "memory":
        return MemoryStore()
    if kind == "jsonl":
        return JsonlStore(directory)
    if kind in ("supabase", "postgres"):
        if not dsn:
            raise ValueError("STORE=supabase requires DATABASE_URL")
        from service.store_supabase import SupabaseStore  # imported lazily: needs psycopg

        return SupabaseStore(dsn)
    raise ValueError(f"unknown STORE '{kind}' (expected memory, jsonl or supabase)")
