"""Train the shippable model: point estimate + P10/P90 band, conformally calibrated.

uv run python -u training/train_final.py --version v1.0.0

Protocol
  * point model  : tuned LightGBM (Huber), params from artifacts/lightgbm_v1_params.json
  * band         : LightGBM quantile models at 0.1 / 0.9 on log(price)
  * calibration  : conformalized quantile regression. Out-of-fold P10/P90 predictions on the
                   train pool give conformity scores; their (1-a)(1+1/n) quantile is added to
                   both sides of the band so the nominal 80% band is honest.
  * golden set   : never trained on, never used for tuning/calibration; scored once at the end.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime

import lightgbm as lgb
import numpy as np
import pandas as pd

from carprice.encoding import Encoder
from carprice.metrics import segment_report, summarize
from carprice.predictor import PricePredictor
from common import ARTIFACTS, DATA, group_folds, load_golden, load_train_pool

LOW_Q, HIGH_Q = 0.1, 0.9
NOMINAL = HIGH_Q - LOW_Q


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def base_params(tuned: dict) -> dict:
    keep = (
        "learning_rate num_leaves min_child_samples feature_fraction bagging_fraction "
        "reg_lambda reg_alpha cat_smooth cat_l2 min_data_per_group max_cat_to_onehot max_bin "
        "extra_trees"
    ).split()
    return {k: tuned[k] for k in keep} | {"bagging_freq": 1, "seed": 42, "verbose": -1}


def quantile_oof(train: pd.DataFrame, y: np.ndarray, params: dict, q: float, version: int):
    """OOF log-price quantile predictions + mean early-stopped iteration count."""
    oof, iters = np.zeros(len(train)), []
    p = params | {"objective": "quantile", "alpha": q, "metric": "quantile"}
    for fit_idx, val_idx in group_folds(train):
        enc = Encoder(version).fit(train.iloc[fit_idx])
        x_fit, x_val = enc.transform(train.iloc[fit_idx]), enc.transform(train.iloc[val_idx])
        model = lgb.train(
            p,
            lgb.Dataset(x_fit, y[fit_idx]),
            num_boost_round=8000,
            valid_sets=[lgb.Dataset(x_val, y[val_idx])],
            callbacks=[lgb.early_stopping(150, verbose=False)],
        )
        oof[val_idx] = model.predict(x_val, num_iteration=model.best_iteration)
        iters.append(int(model.best_iteration))
    return oof, float(np.mean(iters))


def conformal_offset(y: np.ndarray, low: np.ndarray, high: np.ndarray) -> float:
    scores = np.maximum(low - y, y - high)
    n = len(y)
    level = min(1.0, (NOMINAL) * (1 + 1 / n))
    return float(np.quantile(scores, level, method="higher"))


def coverage_table(frame: pd.DataFrame, pred: pd.DataFrame) -> pd.DataFrame:
    df = frame.assign(
        low=pred["price_low"].to_numpy(), mid=pred["price_mid"].to_numpy(), high=pred["price_high"]
    )
    df["covered"] = (df["price"] >= df["low"]) & (df["price"] <= df["high"])
    df["rel_width"] = (df["high"] - df["low"]) / df["mid"]
    df["price_band"] = pd.cut(
        df["price"],
        [0, 1_000_000, 2_500_000, 5_000_000, 10_000_000, np.inf],
        labels=["<1M", "1-2.5M", "2.5-5M", "5-10M", ">10M"],
    )
    df["age_band"] = pd.cut(
        2024 - df["model_year"].astype("float64"),
        [-1, 1, 5, 10, 20, np.inf],
        labels=["0-1y", "2-5y", "6-10y", "11-20y", ">20y"],
    )
    top = df["make"].value_counts().loc[lambda s: s >= 100].index
    df["make_seg"] = df["make"].where(df["make"].isin(top), "(other makes)")
    rows = [
        {"dimension": "all", "segment": "all", "n": len(df)}
        | {"coverage": df["covered"].mean(), "median_rel_width": df["rel_width"].median()}
    ]
    for dim in ("make_seg", "price_band", "age_band"):
        for value, part in df.groupby(dim, observed=True):
            if len(part) >= 30:
                rows.append(
                    {"dimension": dim, "segment": str(value), "n": len(part)}
                    | {
                        "coverage": part["covered"].mean(),
                        "median_rel_width": part["rel_width"].median(),
                    }
                )
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="v1.0.0")
    parser.add_argument("--params-json", default=str(ARTIFACTS / "lightgbm_v1_params.json"))
    parser.add_argument("--mid-report", default=str(ARTIFACTS / "lightgbm_v1.json"))
    args = parser.parse_args()

    tuned = json.load(open(args.params_json))
    mid_report = json.load(open(args.mid_report))
    feature_version = tuned["features"]
    params = base_params(tuned)
    mid_params = params | {"objective": "huber", "alpha": tuned["huber_alpha"]}

    train, golden = load_train_pool(), load_golden()
    y = np.log(train["price"].astype(float)).to_numpy()

    print("OOF quantile models ...", flush=True)
    oof_low, it_low = quantile_oof(train, y, params, LOW_Q, feature_version)
    oof_high, it_high = quantile_oof(train, y, params, HIGH_Q, feature_version)
    offset = conformal_offset(y, oof_low, oof_high)
    raw_cov = float(np.mean((y >= oof_low) & (y <= oof_high)))
    cal_cov = float(np.mean((y >= oof_low - offset) & (y <= oof_high + offset)))
    print(f"OOF coverage raw={raw_cov:.3f} calibrated={cal_cov:.3f} offset={offset:+.4f}")

    print("final fit on full train pool ...", flush=True)
    encoder = Encoder(feature_version).fit(train)
    x_train = encoder.transform(train)
    boosters = {
        "mid": lgb.train(
            mid_params,
            lgb.Dataset(x_train, y),
            num_boost_round=int(mid_report["params"]["final_iterations"]),
        ),
        "low": lgb.train(
            params | {"objective": "quantile", "alpha": LOW_Q},
            lgb.Dataset(x_train, y),
            num_boost_round=round(it_low * 1.1),
        ),
        "high": lgb.train(
            params | {"objective": "quantile", "alpha": HIGH_Q},
            lgb.Dataset(x_train, y),
            num_boost_round=round(it_high * 1.1),
        ),
    }

    cleaning = json.loads((DATA / "cleaning_report.json").read_text())
    predictor = PricePredictor(
        encoder=encoder,
        boosters=boosters,
        conformal_offset=offset,
        metadata={
            "version": args.version,
            "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "git_sha": git_sha(),
            "feature_version": feature_version,
            "label": "PakWheels asking price, PKR",
            "n_train": len(train),
            "raw_sha256": cleaning["raw_sha256"],
            "golden_sha256": cleaning["golden_sha256"],
            "params": {"mid": mid_params, "quantile_iterations": [it_low, it_high]},
            "nominal_coverage": NOMINAL,
        },
    )

    pred = predictor.predict(golden)
    point = summarize(golden["price"], pred["price_mid"])
    covered = (golden["price"] >= pred["price_low"]) & (golden["price"] <= pred["price_high"])
    below = float((golden["price"] < pred["price_low"]).mean())
    above = float((golden["price"] > pred["price_high"]).mean())
    table = coverage_table(golden, pred)
    interval = {
        "nominal": NOMINAL,
        "oof_coverage_raw": raw_cov,
        "oof_coverage_calibrated": cal_cov,
        "golden_coverage": float(covered.mean()),
        "golden_below_low": below,
        "golden_above_high": above,
        "golden_median_rel_width": float(
            ((pred["price_high"] - pred["price_low"]) / pred["price_mid"]).median()
        ),
        "conformal_offset_log": offset,
    }
    print_block("point (golden)", point)
    print_block("interval", interval)
    print(table.round(3).to_string(index=False))

    out = ARTIFACTS / "models" / args.version
    out.mkdir(parents=True, exist_ok=True)
    predictor.metadata["metrics"] = {"golden_point": point, "interval": interval}
    predictor.save(out / "model.json.gz")
    (out / "metrics.json").write_text(json.dumps(predictor.metadata, indent=2, default=str))
    table.to_csv(out / "interval_coverage_by_segment.csv", index=False)
    segment_report(golden, pred["price_mid"]).to_csv(out / "point_by_segment.csv", index=False)
    digest = hashlib.sha256((out / "model.json.gz").read_bytes()).hexdigest()
    (out / "model.sha256").write_text(digest)
    print(f"saved {out / 'model.json.gz'}  sha256={digest[:16]}...")


def print_block(title: str, values: dict) -> None:
    print(f"--- {title}")
    for k, v in values.items():
        print(f"  {k}: {v:.4f}" if isinstance(v, float) else f"  {k}: {v}")


if __name__ == "__main__":
    main()
