"""Deterministic golden-test split.

Membership is decided by hashing the listing group, so it does not depend on row order or on
how much data exists: when new listings are appended later, every existing listing keeps its
side of the split and the golden set only grows. Whole groups (same car re-listed with a
different mileage/price) go to the same side, which prevents near-duplicate leakage.
"""

from __future__ import annotations

import hashlib

import pandas as pd

GOLDEN_FRACTION = 0.10
SPLIT_SEED = "carprice-golden-v1"


def _bucket(key: str, seed: str) -> int:
    digest = hashlib.sha256(f"{seed}|{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % 10_000


def golden_mask(
    groups: pd.Series, fraction: float = GOLDEN_FRACTION, seed: str = SPLIT_SEED
) -> pd.Series:
    """True for rows whose group belongs to the golden test set."""
    threshold = int(fraction * 10_000)
    in_golden = {g: _bucket(g, seed) < threshold for g in groups.unique()}
    return groups.map(in_golden).astype(bool)
