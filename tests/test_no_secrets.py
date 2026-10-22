"""No credentials in the repository: a tripwire for tracked files and the shape of .gitignore."""

import subprocess
from pathlib import Path

import pytest

from secret_patterns import PATTERNS, find_secrets

REPO = Path(__file__).resolve().parents[1]


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("not a git checkout")
    return [REPO / line for line in out.splitlines() if line]


def test_the_scanner_recognises_real_looking_secrets_and_ignores_placeholders():
    fake_aws = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so this file does not itself trip the scan
    fake_jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJyb2xlIjoic2VydmljZV9yb2xlIn0." + "abcdefghijkl123456"
    must_catch = [
        f"AWS_ACCESS_KEY_ID={fake_aws}",
        f"key = '{fake_jwt}'",
        "DATABASE_URL=postgresql://carprice_api:hunter2hunter2@db.abcdefgh.supabase.co:5432/postgres",
        "-----BEGIN " + "RSA PRIVATE KEY-----",
        "token = 'ghp_" + "a" * 36 + "'",
        "aws_secret_access_key = " + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0",
    ]
    for line in must_catch:
        assert find_secrets(line), f"missed: {line[:40]}"
    must_ignore = [
        "DATABASE_URL=postgresql://carprice_api.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com",
        "postgresql://postgres:@127.0.0.1:5432/postgres",
        "postgresql://nobody:x@127.0.0.1:1/postgres",
        "AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}",
        "AWS_ACCESS_KEY_ID=<reader-key-id>",
        "ADMIN_TOKEN=",
    ]
    for line in must_ignore:
        assert not find_secrets(line), f"false alarm: {line[:50]}"


def test_no_tracked_file_contains_a_credential():
    offenders = []
    for path in tracked_files():
        if (
            path.suffix in {".png", ".jpg", ".gz", ".parquet", ".csv", ".lock", ".svg"}
            or not path.is_file()
        ):
            continue
        if path.name in {"package-lock.json", "secret_patterns.py", "test_no_secrets.py"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        offenders += [
            (str(path.relative_to(REPO)), kind, line) for kind, line in find_secrets(text)
        ]
    assert not offenders, "\n".join(f"{p}: {k}: {line}" for p, k, line in offenders)


def test_environment_files_are_ignored_and_only_the_example_is_tracked():
    names = {p.name for p in tracked_files()}
    assert ".env" not in names and not any(
        n.startswith(".env.") and n != ".env.example" for n in names
    )
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignore


def test_every_pattern_has_a_name_and_compiles():
    assert len(PATTERNS) >= 8 and all(hasattr(p, "search") for p in PATTERNS.values())
