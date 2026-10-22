"""Stage S5: may a freshly trained model replace the one in production?

The challenger and the champion are scored on the same golden set. Every check must pass; anything
unexpected means "no" (fail closed). The numbers are compared with a paired bootstrap, so a gain or
loss that is just noise on a few thousand listings does not decide the outcome.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from carprice.metrics import segment_report, summarize
from carprice.predictor import PricePredictor
from carprice.sanity import REFERENCE_SPECS, Check, _car, run_all


@dataclass(frozen=True)
class GateConfig:
    max_regression: float = (
        0.002  # upper 95% bound of (challenger - champion) MdAPE must stay below
    )
    require_improvement: bool = True  # and there must be *evidence* of a gain (see below)
    min_recent_rows: int = (
        300  # check listings newer than the champion's data when there are enough
    )
    segment_tolerance: float = 0.015  # no make / price band / age band may get this much worse
    segment_min_rows: int = 100
    coverage_band: tuple[float, float] = (0.76, 0.84)  # the nominal 80% range must stay honest
    max_model_mb: float = 60.0
    max_latency_ms: float = 250.0
    bootstrap: int = 1000
    seed: int = 0


@dataclass
class GateResult:
    passed: bool
    checks: list[Check]
    metrics: dict = field(default_factory=dict)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]


def _ape(pred: pd.Series, truth: pd.Series) -> np.ndarray:
    return (np.abs(pred - truth) / truth).to_numpy(dtype="float64")


def paired_bootstrap_delta(
    ape_new: np.ndarray, ape_old: np.ndarray, n: int = 1000, seed: int = 0
) -> tuple[float, float, float]:
    """(point, lo95, hi95) of median(ape_new) - median(ape_old), resampling listings in pairs."""
    point = float(np.median(ape_new) - np.median(ape_old))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(ape_new), size=(n, len(ape_new)))
    deltas = np.median(ape_new[idx], axis=1) - np.median(ape_old[idx], axis=1)
    return point, float(np.percentile(deltas, 2.5)), float(np.percentile(deltas, 97.5))


def segment_regressions(
    golden: pd.DataFrame, champion_pred: pd.Series, challenger_pred: pd.Series, cfg: GateConfig
) -> list[dict]:
    """Segments (by make, price band, age band) where the challenger's MdAPE is clearly worse."""
    old = segment_report(golden, champion_pred, min_rows=cfg.segment_min_rows)
    new = segment_report(golden, challenger_pred, min_rows=cfg.segment_min_rows)
    merged = old.merge(new, on=["dimension", "segment"], suffixes=("_old", "_new"))
    merged = merged[merged["n_old"] >= cfg.segment_min_rows]
    merged["delta"] = merged["mdape_new"] - merged["mdape_old"]
    bad = merged[merged["delta"] > cfg.segment_tolerance]
    return bad[["dimension", "segment", "n_old", "mdape_old", "mdape_new", "delta"]].to_dict(
        "records"
    )


def evaluate_gate(
    champion: PricePredictor,
    challenger: PricePredictor,
    golden: pd.DataFrame,
    reference: pd.DataFrame | None = None,
    recent_after: pd.Timestamp | None = None,
    model_size_mb: float | None = None,
    cfg: GateConfig | None = None,
    sanity: Callable[[PricePredictor, pd.DataFrame | None], list[Check]] = run_all,
) -> GateResult:
    cfg = cfg or GateConfig()
    checks: list[Check] = []
    truth = golden["price"].astype("float64")
    old, new = champion.predict(golden), challenger.predict(golden)
    ape_old, ape_new = _ape(old["price_mid"], truth), _ape(new["price_mid"], truth)

    point, lo, hi = paired_bootstrap_delta(ape_new, ape_old, cfg.bootstrap, cfg.seed)
    metrics = {
        "golden_rows": len(golden),
        "champion": summarize(truth, old["price_mid"]),
        "challenger": summarize(truth, new["price_mid"]),
        "delta_mdape": {"point": point, "ci95": [lo, hi]},
    }
    checks.append(
        Check(
            "not worse than the champion",
            hi <= cfg.max_regression,
            f"change in median error {point:+.4f} (95% CI {lo:+.4f}..{hi:+.4f}), allowed up to "
            f"+{cfg.max_regression:.4f}",
        )
    )
    recent_gain = False

    if recent_after is not None and "post_date" in golden:
        recent = (golden["post_date"] > recent_after).to_numpy()
        if recent.sum() >= cfg.min_recent_rows:
            r_point, r_lo, r_hi = paired_bootstrap_delta(
                ape_new[recent], ape_old[recent], cfg.bootstrap, cfg.seed
            )
            metrics["recent"] = {
                "rows": int(recent.sum()),
                "after": str(recent_after.date()),
                "delta_mdape": {"point": r_point, "ci95": [r_lo, r_hi]},
                "champion_mdape": float(np.median(ape_old[recent])),
                "challenger_mdape": float(np.median(ape_new[recent])),
            }
            recent_gain = r_hi < 0
            checks.append(
                Check(
                    "not worse on listings newer than the champion's data",
                    r_hi <= cfg.max_regression,
                    f"{int(recent.sum())} listings after {recent_after.date()}: "
                    f"change {r_point:+.4f} (CI {r_lo:+.4f}..{r_hi:+.4f})",
                )
            )

    overall_gain = hi < 0
    detail = f"change in median error {point:+.4f} (95% CI {lo:+.4f}..{hi:+.4f})"
    if overall_gain:
        detail += ": a clear gain"
    elif recent_gain:
        detail += ": no overall gain, but a clear gain on newer listings"
    elif cfg.require_improvement:
        detail += ": the gain, if any, is within noise, so there is no reason to switch models"
    else:
        detail += " (improvement not required)"
    checks.append(
        Check(
            "clearly better than the champion",
            overall_gain or recent_gain or not cfg.require_improvement,
            detail,
        )
    )

    worse = segment_regressions(golden, old["price_mid"], new["price_mid"], cfg)
    metrics["segment_regressions"] = worse
    checks.append(
        Check(
            "no segment gets clearly worse",
            not worse,
            "; ".join(f"{w['dimension']}={w['segment']} {w['delta']:+.3f}" for w in worse)
            or f"all segments within +{cfg.segment_tolerance:.3f}",
        )
    )

    inside = (truth >= new["price_low"]) & (truth <= new["price_high"])
    coverage = float(inside.mean())
    metrics["challenger_coverage"] = coverage
    checks.append(
        Check(
            "80% range is still honest",
            cfg.coverage_band[0] <= coverage <= cfg.coverage_band[1],
            f"coverage {coverage:.3f}, allowed {cfg.coverage_band[0]}..{cfg.coverage_band[1]}",
        )
    )

    sanity_checks = sanity(challenger, reference)
    failed = [c.name for c in sanity_checks if not c.passed]
    checks.append(
        Check(
            "behavioural sanity checks pass",
            not failed,
            f"failed: {', '.join(failed)}" if failed else f"{len(sanity_checks)} checks ok",
        )
    )

    probe = _car(REFERENCE_SPECS[0])
    challenger.predict_one(probe)  # warm-up
    timings = []
    for _ in range(15):
        start = time.perf_counter()
        challenger.predict_one(probe)
        timings.append((time.perf_counter() - start) * 1000)
    latency = float(np.median(timings))
    metrics["latency_ms"] = latency
    checks.append(
        Check(
            "prediction is fast enough",
            latency <= cfg.max_latency_ms,
            f"{latency:.0f} ms (limit {cfg.max_latency_ms:.0f})",
        )
    )
    if model_size_mb is not None:
        metrics["model_mb"] = model_size_mb
        checks.append(
            Check(
                "model file is small enough",
                model_size_mb <= cfg.max_model_mb,
                f"{model_size_mb:.1f} MB (limit {cfg.max_model_mb:.0f})",
            )
        )

    return GateResult(passed=all(c.passed for c in checks), checks=checks, metrics=metrics)
