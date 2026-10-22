"""Patterns for credentials that must never be committed (used by tests and by the history scan)."""

import re

PATTERNS = {
    "AWS access key id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "AWS secret access key": re.compile(
        r"aws_secret_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])", re.IGNORECASE
    ),
    "private key block": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    "JSON web token (e.g. a Supabase key)": re.compile(
        r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    ),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    "Stripe live key": re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}"),
    "database URL with a password": re.compile(
        r"postgres(?:ql)?://[^:/\s@]+:[^@\s<>$'\"{}]{3,}@(?!(?:127\.0\.0\.1|localhost|\[::1\]))[\w.-]+"
    ),
    "long quoted API key": re.compile(
        r"(?:api[_-]?key|secret|token)\s*[=:]\s*['\"][A-Za-z0-9_\-]{32,}['\"]", re.IGNORECASE
    ),
}

# Lines that are documentation of the *shape* of a secret, not a secret.
ALLOWED = re.compile(r"<[^>]+>|xxxx|example|placeholder|\$\{\{|\$\(", re.IGNORECASE)


def find_secrets(text: str) -> list[tuple[str, str]]:
    """(kind, offending line) for each suspicious line in `text`."""
    hits = []
    for line in text.splitlines():
        for kind, pattern in PATTERNS.items():
            if pattern.search(line) and not ALLOWED.search(line):
                hits.append((kind, line.strip()[:120]))
    return hits
