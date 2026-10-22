"""Synthetic PakWheels-style raw listings (the original CSV's columns) for pipeline tests."""

import numpy as np
import pandas as pd

CARS = [
    ("Toyota", "Corolla", "GLi 1.3", 1300, 2.6e6),
    ("Honda", "Civic", "VTi Oriel 1.8", 1800, 3.4e6),
    ("Suzuki", "Alto", "VXR", 660, 1.3e6),
    ("Suzuki", "Cultus", "VXRi", 1000, 1.6e6),
]
CITIES = ["Lahore", "Karachi", "Islamabad"]


def raw_listings(
    n: int = 1200,
    seed: int = 0,
    start: str = "2024-04-06",
    days: int = 30,
    price_factor: float = 1.0,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start_ts = pd.Timestamp(start)
    rows = []
    for _ in range(n):
        make, model, variant, cc, base = CARS[rng.integers(len(CARS))]
        year = int(rng.integers(2008, 2024))
        age = 2024 - year
        mileage = int(np.clip(rng.normal(age * 11_000 + 5_000, 8_000), 3_000, 300_000))
        mileage = mileage // 7 * 7 + int(
            rng.integers(0, 7)
        )  # break ties so rows are not duplicates
        price = base * (1 + (year - 2008) * 0.045) * (1 - mileage / 900_000)
        price = int(round(price * price_factor * rng.normal(1, 0.045), -3))
        posted = start_ts + pd.Timedelta(days=int(rng.integers(0, days)))
        registered = rng.choice(
            ["Lahore", "Karachi", "Islamabad", "Un-Registered"], p=[0.4, 0.2, 0.3, 0.1]
        )
        rows.append(
            {
                "title": f"{make} {model} {variant} {year}",
                "price": price,
                "city": rng.choice(CITIES),
                "model": year,
                "mileage": mileage,
                "fuel_type": "Petrol",
                "transmission": rng.choice(["Automatic", "Not Available"]),
                "registered": registered,
                "color": rng.choice(["White", "Silver", "Black"]),
                "assembly": "Local",
                "engine_capacity": cc,
                "post_date": f"{posted.month}/{posted.day}/{posted.year}",
            }
        )
    return pd.DataFrame(rows)
