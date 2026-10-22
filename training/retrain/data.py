"""S1/S3: collect listing batches, build the cleaned train pool and the golden set, snapshot them.

New listings arrive as CSV files with the *same columns as the original PakWheels export*, dropped into
`s3://<bucket>/datasets/listings/` (or a local directory for dry runs). The scraper that produces them
is deliberately not part of this repo; check PakWheels' terms of use before running one.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pandas as pd

from carprice.cleaning import RAW_COLUMNS, CleanResult, clean
from carprice.split import golden_mask

LISTINGS_PREFIX = "datasets/listings/"


@dataclass(frozen=True)
class BatchFile:
    key: str  # S3 key or file name: identifies the batch in reports
    path: Path
    sha256: str
    rows: int


class BatchSource(Protocol):
    def fetch_all(self, dest: Path) -> list[BatchFile]: ...


def _describe(key: str, path: Path) -> BatchFile:
    data = path.read_bytes()
    rows = len(pd.read_csv(io.BytesIO(data)))
    return BatchFile(key=key, path=path, sha256=hashlib.sha256(data).hexdigest(), rows=rows)


class LocalBatchSource:
    def __init__(self, directory: Path | str):
        self.directory = Path(directory)

    def fetch_all(self, dest: Path) -> list[BatchFile]:
        files = sorted(self.directory.glob("*.csv")) if self.directory.exists() else []
        return [_describe(p.name, p) for p in files]


class S3BatchSource:
    def __init__(self, s3, bucket: str, prefix: str = LISTINGS_PREFIX):
        self.s3, self.bucket, self.prefix = s3, bucket, prefix

    def fetch_all(self, dest: Path) -> list[BatchFile]:
        dest.mkdir(parents=True, exist_ok=True)
        keys = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self.prefix
        ):
            keys += [o["Key"] for o in page.get("Contents", []) if o["Key"].endswith(".csv")]
        files = []
        for key in sorted(keys):
            local = dest / Path(key).name
            self.s3.download_file(self.bucket, key, str(local))
            files.append(_describe(key, local))
        return files


def new_batches(batches: list[BatchFile], champion_metadata: dict) -> list[BatchFile]:
    """Batches the champion was not trained on (matched by content hash, not by name)."""
    seen = {b["sha256"] for b in champion_metadata.get("data", {}).get("batches", [])}
    return [b for b in batches if b.sha256 not in seen]


def assemble_raw(base: pd.DataFrame, batches: list[BatchFile]) -> tuple[pd.DataFrame, list, list]:
    """Base export + every readable batch. Unreadable or wrong-shaped batches are reported, not fatal."""
    frames, used, rejected = [base], [], []
    for batch in batches:
        try:
            frame = pd.read_csv(batch.path)
        except Exception as exc:  # noqa: BLE001
            rejected.append({"key": batch.key, "reason": f"unreadable: {exc}"})
            continue
        missing = [c for c in RAW_COLUMNS if c not in frame.columns]
        if missing:
            rejected.append({"key": batch.key, "reason": f"missing columns {missing}"})
            continue
        if frame.empty:
            rejected.append({"key": batch.key, "reason": "no rows"})
            continue
        frames.append(frame[[*RAW_COLUMNS, *[c for c in frame.columns if c not in RAW_COLUMNS]]])
        used.append(batch)
    return pd.concat(frames, ignore_index=True), used, rejected


def clean_and_split(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, CleanResult]:
    """Same cleaning and the same hash-based golden membership as `training/prepare_data.py`."""
    result = clean(raw)
    is_golden = golden_mask(result.clean["listing_group"])
    return (
        result.clean[~is_golden].reset_index(drop=True),
        result.clean[is_golden].reset_index(drop=True),
        result,
    )


def frame_hash(df: pd.DataFrame) -> str:
    """Content hash independent of file format or row order."""
    row_hashes = pd.util.hash_pandas_object(df.reset_index(drop=True), index=False)
    return hashlib.sha256(row_hashes.sort_values().to_numpy().tobytes()).hexdigest()


def write_snapshot(train: pd.DataFrame, golden: pd.DataFrame, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    train.to_parquet(out_dir / "train_pool.parquet", index=False)
    golden.to_parquet(out_dir / "golden_test.parquet", index=False)
    return {"train_sha256": frame_hash(train), "golden_sha256": frame_hash(golden)}
