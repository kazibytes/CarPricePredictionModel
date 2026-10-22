"""Shared fixtures: a tiny but real PricePredictor trained on synthetic listings."""

from dataclasses import dataclass
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest

from carprice.encoding import Encoder
from carprice.predictor import PricePredictor


def training_frame(n: int = 600) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    make_model = rng.choice([("Toyota", "Corolla"), ("Honda", "Civic"), ("Suzuki", "Alto")], n)
    year = rng.integers(2005, 2023, n)
    mileage = rng.integers(5_000, 200_000, n)
    base = np.where(
        make_model[:, 1] == "Alto", 1.2e6, np.where(make_model[:, 1] == "Civic", 3e6, 2.5e6)
    )
    price = base * (1 + (year - 2005) * 0.05) * (1 - mileage / 800_000) * rng.normal(1, 0.05, n)
    return pd.DataFrame(
        {
            "make": make_model[:, 0],
            "model_name": make_model[:, 1],
            "variant": "GLi",
            "model_year": year,
            "mileage": mileage,
            "engine_capacity": pd.array(rng.choice([660, 1300, 1800], n), dtype="Int64"),
            "fuel_type": "Petrol",
            "transmission": rng.choice(["Manual", "Automatic"], n),
            "assembly": "Local",
            "city": rng.choice(["Lahore", "Karachi"], n),
            "is_registered": True,
            "registered_in": "Lahore",
            "color_group": "white",
            "price": price,
        }
    )


@pytest.fixture(scope="session")
def predictor() -> PricePredictor:
    df = training_frame()
    encoder = Encoder(version=2, rare_below=1).fit(df)
    x, y = encoder.transform(df), np.log(df["price"])
    params = {"num_leaves": 8, "min_child_samples": 5, "verbose": -1, "seed": 0}
    boosters = {
        "mid": lgb.train(params | {"objective": "regression"}, lgb.Dataset(x, y), 60),
        "low": lgb.train(params | {"objective": "quantile", "alpha": 0.1}, lgb.Dataset(x, y), 60),
        "high": lgb.train(params | {"objective": "quantile", "alpha": 0.9}, lgb.Dataset(x, y), 60),
    }
    return PricePredictor(encoder, boosters, 0.02, {"version": "test-1"})


# --- real PostgreSQL (embedded) with the Supabase roles and our migrations applied ------------

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase" / "migrations"
SUPABASE_ROLES = ("anon", "authenticated", "service_role")


@dataclass(frozen=True)
class Pg:
    admin_dsn: str
    api_dsn: str
    trainer_dsn: str


@pytest.fixture(scope="session")
def pg(tmp_path_factory) -> Pg:
    pgserver = pytest.importorskip("pgserver")
    psycopg = pytest.importorskip("psycopg")
    from psycopg.conninfo import make_conninfo

    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    admin = server.get_uri()
    with psycopg.connect(admin, autocommit=True) as conn:
        for role in SUPABASE_ROLES:  # Supabase provides these; plain Postgres does not
            conn.execute(f"create role {role} nologin")
        for path in sorted(MIGRATIONS.glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
        conn.execute("alter role carprice_api login password 'api-pw'")
        conn.execute("alter role carprice_trainer login password 'trainer-pw'")
    yield Pg(
        admin_dsn=admin,
        api_dsn=make_conninfo(admin, user="carprice_api", password="api-pw"),
        trainer_dsn=make_conninfo(admin, user="carprice_trainer", password="trainer-pw"),
    )
    server.cleanup()


@pytest.fixture
def clean_pg(pg: Pg) -> Pg:
    import psycopg

    with psycopg.connect(pg.admin_dsn, autocommit=True) as conn:
        conn.execute(
            "truncate public.training_run_rows, public.training_runs, public.feedback, "
            "public.raw_requests, public.model_versions, public.monitoring_metrics "
            "restart identity cascade"
        )
    return pg
