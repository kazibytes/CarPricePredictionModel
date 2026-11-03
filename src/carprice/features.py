"""Feature construction shared by training and inference.

Input is a frame with the clean-data columns (see docs/data_contract.md) minus `price`.
Only fields a user can supply in the web/mobile form are used; title-derived fields are
produced by `carprice.cleaning.parse_title` at request time.

Feature sets (select with `version`):
  1 - the original columns (kept so saved v1 models stay reproducible).
  2 - adds title-token flags, displacement parsed from the title, an EV flag (engine size is
      meaningless for EVs), and filler-mileage / classic flags.
  3 - the v2 columns with ages measured from the 2026 market snapshot (the October 2026
      scrape). v1 and v2 keep their 2024 reference so models saved with them stay reproducible.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

# Market snapshot year of the training data. Ages are relative to it so that features do not
# drift with the calendar; revisit when fresh scrapes from a later year are added.
REFERENCE_YEAR = 2024  # feature sets 1 and 2
REFERENCE_YEAR_V3 = 2026  # feature set 3 (October 2026 scrape)


def reference_year(version: int) -> int:
    return REFERENCE_YEAR_V3 if version >= 3 else REFERENCE_YEAR


TITLE_VOCAB_PATH = Path(__file__).parent / "data" / "title_tokens.json"

CATEGORICAL = [
    "make",
    "model_name",
    "make_model",
    "variant",
    "fuel_type",
    "transmission",
    "assembly",
    "city",
    "registered_in",
    "color_group",
]
NUMERIC = ["model_year", "age", "mileage", "km_per_year", "engine_capacity", "is_registered"]
FEATURES = CATEGORICAL + NUMERIC

NUMERIC_V2_EXTRA = [
    "title_displacement",
    "engine_vs_title",
    "is_ev",
    "mileage_round",
    "is_classic",
]

MISSING = "(none)"

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.\-]*")
_DISPLACEMENT_RE = re.compile(r"(?<![\d.])([0-9]\.[0-9])(?![\d.])")
_EV_RE = re.compile(
    r"\b(?:ev|electric|e-tron|taycan|ix|i3|i4|i5|i7|ix3|eqs|eqe|eqc|leaf|dolphin|atto|seal|"
    r"gigi|aria|id\.\d|bz4x|ioniq 5|ioniq 6|e-?golf|model [3sxy])\b",
    re.IGNORECASE,
)
_EV_MAKES = {"Tesla", "ORA", "GUGO", "Rinco"}


def tokenize_variant(variant: str) -> list[str]:
    return _TOKEN_RE.findall(str(variant).lower())


@lru_cache(maxsize=1)
def title_vocab() -> tuple[str, ...]:
    return tuple(json.loads(TITLE_VOCAB_PATH.read_text()))


def token_column(token: str) -> str:
    return "tok_" + re.sub(r"[^a-z0-9]+", "_", token)


@lru_cache(maxsize=1)
def token_columns() -> list[str]:
    return [token_column(t) for t in title_vocab()]


def feature_names(version: int = 1) -> list[str]:
    if version == 1:
        return list(FEATURES)
    return CATEGORICAL + NUMERIC + NUMERIC_V2_EXTRA + token_columns()


def build_features(df: pd.DataFrame, version: int = 1) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    out["make"] = df["make"].astype(str)
    out["model_name"] = df["model_name"].astype(str)
    out["make_model"] = out["make"] + " " + out["model_name"]
    out["variant"] = df["variant"].fillna("").astype(str).str.strip().replace("", MISSING)
    for col in ("fuel_type", "transmission", "assembly", "city", "color_group"):
        out[col] = df[col].astype(str)
    out["registered_in"] = (
        df["registered_in"].astype(object).where(df["registered_in"].notna(), MISSING)
    )
    out["registered_in"] = out["registered_in"].astype(str)

    year = df["model_year"].astype("float64")
    out["model_year"] = year
    out["age"] = (reference_year(version) - year).clip(lower=0)
    out["mileage"] = df["mileage"].astype("float64")
    out["km_per_year"] = out["mileage"] / out["age"].clip(lower=1)
    out["engine_capacity"] = df["engine_capacity"].astype("float64")  # NaN allowed
    out["is_registered"] = df["is_registered"].astype("float64")

    if version >= 2:
        variant_text = df["variant"].fillna("").astype(str)
        full_text = df["make"].astype(str) + " " + df["model_name"].astype(str) + " " + variant_text

        displacement = (
            variant_text.str.extract(_DISPLACEMENT_RE)[0].astype("float64") * 1000
        ).where(lambda s: s.between(600, 8000))
        out["title_displacement"] = displacement
        out["is_ev"] = (full_text.str.contains(_EV_RE) | df["make"].isin(_EV_MAKES)).astype(
            "float64"
        )
        # engine size is not a meaningful number for EVs (listings carry placeholders)
        out.loc[out["is_ev"] == 1, "engine_capacity"] = np.nan
        out["engine_vs_title"] = out["engine_capacity"] / displacement
        out["mileage_round"] = ((out["mileage"] > 0) & (out["mileage"] % 5000 == 0)).astype(
            "float64"
        )
        out["is_classic"] = (year < 1990).astype("float64")

        vocab = title_vocab()
        token_sets = [set(tokenize_variant(v)) for v in variant_text]
        flags = np.array([[t in found for t in vocab] for found in token_sets], dtype="float64")
        flags = flags.reshape(len(token_sets), len(vocab))
        out = pd.concat(
            [out, pd.DataFrame(flags, columns=token_columns(), index=out.index)], axis=1
        )

    return out[feature_names(version)].replace([np.inf, -np.inf], np.nan)
