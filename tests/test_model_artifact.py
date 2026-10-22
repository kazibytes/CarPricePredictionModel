"""Gate checks on the packaged model. Skipped when the (git-ignored) artifact or data is absent."""

from pathlib import Path

import pandas as pd
import pytest

from carprice.predictor import PricePredictor
from carprice.sanity import run_all

REPO = Path(__file__).resolve().parents[1]
MODEL = REPO / "artifacts" / "models" / "v1.0.0" / "model.json.gz"
TRAIN = REPO / "data" / "train_pool.parquet"

pytestmark = pytest.mark.skipif(not MODEL.exists(), reason="no trained model artifact")


@pytest.fixture(scope="module")
def predictor() -> PricePredictor:
    return PricePredictor.load(MODEL)


def test_all_sanity_checks_pass(predictor):
    try:
        reference = pd.read_parquet(TRAIN) if TRAIN.exists() else None
    except ImportError:  # pyarrow lives in the `train` group
        reference = None
    failed = [str(c) for c in run_all(predictor, reference) if not c.passed]
    assert not failed, "\n".join(failed)


def test_metadata_is_complete(predictor):
    for key in ("version", "git_sha", "raw_sha256", "golden_sha256", "feature_version", "metrics"):
        assert key in predictor.metadata
