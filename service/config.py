"""Runtime configuration, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from service.ratelimit import Rule

REPO = Path(__file__).resolve().parents[1]
MIN_ADMIN_TOKEN_LENGTH = 24
DEFAULT_MODEL = REPO / "artifacts" / "models" / "v1.0.0" / "model.json.gz"
DEFAULT_MARKET = REPO / "service" / "data" / "market.json"


def _int(env: dict[str, str], name: str, default: int) -> int:
    return int(env.get(name, default))


@dataclass(frozen=True)
class RateLimits:
    """Per-client limits (token buckets: a burst of `limit`, then `limit` per period on average).

    Defaults are generous for a human using the site and tight for a script. Mobile carriers put
    many people behind one address (CGNAT), so do not lower the per-address limits without a reason.
    """

    enabled: bool = True
    predict_per_minute: int = 30
    predict_per_hour: int = 400
    predict_per_client_per_minute: int = 30  # self-declared client_id: a second, weaker key
    feedback_per_hour: int = 20
    feedback_per_day: int = 60
    feedback_per_client_per_hour: int = 20
    meta_per_minute: int = 120
    admin_per_minute: int = 20  # every admin call, right or wrong token
    global_per_minute: int = 600  # ceiling for the whole instance (all clients together)
    max_keys: int = 20_000

    def rules(self) -> dict[str, tuple[Rule, ...]]:
        return {
            "global": (Rule(self.global_per_minute, 60),),
            "predict": (Rule(self.predict_per_minute, 60), Rule(self.predict_per_hour, 3600)),
            "predict_client": (Rule(self.predict_per_client_per_minute, 60),),
            "feedback": (Rule(self.feedback_per_hour, 3600), Rule(self.feedback_per_day, 86400)),
            "feedback_client": (Rule(self.feedback_per_client_per_hour, 3600),),
            "meta": (Rule(self.meta_per_minute, 60),),
            "admin": (Rule(self.admin_per_minute, 60),),
        }

    @classmethod
    def from_env(cls, env: dict[str, str]) -> RateLimits:
        d = cls()
        off = ("0", "false", "no", "off")
        return cls(
            enabled=env.get("RATE_LIMIT_ENABLED", "true").lower() not in off,
            predict_per_minute=_int(env, "RATE_PREDICT_PER_MIN", d.predict_per_minute),
            predict_per_hour=_int(env, "RATE_PREDICT_PER_HOUR", d.predict_per_hour),
            predict_per_client_per_minute=_int(
                env, "RATE_PREDICT_PER_CLIENT_PER_MIN", d.predict_per_client_per_minute
            ),
            feedback_per_hour=_int(env, "RATE_FEEDBACK_PER_HOUR", d.feedback_per_hour),
            feedback_per_day=_int(env, "RATE_FEEDBACK_PER_DAY", d.feedback_per_day),
            feedback_per_client_per_hour=_int(
                env, "RATE_FEEDBACK_PER_CLIENT_PER_HOUR", d.feedback_per_client_per_hour
            ),
            meta_per_minute=_int(env, "RATE_META_PER_MIN", d.meta_per_minute),
            admin_per_minute=_int(env, "RATE_ADMIN_PER_MIN", d.admin_per_minute),
            global_per_minute=_int(env, "RATE_GLOBAL_PER_MIN", d.global_per_minute),
            max_keys=_int(env, "RATE_MAX_KEYS", d.max_keys),
        )


@dataclass(frozen=True)
class Settings:
    model_path: Path = DEFAULT_MODEL  # used when model_s3_bucket is unset
    model_s3_bucket: str | None = None  # set to fetch the model from S3 at startup
    model_s3_prefix: str = "models/"
    model_cache_dir: Path = Path(tempfile.gettempdir()) / "carprice-models"
    aws_region: str | None = None
    model_poll_seconds: float = 0.0  # >0: follow the S3 pointer so promotions/rollbacks apply live
    model_load_attempts: int = 3
    model_load_delay_s: float = 3.0
    store: str = "memory"  # "memory" | "jsonl" | "supabase"
    store_dir: Path = REPO / "data" / "service"
    database_url: str | None = None  # required when store == "supabase"
    admin_token: str | None = None  # admin endpoints are disabled when unset
    cors_origins: tuple[str, ...] = field(default_factory=tuple)
    price_rounding_pkr: int = 5_000
    rate_limits: RateLimits = field(default_factory=RateLimits)
    # Reverse proxies in front of the service that append to X-Forwarded-For (Render: 1).
    # 0 = trust only the TCP peer. Never set this higher than the real number of proxies.
    trusted_proxy_hops: int = 0
    max_body_bytes: int = 16_384
    feedback_max_age_days: int = 90
    # aggregated market facts shown with an estimate and on the Insights page (None = off)
    market_path: Path | None = DEFAULT_MARKET

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        token = env.get("ADMIN_TOKEN") or None
        if token is not None and len(token) < MIN_ADMIN_TOKEN_LENGTH:
            raise ValueError(
                f"ADMIN_TOKEN must be at least {MIN_ADMIN_TOKEN_LENGTH} characters of random data "
                "(Render's generated value is fine); a short token can be guessed"
            )
        origins = tuple(o.strip() for o in env.get("CORS_ORIGINS", "").split(",") if o.strip())
        return cls(
            model_path=Path(env.get("MODEL_PATH", str(DEFAULT_MODEL))),
            model_s3_bucket=env.get("MODEL_S3_BUCKET") or None,
            model_s3_prefix=env.get("MODEL_S3_PREFIX", "models/"),
            model_cache_dir=Path(
                env.get("MODEL_CACHE_DIR", str(Path(tempfile.gettempdir()) / "carprice-models"))
            ),
            model_poll_seconds=float(env.get("MODEL_POLL_SECONDS", "0")),
            aws_region=env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION") or None,
            store=env.get("STORE", "memory"),
            store_dir=Path(env.get("STORE_DIR", str(REPO / "data" / "service"))),
            database_url=env.get("DATABASE_URL") or None,
            admin_token=token,
            cors_origins=origins,
            price_rounding_pkr=int(env.get("PRICE_ROUNDING_PKR", "5000")),
            rate_limits=RateLimits.from_env(env),
            trusted_proxy_hops=_int(env, "TRUSTED_PROXY_HOPS", 0),
            max_body_bytes=_int(env, "MAX_BODY_BYTES", 16_384),
            feedback_max_age_days=_int(env, "FEEDBACK_MAX_AGE_DAYS", 90),
            market_path=(
                Path(env["MARKET_PATH"])
                if env.get("MARKET_PATH")
                else (None if "MARKET_PATH" in env else DEFAULT_MARKET)
            ),
        )
