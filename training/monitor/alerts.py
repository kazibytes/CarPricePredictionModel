"""Alerts as GitHub issues: one open issue per alerting metric, commented while it persists and closed
when it recovers. GitHub e-mails the repository's watchers, so this needs no mail server or secret
beyond the workflow's own token (permission `issues: write`)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable

from carprice.monitoring import ALERT, Metric

LABEL = "monitoring-alert"
PREFIX = "[monitor] "

Transport = Callable[[str, str, dict | None], tuple[int, object]]


def github_transport(token: str) -> Transport:
    def call(method: str, url: str, body: dict | None = None):
        request = urllib.request.Request(
            url,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"null")

    return call


def _title(metric: Metric) -> str:
    value = "n/a" if metric.value is None else f"{metric.value:.3g}"
    return f"{PREFIX}{metric.name} is at alert level ({value})"


def _key(title: str) -> str | None:
    """metric name encoded in an issue title, or None if it is not ours."""
    if not title.startswith(PREFIX):
        return None
    return title[len(PREFIX) :].split(" is at alert level")[0]


def _body(metric: Metric, run_url: str | None) -> str:
    details = "\n".join(f"- {k}: `{v}`" for k, v in metric.details.items()) or "- (no details)"
    link = f"\n\nRun: {run_url}" if run_url else ""
    return (
        f"The monitoring job found **{metric.name}** at alert level.\n\n- value: `{metric.value}`\n{details}"
        f"{link}\n\nSee `docs/monitoring.md` for what this metric means and what to check first. "
        "This issue closes itself when the metric recovers."
    )


def sync_issues(
    metrics: list[Metric], repo: str, transport: Transport, run_url: str | None = None
) -> dict[str, list[str]]:
    """Open/comment/close issues to match `metrics`. Returns {"opened": [...], "updated": [...], "closed": [...]}."""
    api = f"https://api.github.com/repos/{repo}"
    transport(
        "POST",
        f"{api}/labels",
        {"name": LABEL, "color": "d93f0b", "description": "Raised by the monitoring job"},
    )
    status, existing = transport(
        "GET", f"{api}/issues?labels={LABEL}&state=open&per_page=100", None
    )
    if status != 200:
        raise RuntimeError(f"cannot list issues: HTTP {status}")
    open_by_metric = {}
    for issue in existing:
        key = _key(issue["title"])
        if key and "pull_request" not in issue:
            open_by_metric[key] = issue

    result: dict[str, list[str]] = {"opened": [], "updated": [], "closed": []}
    alerting = {m.name: m for m in metrics if m.status == ALERT}
    current = {m.name: m for m in metrics}

    for name, metric in alerting.items():
        if name in open_by_metric:
            number = open_by_metric[name]["number"]
            transport(
                "POST",
                f"{api}/issues/{number}/comments",
                {"body": f"Still at alert level: `{metric.value}`.\n\n{_body(metric, run_url)}"},
            )
            result["updated"].append(name)
        else:
            transport(
                "POST",
                f"{api}/issues",
                {"title": _title(metric), "body": _body(metric, run_url), "labels": [LABEL]},
            )
            result["opened"].append(name)

    for name, issue in open_by_metric.items():
        recovered = current.get(name)
        if name not in alerting and recovered is not None and recovered.status != "insufficient":
            number = issue["number"]
            transport(
                "POST",
                f"{api}/issues/{number}/comments",
                {"body": f"Recovered: now `{recovered.value}` ({recovered.status})."},
            )
            transport("PATCH", f"{api}/issues/{number}", {"state": "closed"})
            result["closed"].append(name)
    return result
