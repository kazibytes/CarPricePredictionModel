"""Cleaning and validation of PakWheels listing data.

`clean()` is deterministic and idempotent: the same raw frame always yields the same
clean frame, and every rejected row lands in `quarantine` with a reason code instead of
being silently dropped. The same function is reused by the retraining pipeline (stage S2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

RAW_COLUMNS = [
    "title",
    "price",
    "city",
    "model",
    "mileage",
    "fuel_type",
    "transmission",
    "registered",
    "color",
    "assembly",
    "engine_capacity",
    "post_date",
]

# Columns in the raw CSV that are derived from the label or from other columns. They are
# never used as features (price_category/mileage_category are tertiles of price/mileage,
# vehicle_age is post year minus model year, post_day_of_week is noise).
DROPPED_RAW_COLUMNS = ["price_category", "mileage_category", "vehicle_age", "post_day_of_week"]

CLEAN_COLUMNS = [
    "source_row",
    "title",
    "make",
    "model_name",
    "variant",
    "model_year",
    "mileage",
    "engine_capacity",
    "fuel_type",
    "transmission",
    "assembly",
    "city",
    "is_registered",
    "registered_in",
    "color",
    "color_group",
    "post_date",
    "listing_group",
    "price",
]

# Heuristic title parsing. Titles look like "<make> <model> [variant...] <year>".
MULTI_WORD_MAKES = ("Mercedes Benz", "Land Rover", "Alfa Romeo", "Aston Martin", "Rolls Royce")
PREFIX_REWRITE = {"Range Rover": ("Land Rover", "Range Rover")}
TWO_WORD_MODELS = {
    "Land Cruiser",
    "Wagon R",
    "Town Ace",
    "Crown Victoria",
    "Mark X",
    "Mark II",
    "Hiace Regius",
    "N Wgn",
    "N Box",
    "N One",
    "N Van",
}
_TITLE_YEAR_RE = re.compile(r"\s*(\d{4})\s*$")

# Order matters: the first keyword found in the colour name wins.
COLOR_GROUPS = [
    ("white", "white"),
    ("silver", "silver"),
    ("black", "black"),
    ("grey", "grey"),
    ("gray", "grey"),
    ("graphite", "grey"),
    ("gun", "grey"),
    ("blue", "blue"),
    ("navy", "blue"),
    ("turquoise", "blue"),
    ("red", "red"),
    ("maroon", "red"),
    ("burgundy", "red"),
    ("green", "green"),
    ("gold", "gold_beige_brown"),
    ("beige", "gold_beige_brown"),
    ("brown", "gold_beige_brown"),
    ("bronze", "gold_beige_brown"),
    ("champagne", "gold_beige_brown"),
]
UNKNOWN_COLORS = {"", "unlisted", "not available"}


@dataclass(frozen=True)
class CleaningConfig:
    min_year: int = 1950
    max_year_ahead: int = 1  # model year may be at most post year + this
    min_price: float = 100_000
    max_price: float = 500_000_000
    max_mileage: int = 999_998  # 999999/1000000 are the site's "max" placeholder
    placeholder_mileage_max: int = 10  # mileage <= this on a car older than the next field is junk
    placeholder_min_age: int = 2
    max_km_per_year: float = 60_000
    min_engine_cc: int = 500  # below this the value is a placeholder (e.g. EVs listed as 100)
    max_engine_cc: int = 8_500
    # Asymmetric: absurdly cheap asks are almost always bad data (down payments, EMI amounts),
    # while expensive outliers are often real (rare trims, luxury cars in thin groups).
    outlier_z_low: float = 4.5
    outlier_z_high: float = 8.0
    outlier_mad_floor: float = 0.12  # in log-price units, stops tiny groups flagging everything
    outlier_min_group: int = 8
    reference_year_fallback: int = 2024
    # Engine size more than this factor above/below the make+model median is a typo (e.g. 6600
    # for a 660 cc kei car) and is set to missing. Needs a peer group of at least this size.
    engine_typo_factor: float = 3.5
    engine_typo_min_group: int = 15


@dataclass
class CleanResult:
    clean: pd.DataFrame
    quarantine: pd.DataFrame
    report: dict


_KEYPAD_MILEAGES = {"123123", "789456", "147258", "159753", "456456"}


def is_fake_mileage(mileage: int) -> bool:
    """Typed-in filler: 12345, 123456, 66666, 789456 ... (5+ digits)."""
    digits = str(int(mileage))
    if len(digits) < 5:
        return False
    return (
        len(set(digits)) == 1
        or digits in "01234567890"
        or digits in "9876543210"
        or digits in _KEYPAD_MILEAGES
    )


def parse_title(title: str) -> tuple[str, str, str, int | None]:
    """Split a listing title into (make, model_name, variant, title_year)."""
    title = " ".join(str(title).split())
    match = _TITLE_YEAR_RE.search(title)
    year = int(match.group(1)) if match else None
    body = title[: match.start()].strip() if match else title

    make = model_name = None
    rest = body
    for prefix, (rewritten_make, rewritten_model) in PREFIX_REWRITE.items():
        if body.startswith(prefix):
            make, model_name, rest = rewritten_make, rewritten_model, body[len(prefix) :].strip()
            break
    if make is None:
        for multi in MULTI_WORD_MAKES:
            if body.startswith(multi):
                make, rest = multi, body[len(multi) :].strip()
                break
    if make is None:
        head, _, rest = body.partition(" ")
        make = head or "Unknown"

    if model_name is None:
        tokens = rest.split()
        two_word = len(tokens) >= 2 and (
            f"{tokens[0]} {tokens[1]}" in TWO_WORD_MODELS or tokens[1] in {"Class", "Series"}
        )
        if two_word:
            model_name, rest = f"{tokens[0]} {tokens[1]}", " ".join(tokens[2:])
        elif tokens:
            model_name, rest = tokens[0], " ".join(tokens[1:])
        else:
            model_name = "Unknown"
    return make, model_name, rest.strip(), year


def color_group(color: str) -> str:
    name = str(color).strip().lower()
    if name in UNKNOWN_COLORS:
        return "unknown"
    for keyword, group in COLOR_GROUPS:
        if keyword in name:
            return group
    return "other"


def standardize(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename, parse and normalise raw columns. Applies no filtering."""
    missing = [c for c in RAW_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"raw data is missing columns: {missing}")

    df = raw[RAW_COLUMNS].copy()
    df.insert(0, "source_row", np.arange(len(df)))

    parsed = {t: parse_title(t) for t in df["title"].unique()}
    df["make"] = df["title"].map(lambda t: parsed[t][0])
    df["model_name"] = df["title"].map(lambda t: parsed[t][1])
    df["variant"] = df["title"].map(lambda t: parsed[t][2])
    df["title_year"] = df["title"].map(lambda t: parsed[t][3]).astype("Int64")

    # The site's `model` column bottoms out at 1990, so classics carry a filler year there;
    # the year in the title is the real one. For 1990+ cars the two must agree.
    df["model_col_year"] = df["model"]
    df["model_year"] = df["title_year"].where(df["title_year"] < 1990, df["model"]).astype("Int64")

    df["post_date"] = pd.to_datetime(df["post_date"], format="%m/%d/%Y", errors="coerce")

    # Newer scrapes write "Not Available" instead of a number (mostly electric cars): missing.
    df["engine_capacity"] = (
        pd.to_numeric(df["engine_capacity"], errors="coerce").round().astype("Int64")
    )

    for col in ("city", "registered", "color"):
        df[col] = df[col].astype(str).str.strip()
    df["city"] = df["city"].str.title()

    df["is_registered"] = ~df["registered"].str.lower().isin({"un-registered", "unregistered"})
    df["registered_in"] = df["registered"].str.title().where(df["is_registered"], None)

    df["fuel_type"] = df["fuel_type"].astype(str).str.strip().replace({"Not Available": "Unknown"})
    # "Not Available" is ~40% of rows and is overwhelmingly Mehran/Cultus/Bolan-type cars:
    # the site only records "Automatic" explicitly, so everything else is manual.
    df["transmission"] = (
        df["transmission"].astype(str).str.strip().replace({"Not Available": "Manual"})
    )
    df["assembly"] = df["assembly"].astype(str).str.strip()
    df["color_group"] = df["color"].map(color_group)

    # Same car, re-posted or price-edited. Mileage is part of the key; engine uses the raw value.
    df["_dedup_key"] = (
        df["title"].astype(str)
        + "|"
        + df["city"]
        + "|"
        + df["mileage"].astype(str)
        + "|"
        + df["engine_capacity"].astype(str)
        + "|"
        + df["color"]
    )
    # Coarser identity (no mileage) used to keep near-duplicates on the same side of a split.
    df["listing_group"] = (
        df["title"].astype(str)
        + "|"
        + df["city"]
        + "|"
        + df["color"]
        + "|"
        + df["engine_capacity"].astype(str)
    )
    return df.drop(columns=["model"])


def hard_rule_reasons(df: pd.DataFrame, cfg: CleaningConfig) -> pd.Series:
    """Semicolon-joined reason codes per row; empty string means the row passed."""
    post_year = df["post_date"].dt.year.fillna(cfg.reference_year_fallback)
    age = (post_year - df["model_year"]).astype("float64")
    km_per_year = df["mileage"] / age.clip(lower=1)

    masks = {
        "bad_post_date": df["post_date"].isna(),
        "no_title_year": df["title_year"].isna(),
        "year_conflict": (df["title_year"] >= 1990) & (df["title_year"] != df["model_col_year"]),
        "year_out_of_range": (df["model_year"] < cfg.min_year) | (age < -cfg.max_year_ahead),
        "price_out_of_range": ~df["price"].between(cfg.min_price, cfg.max_price),
        "mileage_placeholder": (df["mileage"] > cfg.max_mileage)
        | ((df["mileage"] <= cfg.placeholder_mileage_max) & (age >= cfg.placeholder_min_age)),
        "fake_mileage": df["mileage"].map(is_fake_mileage),
        "implausible_km_per_year": km_per_year > cfg.max_km_per_year,
        "engine_too_large": df["engine_capacity"] > cfg.max_engine_cc,
    }

    reasons = np.full(len(df), "", dtype=object)
    for name, mask in masks.items():
        hit = mask.fillna(False).to_numpy(dtype=bool)
        reasons[hit] = np.where(reasons[hit] == "", name, reasons[hit] + ";" + name)
    return pd.Series(reasons, index=df.index)


def price_outlier_z(df: pd.DataFrame, cfg: CleaningConfig) -> pd.Series:
    """Robust z-score of log(price) against the finest peer group with enough listings.

    Peer groups, finest first: (make, model, year) -> (make, model, 3-year bucket) ->
    (make, model). Rows whose group is too small get NaN (not evaluated).
    """
    logp = np.log(df["price"].astype("float64"))
    bucket = (df["model_year"] // 3).astype("Int64")
    levels = [
        [df["make"], df["model_name"], df["model_year"]],
        [df["make"], df["model_name"], bucket],
        [df["make"], df["model_name"]],
    ]
    z = pd.Series(np.nan, index=df.index)
    for keys in levels:
        grouped = logp.groupby(keys)
        size = grouped.transform("size")
        median = grouped.transform("median")
        mad = (logp - median).abs().groupby(keys).transform("median")
        scale = np.maximum(mad, cfg.outlier_mad_floor) / 0.6745
        level_z = (logp - median) / scale
        use = z.isna() & (size >= cfg.outlier_min_group)
        z[use] = level_z[use]
    return z


def clean(raw: pd.DataFrame, cfg: CleaningConfig | None = None) -> CleanResult:
    cfg = cfg or CleaningConfig()
    df = standardize(raw)
    report: dict = {"rows_in": int(len(df)), "quarantine_reasons": {}}

    # 1. hard rules
    reasons = hard_rule_reasons(df, cfg)
    failed = reasons != ""
    for code in sorted({c for r in reasons[failed] for c in r.split(";")}):
        report["quarantine_reasons"][code] = int(reasons.str.contains(code, regex=False).sum())
    quarantine_parts = [df[failed].assign(quarantine_reason=reasons[failed])]
    df = df[~failed]

    # 2. re-posts: keep the latest listing of each (title, city, mileage, engine, colour)
    ordered = df.sort_values(["post_date", "source_row"])
    keep = ~ordered.duplicated("_dedup_key", keep="last")
    report["quarantine_reasons"]["duplicate_older_listing"] = int((~keep).sum())
    quarantine_parts.append(ordered[~keep].assign(quarantine_reason="duplicate_older_listing"))
    df = ordered[keep].sort_values("source_row")

    # 3. statistical price outliers, judged against deduplicated peers
    z = price_outlier_z(df, cfg)
    outlier = (z < -cfg.outlier_z_low) | (z > cfg.outlier_z_high)
    report["quarantine_reasons"]["price_outlier"] = int(outlier.sum())
    report["price_outlier_evaluated"] = int(z.notna().sum())
    quarantine_parts.append(
        df[outlier].assign(quarantine_reason="price_outlier", price_z=z[outlier])
    )
    df = df[~outlier]

    # 4. repairs that keep the row: placeholder engine sizes become missing
    bad_cc = df["engine_capacity"] < cfg.min_engine_cc
    report["engine_capacity_set_missing"] = int(bad_cc.sum())
    df = df.assign(engine_capacity=df["engine_capacity"].mask(bad_cc).astype("Int64"))

    group_median = df.groupby(["make", "model_name"])["engine_capacity"].transform("median")
    group_size = df.groupby(["make", "model_name"])["engine_capacity"].transform("count")
    ratio = df["engine_capacity"] / group_median
    typo = (group_size >= cfg.engine_typo_min_group) & (
        (ratio > cfg.engine_typo_factor) | (ratio < 1 / cfg.engine_typo_factor)
    )
    report["engine_capacity_typo_set_missing"] = int(typo.sum())
    df = df.assign(engine_capacity=df["engine_capacity"].mask(typo).astype("Int64"))

    clean_df = df[CLEAN_COLUMNS].reset_index(drop=True)
    drop_cols = ["_dedup_key", "model_col_year", "title_year"]
    quarantine = (
        pd.concat(quarantine_parts)
        .drop(columns=drop_cols)
        .sort_values("source_row")
        .reset_index(drop=True)
    )

    report["rows_clean"] = int(len(clean_df))
    report["rows_quarantined"] = int(len(quarantine))
    report["share_kept"] = round(len(clean_df) / report["rows_in"], 4)
    assert report["rows_clean"] + report["rows_quarantined"] == report["rows_in"]
    return CleanResult(clean=clean_df, quarantine=quarantine, report=report)
