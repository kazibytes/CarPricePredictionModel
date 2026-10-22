"""The reference data for drift: what the champion was trained on."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from carprice.monitoring import Profile
from carprice.predictor import PricePredictor
from retrain.data import clean_and_split


def load_reference_frame(
    champion: PricePredictor,
    base_csv: Path,
    s3=None,
    bucket: str | None = None,
    cache_dir: Path | None = None,
) -> tuple[pd.DataFrame, str]:
    """The champion's train pool: the promoted run's S3 snapshot when there is one (models trained by
    the pipeline record its hash), otherwise rebuilt from the base export (how v1.0.0 was made).
    Returns (frame, where it came from)."""
    sha = champion.metadata.get("data", {}).get("train_sha256")
    if sha and s3 is not None and bucket:
        key = f"datasets/snapshots/{sha}/train_pool.parquet"
        local = (cache_dir or Path(".")) / f"{sha}.parquet"
        try:
            local.parent.mkdir(parents=True, exist_ok=True)
            s3.download_file(bucket, key, str(local))
            return pd.read_parquet(local), f"s3://{bucket}/{key}"
        except Exception:  # noqa: BLE001 - fall back to the base export
            pass
    train, _golden, _ = clean_and_split(pd.read_csv(base_csv))
    return train, f"rebuilt from {Path(base_csv).name}"


def build_profile(champion: PricePredictor, reference: pd.DataFrame) -> Profile:
    return Profile.build(reference, champion.predict(reference)["price_mid"])
