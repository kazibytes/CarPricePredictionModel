"""One monitoring run: gather the window and its baseline, compute metrics, write the outputs."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

import pandas as pd

from carprice import monitoring as m
from carprice.predictor import PricePredictor
from monitor.render import SPARK_METRICS, render_html, render_markdown


class Source(Protocol):
    def requests(self, start: datetime, end: datetime) -> list[dict]: ...
    def accepted_feedback(self, start: datetime, end: datetime) -> pd.DataFrame: ...


def probe_health(url: str, timeout: float = 90.0, retries: int = 1) -> dict:
    """GET {url}/health. A sleeping free-tier server answers after ~a minute, so wait and retry once."""
    last: dict = {"ok": False, "status": 0, "error": "not attempted"}
    for attempt in range(retries + 1):
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=timeout) as resp:  # noqa: S310
                body = json.loads(resp.read() or b"{}")
                return {
                    "ok": resp.status == 200 and body.get("status") == "ok",
                    "status": resp.status,
                    "latency_ms": round((time.perf_counter() - started) * 1000),
                    "model_version": body.get("model_version"),
                }
        except urllib.error.HTTPError as exc:
            last = {"ok": False, "status": exc.code, "error": f"HTTP {exc.code}"}
        except Exception as exc:  # noqa: BLE001
            last = {"ok": False, "status": 0, "error": str(exc)[:200]}
        if attempt < retries:
            time.sleep(5)
    return last


def run_monitor(
    *,
    champion: PricePredictor,
    profile: m.Profile,
    reference_source: str,
    source: Source,
    now: datetime,
    out_dir: Path,
    window_days: float = 7,
    baseline_days: float = 28,
    probe: dict | None = None,
    pointer_version: str | None = None,
    cfg: m.MonitorConfig | None = None,
    db=None,
    log: Callable[[str], None] = print,
) -> dict:
    cfg = cfg or m.MonitorConfig()
    out_dir.mkdir(parents=True, exist_ok=True)
    start = now - timedelta(days=window_days)
    baseline_start = start - timedelta(days=baseline_days)

    records = source.requests(start, now)
    current, skipped = m.live_frame(records, champion)
    baseline, _ = m.live_frame(source.requests(baseline_start, start), champion)
    log(
        f"{len(current)} requests in the window, {len(baseline)} in the baseline, {skipped} unreadable"
    )

    metrics: list[m.Metric] = []
    if current.empty:
        metrics.append(m.Metric("request_count", 0.0, m.INFO, {"window_days": window_days}))
        metrics.append(m.Metric("requests_per_day", 0.0, m.INFO))
        metrics += drift_unavailable(cfg)
    else:
        metrics += m.volume_metrics(current, window_days, cfg)
        metrics += m.drift_metrics(
            profile, current, baseline if not baseline.empty else None, champion, cfg
        )
    metrics += m.feedback_metrics(source.accepted_feedback(start, now), cfg)
    metrics += m.health_metrics(probe, pointer_version)
    total = len(current) + skipped
    if skipped:
        share = skipped / max(total, 1)
        metrics.append(
            m.Metric(
                "unreadable_request_records",
                float(skipped),
                m.WARN if share > 0.05 else m.INFO,
                {"share": round(share, 4)},
            )
        )
    served = (
        pd.Series([r["model_version"] for r in records], dtype="object").value_counts().to_dict()
    )
    metrics.append(m.Metric("models_in_window", float(len(served)), m.INFO, served))

    overall = m.overall_status(metrics)
    as_dicts = [asdict(x) for x in metrics]
    result = {
        "overall": overall,
        "model_version": champion.version,
        "window": {"start": start.isoformat(), "end": now.isoformat()},
        "baseline_window": {"start": baseline_start.isoformat(), "end": start.isoformat()},
        "n_requests": len(current),
        "n_baseline": len(baseline),
        "reference_source": reference_source,
        "metrics": as_dicts,
        "alerts": [d for d in as_dicts if d["status"] == "alert"],
        "notes": [],
    }
    if len(current) < cfg.min_requests:
        result["notes"].append(
            f"Only {len(current)} requests in the window (need {cfg.min_requests}): drift is not judged yet. "
            "This is normal for a new or quiet service."
        )

    history = {}
    if db is not None:
        db.write_metrics(metrics, start, now, champion.version)
        history = db.history(SPARK_METRICS)
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=2, default=str))
    (out_dir / "alerts.json").write_text(json.dumps(result["alerts"], indent=2, default=str))
    (out_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")
    (out_dir / "report.html").write_text(render_html(result, history), encoding="utf-8")
    return result


def drift_unavailable(cfg: m.MonitorConfig) -> list[m.Metric]:
    return [
        m.Metric(name, None, m.INSUFFICIENT, {"requests": 0, "needed": cfg.min_requests})
        for name in (
            "input_drift_max_psi_vs_training",
            "input_drift_max_psi_week_over_week",
            "prediction_psi_vs_training",
            "unknown_make_rate",
            "unknown_model_rate",
        )
    ]
