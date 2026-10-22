"""Monitoring metrics: is the live service still seeing, predicting and being judged as expected?

Three kinds of signal, all computed from what the API already records:
  * input drift      - population stability index (PSI) of the cars users ask about, versus the
                       training data and versus the previous weeks of live traffic;
  * prediction drift - the same for the predicted prices, plus the share of cars the model does not
                       know;
  * feedback error   - how far users' prices are from our estimates (by kind of feedback).
Every metric carries a status (ok / warn / alert / insufficient / info). Only `alert` pages anyone.

Users do not ask about a random sample of listings, so some difference from the training data is
normal from day one. That is why the training comparison only informs and warns, and the
week-over-week comparison (traffic against its own recent past) is the one that alerts.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from carprice.encoding import RARE
from carprice.predictor import PricePredictor
from carprice.schema import CarInput, to_frame

OK, WARN, ALERT, INSUFFICIENT, INFO = "ok", "warn", "alert", "insufficient", "info"
SEVERITY = {OK: 0, INFO: 0, INSUFFICIENT: 0, WARN: 1, ALERT: 2}

NUMERIC_FEATURES = ["model_year", "mileage", "engine_capacity"]
CATEGORICAL_FEATURES = ["make", "fuel_type", "transmission", "assembly", "city", "is_registered"]
_EPS = 1e-4


@dataclass(frozen=True)
class Metric:
    name: str
    value: float | None
    status: str
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MonitorConfig:
    min_requests: int = 200  # a window with fewer requests is too small to judge drift
    min_feedback: int = 30
    psi_warn: float = 0.20  # week over week (conventional PSI cut-offs: 0.1 small, 0.25 large)
    psi_alert: float = 0.30
    # Against training: users' questions are not a sample of listings (they skew to newer, popular
    # cars), so this is reported and can warn, but never alerts unless a finite value is set.
    psi_train_warn: float = 0.25
    psi_train_alert: float = float("inf")
    unknown_warn: float = 0.15
    unknown_alert: float = 0.35
    latency_p95_warn_ms: float = 250.0
    latency_p95_alert_ms: float = 750.0
    mdape_warn: float = 0.20  # users' own estimates are noisy, so these are loose
    mdape_alert: float = 0.30
    bias_warn: tuple[float, float] = (0.90, 1.10)  # median (user price / our estimate)
    bias_alert: tuple[float, float] = (0.80, 1.25)
    sale_ratio_warn: tuple[float, float] = (
        0.80,
        1.05,
    )  # confirmed sales usually land a bit below ask
    sale_ratio_alert: tuple[float, float] = (0.70, 1.15)


def _grade(value: float, warn: float, alert: float) -> str:
    return ALERT if value >= alert else WARN if value >= warn else OK


def _grade_band(value: float, warn: tuple[float, float], alert: tuple[float, float]) -> str:
    if not alert[0] <= value <= alert[1]:
        return ALERT
    return OK if warn[0] <= value <= warn[1] else WARN


# ---- PSI ----------------------------------------------------------------------------------------


def psi(expected: np.ndarray, actual: np.ndarray) -> float:
    """Population stability index between two distributions over the same bins (proportions)."""
    e = np.clip(np.asarray(expected, dtype="float64"), _EPS, None)
    a = np.clip(np.asarray(actual, dtype="float64"), _EPS, None)
    e, a = e / e.sum(), a / a.sum()
    return float(np.sum((a - e) * np.log(a / e)))


@dataclass
class FeatureProfile:
    """Bins fixed from the reference data, with the reference proportions in them."""

    kind: str  # "numeric" | "categorical"
    edges: list[float] = field(default_factory=list)  # numeric: interior bin edges
    categories: list[str] = field(default_factory=list)  # categorical: kept categories
    expected: list[float] = field(
        default_factory=list
    )  # last bin = missing (numeric) / other+missing

    def counts(self, values: pd.Series) -> np.ndarray:
        if self.kind == "numeric":
            v = pd.to_numeric(values, errors="coerce")
            missing = v.isna().to_numpy()
            idx = np.searchsorted(self.edges, v.fillna(0).to_numpy(), side="left")
            out = np.bincount(idx[~missing], minlength=len(self.edges) + 1).astype("float64")
            return np.append(out, missing.sum())
        text = values.astype("string").fillna("(missing)")
        lookup = {c: i for i, c in enumerate(self.categories)}
        idx = text.map(lambda c: lookup.get(c, len(self.categories))).to_numpy(dtype=int)
        return np.bincount(idx, minlength=len(self.categories) + 1).astype("float64")

    def proportions(self, values: pd.Series) -> np.ndarray:
        counts = self.counts(values)
        return counts / max(counts.sum(), 1.0)

    def psi_against_reference(self, values: pd.Series) -> float:
        return psi(np.asarray(self.expected), self.proportions(values))


def make_feature_profile(values: pd.Series, numeric: bool, bins: int = 10) -> FeatureProfile:
    if numeric:
        v = pd.to_numeric(values, errors="coerce")
        edges = sorted(set(np.nanquantile(v.dropna(), np.linspace(0, 1, bins + 1)[1:-1]).tolist()))
        profile = FeatureProfile("numeric", edges=edges)
    else:
        shares = values.astype("string").fillna("(missing)").value_counts(normalize=True)
        kept = shares.cumsum().shift(fill_value=0) < 0.95  # top categories covering ~95%
        profile = FeatureProfile("categorical", categories=shares[kept].index.tolist()[:20])
    profile.expected = profile.proportions(values).tolist()
    return profile


@dataclass
class Profile:
    """What the model was trained on (and what it predicted for it): the reference for drift."""

    features: dict[str, FeatureProfile]
    prediction: FeatureProfile  # log predicted price
    prediction_median: float  # median predicted price (PKR) on the reference data
    n_rows: int

    @classmethod
    def build(cls, reference: pd.DataFrame, predicted_price: pd.Series) -> Profile:
        features = {f: make_feature_profile(reference[f], numeric=True) for f in NUMERIC_FEATURES}
        features |= {
            f: make_feature_profile(reference[f].astype("string"), numeric=False)
            for f in CATEGORICAL_FEATURES
        }
        return cls(
            features=features,
            prediction=make_feature_profile(np.log(predicted_price), numeric=True),
            prediction_median=float(predicted_price.median()),
            n_rows=len(reference),
        )


# ---- live data ----------------------------------------------------------------------------------


def live_frame(records: list[dict], predictor: PricePredictor) -> tuple[pd.DataFrame, int]:
    """Logged requests -> the clean-data schema of the profile. Returns (frame, skipped count)."""
    cars, kept, skipped = [], [], 0
    for record in records:
        try:
            cars.append(predictor.canonicalize(CarInput(**record["features"])))
            kept.append(record)
        except Exception:  # noqa: BLE001 - a malformed old record must not stop monitoring
            skipped += 1
    if not cars:
        return pd.DataFrame(), skipped
    frame = to_frame(cars)
    frame["is_registered"] = frame["is_registered"].astype(bool)
    frame["predicted_price"] = [float(r["predicted_price"]) for r in kept]
    frame["created_at"] = [pd.Timestamp(r["created_at"]) for r in kept]
    frame["latency_ms"] = [r.get("latency_ms") for r in kept]
    return frame, skipped


def unknown_rates(frame: pd.DataFrame, predictor: PricePredictor) -> tuple[float, float]:
    vocab = predictor.encoder.vocab
    known_makes = set(vocab["make"]) - {RARE}
    known_models = set(vocab["make_model"]) - {RARE}
    make_ok = frame["make"].isin(known_makes)
    model_ok = (frame["make"] + " " + frame["model_name"]).isin(known_models)
    return float((~make_ok).mean()), float((~model_ok).mean())


# ---- metrics ------------------------------------------------------------------------------------


def volume_metrics(frame: pd.DataFrame, days: float, cfg: MonitorConfig) -> list[Metric]:
    n = len(frame)
    out = [
        Metric("request_count", float(n), INFO, {"window_days": days}),
        Metric("requests_per_day", round(n / max(days, 1e-9), 2), INFO),
    ]
    lat = (
        pd.to_numeric(frame["latency_ms"], errors="coerce").dropna()
        if n
        else pd.Series(dtype=float)
    )
    if len(lat) >= 20:
        p50, p95 = float(lat.quantile(0.5)), float(lat.quantile(0.95))
        out += [
            Metric("latency_p50_ms", p50, INFO, {"n": len(lat)}),
            Metric(
                "latency_p95_ms",
                p95,
                _grade(p95, cfg.latency_p95_warn_ms, cfg.latency_p95_alert_ms),
                {"n": len(lat)},
            ),
        ]
    else:
        out.append(Metric("latency_p95_ms", None, INSUFFICIENT, {"n": len(lat)}))
    return out


def drift_metrics(
    profile: Profile,
    current: pd.DataFrame,
    baseline: pd.DataFrame | None,
    predictor: PricePredictor,
    cfg: MonitorConfig,
) -> list[Metric]:
    n = len(current)
    if n < cfg.min_requests:
        return [
            Metric(name, None, INSUFFICIENT, {"requests": n, "needed": cfg.min_requests})
            for name in (
                "input_drift_max_psi_vs_training",
                "input_drift_max_psi_week_over_week",
                "prediction_psi_vs_training",
                "prediction_median_shift",
                "unknown_make_rate",
                "unknown_model_rate",
            )
        ]
    have_baseline = baseline is not None and len(baseline) >= cfg.min_requests
    out: list[Metric] = []

    vs_train, wow = {}, {}
    for name, fp in profile.features.items():
        vs_train[name] = fp.psi_against_reference(current[name])
        if have_baseline:
            wow[name] = psi(fp.proportions(baseline[name]), fp.proportions(current[name]))
    for name, value in vs_train.items():
        out.append(
            Metric(
                f"psi_vs_training.{name}",
                value,
                _grade(value, cfg.psi_train_warn, cfg.psi_train_alert),
            )
        )
    for name, value in wow.items():
        out.append(
            # per-feature rows explain the aggregate; they warn but do not alert (one drift event
            # must open one issue, not one per feature)
            Metric(f"psi_week_over_week.{name}", value, _grade(value, cfg.psi_warn, float("inf")))
        )

    worst_train = max(vs_train, key=vs_train.get)
    out.append(
        Metric(
            "input_drift_max_psi_vs_training",
            vs_train[worst_train],
            _grade(vs_train[worst_train], cfg.psi_train_warn, cfg.psi_train_alert),
            {"feature": worst_train},
        )
    )
    if wow:
        worst = max(wow, key=wow.get)
        out.append(
            Metric(
                "input_drift_max_psi_week_over_week",
                wow[worst],
                _grade(wow[worst], cfg.psi_warn, cfg.psi_alert),
                {
                    "feature": worst,
                    "top_features": {
                        k: round(v, 3) for k, v in sorted(wow.items(), key=lambda kv: -kv[1])[:3]
                    },
                    "baseline_requests": len(baseline),
                },
            )
        )
    else:
        out.append(
            Metric(
                "input_drift_max_psi_week_over_week",
                None,
                INSUFFICIENT,
                {
                    "baseline_requests": 0 if baseline is None else len(baseline),
                    "needed": cfg.min_requests,
                },
            )
        )

    log_pred = np.log(current["predicted_price"])
    p_train = profile.prediction.psi_against_reference(log_pred)
    out.append(
        Metric(
            "prediction_psi_vs_training",
            p_train,
            _grade(p_train, cfg.psi_train_warn, cfg.psi_train_alert),
        )
    )
    shift = float(current["predicted_price"].median() / profile.prediction_median - 1)
    out.append(
        Metric(
            "prediction_median_shift", shift, INFO, {"reference_median": profile.prediction_median}
        )
    )
    if have_baseline:
        p_wow = psi(
            profile.prediction.proportions(np.log(baseline["predicted_price"])),
            profile.prediction.proportions(log_pred),
        )
        out.append(
            Metric(
                "prediction_psi_week_over_week", p_wow, _grade(p_wow, cfg.psi_warn, cfg.psi_alert)
            )
        )

    make_rate, model_rate = unknown_rates(current, predictor)
    out.append(
        Metric(
            "unknown_make_rate", make_rate, _grade(make_rate, cfg.unknown_warn, cfg.unknown_alert)
        )
    )
    out.append(
        Metric(
            "unknown_model_rate",
            model_rate,
            _grade(model_rate, cfg.unknown_warn, cfg.unknown_alert),
        )
    )
    return out


def feedback_metrics(feedback: pd.DataFrame, cfg: MonitorConfig) -> list[Metric]:
    """`feedback`: accepted rows with label_type, price_pkr, predicted_price."""
    out = [Metric("feedback_accepted_count", float(len(feedback)), INFO)]
    ratio = feedback["price_pkr"] / feedback["predicted_price"]
    for label in ("listing_ask", "user_estimate"):
        r = ratio[feedback["label_type"] == label]
        if len(r) < cfg.min_feedback:
            out.append(
                Metric(
                    f"feedback.{label}.mdape",
                    None,
                    INSUFFICIENT,
                    {"n": len(r), "needed": cfg.min_feedback},
                )
            )
            continue
        mdape = float(np.median(np.abs(r - 1)))
        bias = float(np.median(r))
        out.append(
            Metric(
                f"feedback.{label}.mdape",
                mdape,
                _grade(mdape, cfg.mdape_warn, cfg.mdape_alert),
                {"n": len(r)},
            )
        )
        out.append(
            Metric(
                f"feedback.{label}.bias_ratio",
                bias,
                _grade_band(bias, cfg.bias_warn, cfg.bias_alert),
                {"n": len(r)},
            )
        )
    sales = ratio[feedback["label_type"] == "sale_confirmed"]
    if len(sales) < cfg.min_feedback:
        out.append(
            Metric(
                "feedback.sale_confirmed.ratio",
                None,
                INSUFFICIENT,
                {"n": len(sales), "needed": cfg.min_feedback},
            )
        )
    else:
        value = float(np.median(sales))
        out.append(
            Metric(
                "feedback.sale_confirmed.ratio",
                value,
                _grade_band(value, cfg.sale_ratio_warn, cfg.sale_ratio_alert),
                {"n": len(sales)},
            )
        )
    return out


def health_metrics(probe: dict | None, pointer_version: str | None) -> list[Metric]:
    """`probe`: {"ok", "status", "latency_ms", "model_version"} from GET /health, or None."""
    if probe is None:
        return [Metric("api_health", None, INFO, {"note": "no API_URL configured"})]
    out = [
        Metric(
            "api_health",
            1.0 if probe["ok"] else 0.0,
            OK if probe["ok"] else ALERT,
            {k: probe.get(k) for k in ("status", "latency_ms", "error")},
        ),
    ]
    served = probe.get("model_version")
    if probe["ok"] and pointer_version:
        match = served == pointer_version
        out.append(
            Metric(
                "serving_version_matches_pointer",
                1.0 if match else 0.0,
                OK if match else WARN,
                {"serving": served, "pointer": pointer_version},
            )
        )
    return out


def overall_status(metrics: list[Metric]) -> str:
    worst = max(metrics, key=lambda m: SEVERITY[m.status], default=None)
    return worst.status if worst and SEVERITY[worst.status] else OK


def alerts_of(metrics: list[Metric]) -> list[Metric]:
    return [m for m in metrics if m.status == ALERT]
