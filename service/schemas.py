"""Request/response models of the public API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from carprice.schema import CarInput

ClientId = Field(
    default=None,
    max_length=64,
    pattern=r"^[A-Za-z0-9_\-]+$",
    description="Random per-browser/device id for abuse checks. Never put personal data here.",
    examples=["web-3f9a2c"],
)


class PredictRequest(CarInput):
    client_id: str | None = ClientId


from service.confidence import Confidence  # noqa: E402

FactorField = Literal[
    "model", "year", "mileage", "engine", "transmission", "assembly", "city", "registered", "color"
]


class Factor(BaseModel):
    field: FactorField
    effect_pkr: int = Field(
        description="Rupees this detail adds to (or takes from) the estimate: the estimate with it "
        "minus the estimate without it. Not additive (the model multiplies factors)."
    )


class YearPoint(BaseModel):
    year: int
    median: int = Field(description="Median asking price, PKR")
    n: int


class SimilarStats(BaseModel):
    n: int = Field(
        description="Listings of the same model with a model year within a year of this car's"
    )
    p25: int
    p50: int
    p75: int
    year_from: int
    year_to: int


class PredictResponse(BaseModel):
    request_id: str = Field(examples=["req_8f3a1c0d2b7e4a65"])
    predicted_price: int = Field(description="Estimated asking price, PKR", examples=[2_850_000])
    price_low: int = Field(description="10th percentile of the asking price, PKR")
    price_high: int = Field(description="90th percentile of the asking price, PKR")
    currency: Literal["PKR"] = "PKR"
    price_basis: Literal["asking_price"] = "asking_price"
    model_version: str = Field(examples=["v1.0.0"])
    warnings: list[str] = Field(default_factory=list)
    factors: list[Factor] = Field(
        default_factory=list,
        description="What moved the price, largest effect first. Empty if not worked out.",
    )
    typical_price: int | None = Field(
        default=None, description="The model's starting point: a typical listing, PKR"
    )
    year_trend: list[YearPoint] = Field(
        default_factory=list,
        description="Median asking price by model year for this model (aggregates only)",
    )
    similar: SimilarStats | None = Field(
        default=None, description="Statistics of similar listings; null when there are too few"
    )
    confidence: Confidence = Field(
        description="high / medium / low, from how narrow the range is "
        "(service/confidence.py). A label, not a probability."
    )


class FeedbackRequest(BaseModel):
    request_id: str = Field(pattern=r"^req_[0-9a-f]{16}$", examples=["req_8f3a1c0d2b7e4a65"])
    label_type: Literal["sale_confirmed", "user_estimate", "listing_ask"] = Field(
        description="sale_confirmed = price it actually sold for; user_estimate = what you think "
        "it is worth; listing_ask = price you are listing/listed it at."
    )
    price_pkr: int = Field(ge=100_000, le=500_000_000, examples=[2_700_000])
    notes: str | None = Field(default=None, max_length=500)
    client_id: str | None = ClientId


class FeedbackResponse(BaseModel):
    feedback_id: str
    status: Literal["pending"] = "pending"


class HealthResponse(BaseModel):
    status: Literal["ok", "model_not_loaded"]
    model_loaded: bool
    model_version: str | None = None


class ModelInfo(BaseModel):
    """Facts about the serving model for the About and Home pages.

    A field is null when the model file does not record it.
    """

    trained_on_listings: int | None = Field(
        default=None, description="Listings the model was trained on."
    )
    typical_error: float | None = Field(
        default=None,
        description="Median absolute percentage error on unseen listings, e.g. 0.056.",
    )
    within_10pct: float | None = Field(
        default=None,
        description="Share of unseen listings estimated within 10% of the asking price.",
    )
    trained_at: str | None = None


class MetaResponse(BaseModel):
    model_version: str
    currency: Literal["PKR"] = "PKR"
    price_basis: Literal["asking_price"] = "asking_price"
    nominal_range_coverage: float
    makes: list[str]
    models_by_make: dict[str, list[str]]
    fuel_types: list[str]
    transmissions: list[str]
    assemblies: list[str]
    cities: list[str]
    registered_in: list[str]
    model_year_range: tuple[int, int]
    mileage_max_km: int
    engine_capacity_range_cc: tuple[int, int]
    model_info: ModelInfo = Field(default_factory=ModelInfo)


class InsightsResponse(BaseModel):
    """Market facts for the Insights page: aggregates over PakWheels listings."""

    make: str = Field(description="The filter applied, or ALL")
    city: str = Field(description="The filter applied, or ALL")
    makes: list[str] = Field(description="Makes that can be filtered on")
    cities: list[str] = Field(description="Cities that can be filtered on")
    n: int
    median_price: int
    avg_mileage: int
    automatic_share: float
    by_year: list[tuple[int, int, int]] = Field(description="[model year, median price, listings]")
    by_city: list[tuple[str, int, int]] | None = Field(
        default=None, description="[city, median price, listings]; absent when filtered to one city"
    )
    by_make: list[tuple[str, int]] | None = Field(
        default=None, description="[make, listings]; absent when filtered to one make"
    )
    period: str
    listings: int = Field(description="Listings in the whole data set")


class AdminStats(BaseModel):
    model_version: str | None
    model_loaded: bool
    predictions: int
    feedback: int
    feedback_by_label_type: dict[str, int]
    rate_limited: dict[str, int] = Field(
        default_factory=dict, description="Requests refused since start-up, by scope"
    )


class ReloadResponse(BaseModel):
    previous_version: str | None
    current_version: str
