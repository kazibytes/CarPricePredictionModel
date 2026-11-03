"""Request schema for a price estimate (the contract the API and the apps share)."""

from __future__ import annotations

from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from carprice.cleaning import color_group

FuelType = Literal[
    "Petrol", "Diesel", "Hybrid", "CNG", "LPG", "PHEV", "REEV", "Electric", "Unknown"
]
Transmission = Literal["Automatic", "Manual"]
Assembly = Literal["Local", "Imported"]


class CarInput(BaseModel):
    make: str = Field(min_length=1, max_length=40, examples=["Toyota"])
    model_name: str = Field(min_length=1, max_length=40, examples=["Corolla"])
    variant: str = Field(default="", max_length=80, examples=["Altis Grande 1.8"])
    model_year: int = Field(ge=1950, le=2026, examples=[2018])
    mileage: int = Field(ge=0, le=999_998, description="Odometer, km", examples=[65_000])
    engine_capacity: int | None = Field(
        default=None, ge=500, le=8_500, description="cc; omit for EVs / unknown"
    )
    fuel_type: FuelType = "Petrol"
    transmission: Transmission
    assembly: Assembly
    city: str = Field(min_length=1, max_length=60, examples=["Lahore"])
    registered_in: str | None = Field(
        default=None, max_length=60, description="Registration city/province; omit if unregistered"
    )
    color: str = Field(default="", max_length=40)

    @field_validator("make", "model_name", "city", "registered_in", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value


def to_frame(cars: list[CarInput]) -> pd.DataFrame:
    """Rows in the clean-data schema, ready for `build_features`."""
    rows = []
    for car in cars:
        rows.append(
            {
                "make": car.make,
                "model_name": car.model_name,
                "variant": car.variant.strip(),
                "model_year": car.model_year,
                "mileage": car.mileage,
                "engine_capacity": car.engine_capacity,
                "fuel_type": car.fuel_type,
                "transmission": car.transmission,
                "assembly": car.assembly,
                "city": car.city.title(),
                "is_registered": car.registered_in is not None,
                "registered_in": car.registered_in.title() if car.registered_in else None,
                "color_group": color_group(car.color),
            }
        )
    frame = pd.DataFrame(rows)
    frame["engine_capacity"] = frame["engine_capacity"].astype("Int64")
    frame["model_year"] = frame["model_year"].astype("Int64")
    return frame
