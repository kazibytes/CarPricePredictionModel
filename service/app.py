"""FastAPI application factory."""

from __future__ import annotations

import json
import logging
import math
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from carprice.encoding import RARE
from carprice.market import PRICE_STEP, Market
from carprice.predictor import PricePredictor
from carprice.schema import Assembly, CarInput, FuelType, Transmission
from service.confidence import confidence_for
from service.config import Settings
from service.model_source import ModelProvider, S3ModelProvider, load_with_retry, make_provider
from service.netutil import anonymise, client_key
from service.ratelimit import Decision, RateLimiter
from service.schemas import (
    AdminStats,
    Factor,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    InsightsResponse,
    MetaResponse,
    ModelInfo,
    PredictRequest,
    PredictResponse,
    ReloadResponse,
    SimilarStats,
    YearPoint,
)
from service.security import BodySizeLimitMiddleware, SecurityHeadersMiddleware
from service.store import DuplicateFeedback, Store, make_store
from service.watcher import PointerWatcher

log = logging.getLogger("carprice.api")
API_VERSION = "0.1.0"
UNAVAILABLE = "Storage is temporarily unavailable; please retry shortly."


class ModelHolder:
    """Thread-safe reference to the serving model, swappable without restarting."""

    def __init__(self, predictor: PricePredictor | None = None) -> None:
        self._lock = threading.Lock()
        self._predictor = predictor

    def get(self) -> PricePredictor | None:
        with self._lock:
            return self._predictor

    def swap(self, predictor: PricePredictor) -> PricePredictor | None:
        with self._lock:
            old, self._predictor = self._predictor, predictor
            return old


def round_band(low: float, mid: float, high: float, step: int) -> tuple[int, int, int]:
    """Round to `step` PKR for display, widening the band so that low <= mid <= high holds."""
    if step <= 1:
        return math.floor(low), round(mid), math.ceil(high)
    return (
        int(math.floor(low / step) * step),
        int(round(mid / step) * step),
        int(math.ceil(high / step) * step),
    )


def load_market(path: Path | None) -> Market | None:
    """The market facts file, or None (the estimate then simply comes without them)."""
    if path is None:
        return None
    try:
        return Market(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError):
        log.exception("could not load market data from %s; continuing without it", path)
        return None


def prediction_extras(
    model: PricePredictor, market: Market | None, car: CarInput, price: int
) -> dict:
    """What moved the price, the year trend and similar listings. Never fails the estimate."""
    extras: dict = {}
    try:
        explained = model.explain(car)
        effects = sorted(
            (
                (field, int(round(value / PRICE_STEP) * PRICE_STEP))
                for field, value in explained["effects"].items()
            ),
            key=lambda item: -abs(item[1]),
        )
        extras["factors"] = [Factor(field=f, effect_pkr=v) for f, v in effects if v != 0]
        extras["typical_price"] = int(round(explained["typical_price"] / PRICE_STEP) * PRICE_STEP)
    except Exception:  # noqa: BLE001 - an explanation is a nicety, the price is the product
        log.exception("could not explain a prediction")
    if market is not None:
        canonical = model.canonicalize(car)
        key = f"{canonical.make} {canonical.model_name}"
        extras["year_trend"] = [
            YearPoint(**p) for p in market.year_trend(key, canonical.model_year)
        ]
        similar = market.similar(key, canonical.model_year)
        extras["similar"] = SimilarStats(**similar) if similar else None
    return extras


def build_meta(predictor: PricePredictor) -> MetaResponse:
    vocab = predictor.encoder.vocab
    makes = sorted((m for m in vocab["make"] if m != RARE), key=str.lower)
    by_length = sorted(makes, key=len, reverse=True)
    models: dict[str, set[str]] = {m: set() for m in makes}
    for make_model in vocab["make_model"]:
        if make_model == RARE:
            continue
        make = next((m for m in by_length if make_model.startswith(m + " ")), None)
        if make:
            models[make].add(make_model[len(make) + 1 :])
    return MetaResponse(
        model_version=predictor.version,
        nominal_range_coverage=float(predictor.metadata.get("nominal_coverage", 0.8)),
        makes=makes,
        models_by_make={m: sorted(v, key=str.lower) for m, v in models.items() if v},
        fuel_types=list(get_args(FuelType)),
        transmissions=list(get_args(Transmission)),
        assemblies=list(get_args(Assembly)),
        cities=sorted((c for c in vocab["city"] if c != RARE), key=str.lower),
        registered_in=sorted(
            (r for r in vocab["registered_in"] if r not in (RARE, "(none)")), key=str.lower
        ),
        model_year_range=(1950, 2026),
        mileage_max_km=999_998,
        engine_capacity_range_cc=(500, 8_500),
        model_info=build_model_info(predictor.metadata),
    )


def build_model_info(metadata: dict) -> ModelInfo:
    point = (metadata.get("metrics") or {}).get("golden_point") or {}
    return ModelInfo(
        trained_on_listings=metadata.get("n_train"),
        typical_error=point.get("mdape"),
        within_10pct=point.get("within_10pct"),
        trained_at=metadata.get("trained_at"),
    )


def _age_days(created_at: str | None) -> float:
    """Age of a stored prediction in days; unknown or unparsable counts as brand new."""
    try:
        created = datetime.fromisoformat(created_at) if created_at else None
    except ValueError:
        created = None
    if created is None:
        return 0.0
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return (datetime.now(UTC) - created).total_seconds() / 86400


def create_app(
    settings: Settings | None = None,
    predictor: PricePredictor | None = None,
    store: Store | None = None,
    provider: ModelProvider | None = None,
    limiter: RateLimiter | None = None,
    market: Market | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    market = market if market is not None else load_market(settings.market_path)
    holder = ModelHolder(predictor)
    provider = provider or make_provider(settings)
    store = store or make_store(settings.store, settings.store_dir, settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if holder.get() is None:
            try:
                holder.swap(
                    load_with_retry(
                        provider, settings.model_load_attempts, settings.model_load_delay_s
                    )
                )
                log.info("loaded model %s", holder.get().version)
            except Exception:  # noqa: BLE001
                log.exception("could not load the model; /health will report 503")
        watcher = None
        if settings.model_poll_seconds > 0 and isinstance(provider, S3ModelProvider):
            watcher = PointerWatcher(provider, holder, settings.model_poll_seconds)
            watcher.start()
        yield
        if watcher:
            watcher.stop()
        close = getattr(store, "close", None)
        if close:
            close()

    app = FastAPI(
        title="Car Price Estimator",
        version=API_VERSION,
        description=(
            "Estimates the **asking price (PKR)** of a used car in Pakistan, with an 80% range, "
            "from PakWheels listing data. Not an appraisal."
        ),
        lifespan=lifespan,
    )
    app.state.settings, app.state.holder, app.state.store = settings, holder, store
    app.state.market = market

    limits = settings.rate_limits
    limiter = limiter or RateLimiter(
        limits.rules(), max_keys=limits.max_keys, enabled=limits.enabled
    )
    app.state.limiter = limiter

    def too_many(decision: Decision) -> tuple[dict, dict]:
        wait = decision.retry_after_seconds
        return (
            {"detail": f"Too many requests. Please wait {wait} seconds and try again."},
            {"Retry-After": str(wait)},
        )

    def enforce(pairs: list[tuple[str, str]], label: str = "") -> None:
        decision = limiter.check(pairs, label)
        if not decision.allowed:
            body, headers = too_many(decision)
            raise HTTPException(status_code=429, detail=body["detail"], headers=headers)

    def limited_scope(method: str, path: str) -> str | None:
        """Rate-limit scope of a request (health checks and CORS preflights are not limited)."""
        if method == "POST" and path == "/predict":
            return "predict"
        if method == "POST" and path == "/feedback":
            return "feedback"
        if method == "GET" and path in ("/meta", "/insights"):
            return "meta"
        if path.startswith("/admin"):
            return "admin"
        return None

    # Middleware order: added first = innermost. The limiter runs before the body is read or parsed,
    # CORS wraps it so a browser can read the 429, and security headers wrap everything.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        scope = limited_scope(request.method, request.url.path)
        if scope is None:
            return await call_next(request)
        key = client_key(
            dict(request.headers),
            request.client.host if request.client else None,
            settings.trusted_proxy_hops,
        )
        decision = limiter.check([("global", "*"), (scope, key)], anonymise(key))
        if not decision.allowed:
            body, headers = too_many(decision)
            return JSONResponse(body, status_code=429, headers=headers)
        return await call_next(request)

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After"],
            allow_credentials=False,
        )
    app.add_middleware(SecurityHeadersMiddleware)

    def require_model() -> PricePredictor:
        model = holder.get()
        if model is None:
            raise HTTPException(status_code=503, detail="Model is not loaded yet.")
        return model

    def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
        if settings.admin_token is None:
            raise HTTPException(status_code=404, detail="Not found")
        if x_admin_token is None or not secrets.compare_digest(
            x_admin_token.encode(), settings.admin_token.encode()
        ):
            raise HTTPException(status_code=401, detail="Invalid admin token")

    def save_prediction(record: dict) -> None:
        try:
            store.log_prediction(record)
        except Exception:  # noqa: BLE001 - logging must never break serving
            log.exception("failed to log prediction %s", record.get("request_id"))

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    def health():
        model = holder.get()
        body = HealthResponse(
            status="ok" if model else "model_not_loaded",
            model_loaded=model is not None,
            model_version=model.version if model else None,
        )
        return JSONResponse(body.model_dump(), status_code=200 if model else 503)

    @app.get("/meta", response_model=MetaResponse, tags=["public"])
    def meta(model: PricePredictor = Depends(require_model)):
        return build_meta(model)

    @app.get("/insights", response_model=InsightsResponse, tags=["public"])
    def insights(make: str = Query("ALL", max_length=40), city: str = Query("ALL", max_length=40)):
        if market is None:
            raise HTTPException(status_code=503, detail="Market data is not available.")
        view = market.insights(make, city)
        if view is None:
            raise HTTPException(status_code=404, detail="Not enough listings for this combination.")
        return InsightsResponse(
            **view, period=market.source["period"], listings=market.source["listings"]
        )

    @app.post("/predict", response_model=PredictResponse, tags=["public"])
    def predict(
        body: PredictRequest,
        background: BackgroundTasks,
        model: PricePredictor = Depends(require_model),
    ):
        if body.client_id:
            enforce([("predict_client", f"cid:{body.client_id}")], anonymise(body.client_id))
        car = CarInput(**body.model_dump(exclude={"client_id"}))
        try:
            started = time.perf_counter()
            result = model.predict_one(car)
            latency_ms = round((time.perf_counter() - started) * 1000)
        except Exception:
            log.exception("prediction failed")
            raise HTTPException(status_code=500, detail="Prediction failed.") from None

        low, mid, high = round_band(
            result["price_low"],
            result["predicted_price"],
            result["price_high"],
            settings.price_rounding_pkr,
        )
        request_id = "req_" + uuid.uuid4().hex[:16]
        background.add_task(
            save_prediction,
            {
                "request_id": request_id,
                "client_id": body.client_id,
                "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "model_version": result["model_version"],
                "features": car.model_dump(),
                "latency_ms": latency_ms,
                "predicted_price": result["predicted_price"],
                "price_low": result["price_low"],
                "price_high": result["price_high"],
            },
        )
        extras = prediction_extras(model, market, car, mid)
        return PredictResponse(
            request_id=request_id,
            predicted_price=mid,
            price_low=low,
            price_high=high,
            **extras,
            model_version=result["model_version"],
            confidence=confidence_for(low, mid, high),
            warnings=result["warnings"],
        )

    @app.post("/feedback", response_model=FeedbackResponse, status_code=201, tags=["public"])
    def feedback(body: FeedbackRequest):
        if body.client_id:
            enforce([("feedback_client", f"cid:{body.client_id}")], anonymise(body.client_id))
        try:
            prediction = store.get_prediction(body.request_id)
        except Exception:
            log.exception("store unavailable while reading prediction %s", body.request_id)
            raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
        if prediction is None:
            raise HTTPException(status_code=404, detail="Unknown request_id.")
        owner = prediction.get("client_id")
        if owner and body.client_id and owner != body.client_id:
            # whoever obtained a request id is not necessarily the person who made the estimate
            raise HTTPException(
                status_code=403, detail="This estimate was made by a different client."
            )
        if _age_days(prediction.get("created_at")) > settings.feedback_max_age_days:
            raise HTTPException(
                status_code=410, detail="This estimate is too old to attach feedback to."
            )
        feedback_id = "fb_" + uuid.uuid4().hex[:16]
        record = {
            "feedback_id": feedback_id,
            "request_id": body.request_id,
            "client_id": body.client_id,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "label_type": body.label_type,
            "price_pkr": body.price_pkr,
            "notes": body.notes,
            "model_version": prediction["model_version"],
            "predicted_price": prediction["predicted_price"],
            "ratio_to_prediction": body.price_pkr / prediction["predicted_price"],
            "status": "pending",
        }
        try:
            store.add_feedback(record)
        except DuplicateFeedback:
            raise HTTPException(
                status_code=409, detail="Feedback was already submitted for this request."
            ) from None
        except Exception:
            log.exception("store unavailable while saving feedback for %s", body.request_id)
            raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
        return FeedbackResponse(feedback_id=feedback_id)

    @app.get("/admin/stats", response_model=AdminStats, tags=["admin"])
    def admin_stats(_: None = Depends(require_admin)):
        model = holder.get()
        try:
            counts = store.stats()
        except Exception:
            log.exception("store unavailable while reading stats")
            raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
        return AdminStats(
            model_version=model.version if model else None,
            model_loaded=model is not None,
            rate_limited=dict(limiter.denied),
            **counts,
        )

    @app.get("/admin/whoami", tags=["admin"])
    def admin_whoami(request: Request, _: None = Depends(require_admin)):
        """How the service sees the caller; verifies TRUSTED_PROXY_HOPS after a deploy."""
        headers = dict(request.headers)
        peer = request.client.host if request.client else None
        return {
            "client_key": client_key(headers, peer, settings.trusted_proxy_hops),
            "peer": peer,
            "x_forwarded_for": headers.get("x-forwarded-for"),
            "trusted_proxy_hops": settings.trusted_proxy_hops,
        }

    @app.post("/admin/reload-model", response_model=ReloadResponse, tags=["admin"])
    def admin_reload(_: None = Depends(require_admin)):
        try:
            new = provider.load()
        except Exception:
            log.exception("reload failed; keeping current model")
            raise HTTPException(
                status_code=500, detail="Reload failed; the current model is still serving."
            ) from None
        old = holder.swap(new)
        return ReloadResponse(
            previous_version=old.version if old else None, current_version=new.version
        )

    return app
