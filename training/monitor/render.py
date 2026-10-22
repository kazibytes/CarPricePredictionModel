"""Human-readable output: a Markdown summary (for the workflow run page) and a self-contained HTML
dashboard (one file, no external requests, with sparklines of the last runs)."""

from __future__ import annotations

import html

STATUS_ICON = {"ok": "🟢", "warn": "🟡", "alert": "🔴", "insufficient": "⚪", "info": "ℹ️"}
GROUPS = [
    ("Service health", ("api_health", "serving_version_matches_pointer", "latency", "request")),
    ("Input drift", ("psi_", "input_drift", "unknown_")),
    ("Predictions", ("prediction_",)),
    ("What users tell us (feedback)", ("feedback",)),
    ("Data quality", ("unreadable", "models_in_window")),
]
SPARK_METRICS = [
    "input_drift_max_psi_week_over_week",
    "prediction_psi_week_over_week",
    "unknown_make_rate",
    "latency_p95_ms",
    "requests_per_day",
    "feedback.listing_ask.bias_ratio",
]


def _group_of(name: str) -> str:
    for title, prefixes in GROUPS:
        if name.startswith(prefixes):
            return title
    return "Other"


def _fmt(value) -> str:
    if value is None:
        return "–"
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.3g}"


def render_markdown(result: dict) -> str:
    alerts = [m for m in result["metrics"] if m["status"] == "alert"]
    warns = [m for m in result["metrics"] if m["status"] == "warn"]
    lines = [
        f"# Monitoring report — {STATUS_ICON[result['overall']]} {result['overall'].upper()}",
        "",
        f"Model **{result['model_version']}** · window {result['window']['start'][:10]} → "
        f"{result['window']['end'][:10]} ({result['n_requests']:,} requests; baseline "
        f"{result['n_baseline']:,}) · reference: {result['reference_source']}",
        "",
    ]
    if alerts:
        lines += (
            ["## 🔴 Alerts", ""]
            + [f"- **{m['name']}** = {_fmt(m['value'])} {m['details'] or ''}" for m in alerts]
            + [""]
        )
    if warns:
        shown = [f"- {m['name']} = {_fmt(m['value'])}" for m in warns[:8]]
        more = [f"- … and {len(warns) - 8} more (see the tables below)"] if len(warns) > 8 else []
        lines += ["## 🟡 Warnings", ""] + shown + more + [""]
    if not alerts and not warns:
        lines += ["Nothing needs attention.", ""]
    grouped: dict[str, list[dict]] = {}
    for m in result["metrics"]:
        grouped.setdefault(_group_of(m["name"]), []).append(m)
    for title in [g for g, _ in GROUPS] + ["Other"]:
        rows = grouped.get(title)
        if not rows:
            continue
        lines += [f"### {title}", "", "| | Metric | Value |", "|---|---|---|"]
        lines += [
            f"| {STATUS_ICON[m['status']]} | {m['name']} | {_fmt(m['value'])} |" for m in rows
        ]
        lines.append("")
    for note in result.get("notes", []):
        lines.append(f"> {note}")
    return "\n".join(lines) + "\n"


def sparkline(values: list[float], width: int = 120, height: int = 28) -> str:
    if len(values) < 2:
        return f'<svg width="{width}" height="{height}" aria-hidden="true"></svg>'
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = width / (len(values) - 1)
    points = " ".join(
        f"{i * step:.1f},{height - 3 - (v - lo) / span * (height - 6):.1f}"
        for i, v in enumerate(values)
    )
    last_x, last_y = (len(values) - 1) * step, height - 3 - (values[-1] - lo) / span * (height - 6)
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="last {len(values)} values, latest {values[-1]:.3g}">'
        f'<polyline fill="none" stroke="currentColor" stroke-width="1.5" points="{points}"/>'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="2.5" fill="currentColor"/></svg>'
    )


def render_html(result: dict, history: dict[str, list[float]] | None = None) -> str:
    history = history or {}
    sections = []
    grouped: dict[str, list[dict]] = {}
    for m in result["metrics"]:
        grouped.setdefault(_group_of(m["name"]), []).append(m)
    for title in [g for g, _ in GROUPS] + ["Other"]:
        rows = grouped.get(title)
        if not rows:
            continue
        body = "".join(
            f'<tr class="{m["status"]}"><td>{STATUS_ICON[m["status"]]}</td><td>{html.escape(m["name"])}</td>'
            f'<td class="num">{html.escape(_fmt(m["value"]))}</td>'
            f'<td class="spark">{sparkline(history[m["name"]]) if m["name"] in history else ""}</td></tr>'
            for m in rows
        )
        sections.append(f"<h2>{html.escape(title)}</h2><table>{body}</table>")
    alerts = "".join(
        f"<li><strong>{html.escape(m['name'])}</strong> = {html.escape(_fmt(m['value']))}</li>"
        for m in result["metrics"]
        if m["status"] == "alert"
    )
    banner = (
        f'<ul class="alerts">{alerts}</ul>'
        if alerts
        else '<p class="fine">Nothing needs attention.</p>'
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monitoring report</title>
<style>
:root{{--bg:#f4f6f5;--fg:#14211f;--card:#fff;--line:#d3dcd9;--muted:#55645f;--alert:#b42318;--warn:#8a5a00}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0e1513;--fg:#e6efec;--card:#17211e;--line:#2b3a36;--muted:#9db0aa;--alert:#ff8a7a;--warn:#f5c76a}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}}
main{{max-width:52rem;margin:0 auto;padding:1rem}}
h1{{font-size:1.4rem}} h2{{font-size:1.05rem;margin:1.5rem 0 .4rem}}
table{{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px}}
td{{padding:.4rem .6rem;border-top:1px solid var(--line)}} tr:first-child td{{border-top:0}}
.num{{text-align:right;font-variant-numeric:tabular-nums}} .spark{{width:130px;color:var(--muted)}}
tr.alert td{{color:var(--alert);font-weight:600}} tr.warn td{{color:var(--warn)}}
.alerts{{color:var(--alert)}} .fine,.meta{{color:var(--muted)}}
</style></head><body><main>
<h1>{STATUS_ICON[result["overall"]]} Monitoring — {html.escape(result["overall"])}</h1>
<p class="meta">Model {html.escape(result["model_version"])} · {html.escape(result["window"]["start"][:10])} →
{html.escape(result["window"]["end"][:10])} · {result["n_requests"]:,} requests (baseline {result["n_baseline"]:,})</p>
{banner}
{"".join(sections)}
<p class="meta">Reference: {html.escape(result["reference_source"])}. Sparklines show the last runs.</p>
</main></body></html>
"""
