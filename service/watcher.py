"""Follow the S3 pointer: when `models/latest.json` changes, load and swap in the new model.

This is how a promotion (or a rollback) reaches the running service without a restart or a webhook.
A model that fails to download, verify or answer a smoke prediction is never swapped in, and is not
retried until the pointer changes again.
"""

from __future__ import annotations

import logging
import threading

from carprice.schema import CarInput
from service.model_source import S3ModelProvider

log = logging.getLogger("carprice.api")

_SMOKE_CAR = CarInput(
    make="Toyota",
    model_name="Corolla",
    model_year=2015,
    mileage=80_000,
    transmission="Manual",
    assembly="Local",
    city="Lahore",
)


class PointerWatcher:
    def __init__(self, provider: S3ModelProvider, holder, interval_s: float):
        self.provider, self.holder, self.interval_s = provider, holder, interval_s
        self._sha: str | None = None  # pointer content the running model came from
        self._rejected: str | None = None  # pointer content that failed verification
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self) -> bool:
        """True when a new model was swapped in."""
        pointer = self.provider.read_pointer()
        sha = pointer["sha256"]
        current = self.holder.get()
        if self._sha is None and current is not None and current.version == pointer["version"]:
            self._sha = sha  # first look: the model loaded at startup is the one the pointer names
        if sha in (self._sha, self._rejected):
            return False
        try:
            candidate = self.provider.load()
            candidate.predict_one(_SMOKE_CAR)  # must at least answer a prediction
        except Exception:
            self._rejected = sha
            log.exception(
                "model %s from the pointer was rejected; keeping the current model",
                pointer["version"],
            )
            return False
        self.holder.swap(candidate)
        self._sha, self._rejected = sha, None
        log.info("switched to model %s", candidate.version)
        return True

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.check_once()
            except Exception:  # noqa: BLE001 - S3 hiccups must never take the service down
                log.exception("could not check the model pointer")

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name="model-pointer-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
