"""Scan every line ever added to the repository (all branches) for credentials.

    uv run python scripts/scan_history.py

Exit status 1 when something is found. The output names the kind, commit and file but never prints
the matching line: in CI the log itself must not become a second copy of a leaked secret. If this
fires, treat the credential as compromised and revoke it first (docs/RUNBOOK.md, "Rotate a
credential"); deleting the file in a new commit does not remove it from the history.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))

from secret_patterns import find_secrets  # noqa: E402

# the patterns' own tests contain deliberately fake examples
SKIP_FILES = {"tests/test_no_secrets.py", "tests/secret_patterns.py", "scripts/scan_history.py"}


def scan() -> tuple[int, list[tuple[str, str, str]]]:
    log = subprocess.run(
        ["git", "log", "--all", "-p", "--no-color", "--unified=0", "--format=COMMIT %h"],
        cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout  # fmt: skip
    commit, path, commits, findings = "?", "?", 0, []
    for line in log.splitlines():
        if line.startswith("COMMIT "):
            commit, commits = line.split()[1], commits + 1
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and path not in SKIP_FILES:
            findings += [(kind, commit, path) for kind, _ in find_secrets(line[1:])]
    return commits, findings


def main() -> int:
    commits, findings = scan()
    print(f"scanned {commits} commits")
    for kind, commit, path in sorted(set(findings)):
        print(f"FOUND {kind} in {path} (commit {commit})")
    if not findings:
        print("no credentials found")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
