"""Phase 2: raw PakWheels CSV -> clean train pool, frozen golden test set, quarantine, report.

Run from the repo root:  uv run python training/prepare_data.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from carprice.cleaning import clean
from carprice.split import GOLDEN_FRACTION, SPLIT_SEED, golden_mask

REPO = Path(__file__).resolve().parents[1]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--raw", type=Path, default=REPO / "datasets" / "pakwheels_pakistan_automobile_dataset.csv"
    )
    parser.add_argument("--out", type=Path, default=REPO / "data")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    raw = pd.read_csv(args.raw)
    result = clean(raw)
    is_golden = golden_mask(result.clean["listing_group"])
    train_pool = result.clean[~is_golden].reset_index(drop=True)
    golden = result.clean[is_golden].reset_index(drop=True)

    train_pool.to_parquet(args.out / "train_pool.parquet", index=False)
    golden.to_parquet(args.out / "golden_test.parquet", index=False)
    result.quarantine.to_parquet(args.out / "quarantine.parquet", index=False)

    report = {
        "raw_file": args.raw.name,
        "raw_sha256": file_sha256(args.raw),
        **result.report,
        "split": {
            "seed": SPLIT_SEED,
            "golden_fraction_target": GOLDEN_FRACTION,
            "train_pool_rows": int(len(train_pool)),
            "golden_rows": int(len(golden)),
            "golden_fraction_actual": round(len(golden) / len(result.clean), 4),
            "group_overlap": int(
                len(set(train_pool["listing_group"]) & set(golden["listing_group"]))
            ),
            "median_price_train_pool": float(train_pool["price"].median()),
            "median_price_golden": float(golden["price"].median()),
        },
        "golden_sha256": hashlib.sha256(
            pd.util.hash_pandas_object(golden, index=False).values.tobytes()
        ).hexdigest(),
    }
    (args.out / "cleaning_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
