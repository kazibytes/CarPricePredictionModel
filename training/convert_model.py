"""One-time conversion of a format-1 (joblib/pickle) model file to format 2 (gzip JSON).

uv run --group train python training/convert_model.py artifacts/models/v1.0.0/model.joblib

Only run this on files you produced yourself: reading format 1 unpickles the file.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import joblib
import lightgbm as lgb

from carprice.encoding import Encoder
from carprice.predictor import PricePredictor


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("src", type=Path, help="old model.joblib")
    parser.add_argument("--dst", type=Path, help="default: model.json.gz next to src")
    args = parser.parse_args()

    state = joblib.load(args.src)
    assert state["format"] == 1, f"expected format 1, got {state['format']}"
    predictor = PricePredictor(
        encoder=Encoder.from_dict(state["encoder"]),
        boosters={k: lgb.Booster(model_str=s) for k, s in state["boosters"].items()},
        conformal_offset=state["conformal_offset"],
        metadata=state["metadata"],
    )
    dst = args.dst or args.src.with_name("model.json.gz")
    predictor.save(dst)
    digest = hashlib.sha256(dst.read_bytes()).hexdigest()
    dst.with_name("model.sha256").write_text(digest)
    print(f"wrote {dst} ({dst.stat().st_size / 1e6:.1f} MB) sha256={digest[:16]}...")


if __name__ == "__main__":
    main()
