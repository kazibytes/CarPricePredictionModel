"""In-process rate limiting with token buckets.

One bucket per (scope, rule, key). A bucket holds up to `limit` tokens and refills at limit/period
per second, so a client may burst up to `limit` requests and then settles to the average rate. A
request passes only if every bucket it touches has a token, and tokens are taken only when all of
them do (a denied request costs nothing).

State lives in this process, which is right for the single free-tier instance. With several workers
or instances each would keep its own counters (limits would be multiplied); move the state to
Redis or the database before scaling out. Memory is bounded: least recently used keys are dropped.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import NamedTuple

log = logging.getLogger("carprice.api")
LOG_EVERY_S = 60.0  # one warning per blocked key and scope per minute, not one per request


class Rule(NamedTuple):
    limit: int  # requests allowed...
    per_seconds: float  # ...per this many seconds (also the burst size)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after: float = 0.0  # seconds until a retry can succeed
    scope: str = ""  # the scope that refused the request

    @property
    def retry_after_seconds(self) -> int:
        return max(1, math.ceil(self.retry_after))


class RateLimiter:
    def __init__(
        self,
        rules: dict[str, tuple[Rule, ...]],
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 20_000,
        enabled: bool = True,
    ) -> None:
        self.rules, self.clock, self.max_keys, self.enabled = rules, clock, max_keys, enabled
        self._buckets: OrderedDict[tuple[str, int, str], list[float]] = OrderedDict()
        self._last_logged: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._lock = threading.Lock()
        self.denied: dict[str, int] = {}

    def check(self, pairs: Iterable[tuple[str, str]], label: str = "") -> Decision:
        """Take one token from every (scope, key) bucket, or none if any of them is empty."""
        if not self.enabled:
            return Decision(True)
        with self._lock:
            now = self.clock()
            touched: list[list[float]] = []
            worst_wait, refused_by = 0.0, ""
            for scope, key in pairs:
                for index, rule in enumerate(self.rules.get(scope, ())):
                    bucket = self._bucket(scope, index, key, rule, now)
                    touched.append(bucket)
                    if bucket[0] < 1.0:
                        wait = (1.0 - bucket[0]) * rule.per_seconds / rule.limit
                        if wait > worst_wait:
                            worst_wait, refused_by = wait, scope
            if refused_by:
                self.denied[refused_by] = self.denied.get(refused_by, 0) + 1
                self._log_once(refused_by, label)
                return Decision(False, worst_wait, refused_by)
            for bucket in touched:
                bucket[0] -= 1.0
            return Decision(True)

    def _bucket(self, scope: str, index: int, key: str, rule: Rule, now: float) -> list[float]:
        full_key = (scope, index, key)
        bucket = self._buckets.get(full_key)
        if bucket is None:
            bucket = self._buckets[full_key] = [float(rule.limit), now]
            while len(self._buckets) > self.max_keys:
                self._buckets.popitem(last=False)  # forget the least recently used client
        else:
            self._buckets.move_to_end(full_key)
            bucket[0] = min(
                float(rule.limit), bucket[0] + (now - bucket[1]) * rule.limit / rule.per_seconds
            )
            bucket[1] = now
        return bucket

    def _log_once(self, scope: str, label: str) -> None:
        now = self.clock()
        key = (scope, label)
        if now - self._last_logged.get(key, -LOG_EVERY_S) >= LOG_EVERY_S:
            log.warning("rate limit hit: scope=%s client=%s", scope, label or "-")
        self._last_logged[key] = now
        self._last_logged.move_to_end(key)
        while len(self._last_logged) > self.max_keys:
            self._last_logged.popitem(last=False)
