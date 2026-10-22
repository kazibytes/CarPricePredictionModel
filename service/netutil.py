"""Who is calling? Client address resolution behind a reverse proxy, without trusting the client."""

from __future__ import annotations

import hashlib
import ipaddress
import os

_SALT = os.urandom(16)  # per process: hashed addresses in logs cannot be matched across restarts


def _normalise(text: str) -> str | None:
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:  # ::ffff:1.2.3.4 is the same host as 1.2.3.4
            return str(ip.ipv4_mapped)
        # a single subscriber usually owns a whole /64; keying on the address would let one client
        # rotate through 2^64 addresses to dodge the limits
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def client_key(headers: dict[str, str], peer: str | None, trusted_hops: int) -> str:
    """The address to rate-limit.

    With `trusted_hops = 0` that is the TCP peer. Behind N trusted proxies (Render: 1) each proxy
    appends the address it saw to X-Forwarded-For, so the entries added by *our* proxies are the
    last N; anything to their left was supplied by the client and is ignored. A header shorter than
    expected, or malformed, falls back to the peer rather than to something spoofable.
    """
    fallback = _normalise(peer or "") or "unknown"
    if trusted_hops <= 0:
        return fallback
    forwarded = [part for part in headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if len(forwarded) < trusted_hops:
        return fallback
    return _normalise(forwarded[-trusted_hops]) or fallback


def anonymise(key: str) -> str:
    """Short, non-reversible tag of a client key for log lines."""
    return hashlib.blake2s(key.encode(), key=_SALT, digest_size=4).hexdigest()
