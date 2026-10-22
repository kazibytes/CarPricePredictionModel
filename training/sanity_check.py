"""Run the behavioural gate on a saved model.

uv run python training/sanity_check.py [--model artifacts/models/v1.0.0/model.json.gz]
Exit code is non-zero when any check fails (used as a gate in the retraining pipeline).
"""

from __future__ import annotations

import argparse
import sys

from carprice.predictor import PricePredictor
from carprice.sanity import run_all
from common import ARTIFACTS, load_train_pool


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=str(ARTIFACTS / "models" / "v1.0.0" / "model.json.gz"))
    args = parser.parse_args()
    checks = run_all(PricePredictor.load(args.model), load_train_pool())
    for check in checks:
        print(check)
    return 0 if all(c.passed for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
