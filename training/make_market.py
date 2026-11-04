"""Build the market facts the API shows (year trends, similar-listing statistics, Insights).

uv run python training/make_market.py                       # data/2026 -> service/data/market.json

Reads the cleaned listings (train pool + golden set; run training/prepare_data.py first) and writes
aggregates only. The output is committed with the service: rerun this whenever the data changes
(together with `DATA_PERIOD` in web/src/lib/data.ts) and review `git diff --stat` before pushing.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from carprice.market import build_market

REPO = Path(__file__).resolve().parents[1]
COLUMNS = ["make", "model_name", "model_year", "price", "mileage", "transmission", "city"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=REPO / "data" / "2026")
    parser.add_argument("--out", type=Path, default=REPO / "service" / "data" / "market.json")
    parser.add_argument("--period", default="September–October 2026")
    args = parser.parse_args()

    listings = pd.concat(
        [
            pd.read_parquet(args.data / "train_pool.parquet", columns=COLUMNS),
            pd.read_parquet(args.data / "golden_test.parquet", columns=COLUMNS),
        ],
        ignore_index=True,
    )
    report = json.loads((args.data / "cleaning_report.json").read_text())
    market = build_market(
        listings,
        {
            "period": args.period,
            "raw_sha256": report["raw_sha256"],
            "built": datetime.now(UTC).date().isoformat(),
        },
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(market, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    size_kb = args.out.stat().st_size / 1024
    print(
        f"{market['source']['listings']:,} listings -> {len(market['models']):,} models, "
        f"{len(market['insights']['cells']):,} insight cells, {size_kb:.0f} kB: {args.out}"
    )


if __name__ == "__main__":
    main()
