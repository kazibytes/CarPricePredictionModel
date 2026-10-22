"""Runtime configuration, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = REPO / "artifacts" / "models" / "v1.0.0" / "model.joblib"


@dataclass(frozen=True)
class Settings:
    model_path: Path = DEFAULT_MODEL
    store: str = "memory"  # "memory" | "jsonl" | "supabase"
    store_dir: Path = REPO / "data" / "service"
    database_url: str | None = None  # required when store == "supabase"
    admin_token: str | None = None  # admin endpoints are disabled when unset
    cors_origins: tuple[str, ...] = field(default_factory=tuple)
    price_rounding_pkr: int = 5_000

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        origins = tuple(o.strip() for o in env.get("CORS_ORIGINS", "").split(",") if o.strip())
        return cls(
            model_path=Path(env.get("MODEL_PATH", str(DEFAULT_MODEL))),
            store=env.get("STORE", "memory"),
            store_dir=Path(env.get("STORE_DIR", str(REPO / "data" / "service"))),
            database_url=env.get("DATABASE_URL") or None,
            admin_token=env.get("ADMIN_TOKEN") or None,
            cors_origins=origins,
            price_rounding_pkr=int(env.get("PRICE_ROUNDING_PKR", "5000")),
        )
