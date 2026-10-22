"""Where the serving model comes from: a local file, or S3 (resolved through a pointer file).

S3 layout (written by `training/publish_model.py`, read here):

    models/latest.json               {"version", "path", "sha256", "published_at"}  <- pointer
    models/<version>/model.json.gz   the packaged PricePredictor (immutable once published)
    models/<version>/{metrics.json,model_card.md,model.sha256}

The pointer is what makes promotion and rollback a one-object change. The downloaded file is
verified against the pointer's sha256 before it is used, and cached on local disk by version.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Protocol

from carprice.predictor import PricePredictor

log = logging.getLogger("carprice.api")

_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ModelProvider(Protocol):
    def load(self) -> PricePredictor: ...


class ModelSourceError(RuntimeError):
    """The model could not be located, downloaded or verified."""


class LocalModelProvider:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> PricePredictor:
        return PricePredictor.load(self.path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class S3ModelProvider:
    def __init__(
        self,
        bucket: str,
        prefix: str = "models/",
        cache_dir: Path | str | None = None,
        region: str | None = None,
        client=None,
    ):
        self.bucket = bucket
        self.prefix = prefix if prefix.endswith("/") else prefix + "/"
        self.cache_dir = Path(cache_dir or Path(tempfile.gettempdir()) / "carprice-models")
        if client is None:
            import boto3  # imported lazily so local-only setups do not need AWS configuration

            client = boto3.client("s3", region_name=region)
        self._s3 = client

    # -- pointer ----------------------------------------------------------------------------

    def read_pointer(self) -> dict:
        key = f"{self.prefix}latest.json"
        try:
            body = self._s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
            pointer = json.loads(body)
        except Exception as exc:  # noqa: BLE001
            raise ModelSourceError(f"cannot read s3://{self.bucket}/{key}: {exc}") from exc
        self._validate_pointer(pointer)
        return pointer

    def _validate_pointer(self, pointer: dict) -> None:
        version, path, digest = pointer.get("version"), pointer.get("path"), pointer.get("sha256")
        if not isinstance(version, str) or not _VERSION_RE.match(version):
            raise ModelSourceError(f"pointer has an invalid version: {version!r}")
        expected = f"{self.prefix}{version}/model.json.gz"
        if path != expected:  # also rules out '..' tricks and keys outside the models/ prefix
            raise ModelSourceError(f"pointer path {path!r} is not {expected!r}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ModelSourceError("pointer has no valid sha256")

    # -- download ---------------------------------------------------------------------------

    def fetch(self, pointer: dict | None = None) -> Path:
        pointer = pointer or self.read_pointer()
        local = self.cache_dir / pointer["version"] / "model.json.gz"
        if local.exists() and sha256_file(local) == pointer["sha256"]:
            log.info("model %s already cached at %s", pointer["version"], local)
            return local

        local.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=local.parent, suffix=".part")
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            self._s3.download_file(self.bucket, pointer["path"], str(tmp))
            actual = sha256_file(tmp)
            if actual != pointer["sha256"]:
                raise ModelSourceError(
                    f"checksum mismatch for {pointer['path']}: expected {pointer['sha256'][:12]}…, "
                    f"got {actual[:12]}…"
                )
            os.replace(tmp, local)  # atomic: a half-written file is never visible as the cache
        except ModelSourceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ModelSourceError(
                f"cannot download s3://{self.bucket}/{pointer['path']}: {exc}"
            ) from exc
        finally:
            tmp.unlink(missing_ok=True)
        log.info("downloaded model %s (%.1f MB)", pointer["version"], local.stat().st_size / 1e6)
        return local

    def load(self) -> PricePredictor:
        return PricePredictor.load(self.fetch())


def make_provider(settings) -> ModelProvider:
    """S3 when MODEL_S3_BUCKET is configured, otherwise the local MODEL_PATH."""
    if settings.model_s3_bucket:
        return S3ModelProvider(
            settings.model_s3_bucket,
            settings.model_s3_prefix,
            settings.model_cache_dir,
            settings.aws_region,
        )
    return LocalModelProvider(settings.model_path)


def load_with_retry(provider: ModelProvider, attempts: int = 3, delay_s: float = 3.0):
    """Startup loader: network/S3 hiccups are retried, anything else fails immediately."""
    for attempt in range(1, attempts + 1):
        try:
            return provider.load()
        except ModelSourceError as exc:
            if attempt == attempts:
                raise
            log.warning("model load failed (%s); retry %d/%d", exc, attempt, attempts - 1)
            time.sleep(delay_s)
