"""How much to trust one estimate, as a label (the apps show it next to the price).

The model gives a price range that covers 80% of comparable listings. A narrow range means the
model has seen many similar cars; a wide one means a thin or unusual corner of the market.
Measured on the 6,749 held-out listings of model v2.1.0 (docs/retrain_2026.md),
the median error was:

    range narrower than 17% of the price   (28% of estimates)   ->  3.2%   "high"
    between 17% and 30%                    (43% of estimates)   ->  5.6%   "medium"
    wider than 30%                         (29% of estimates)   -> 10.6%   "low"

It is a label, not a probability. Re-measure the two limits when the model is retrained.
"""

from __future__ import annotations

from typing import Literal

Confidence = Literal["high", "medium", "low"]

HIGH_UP_TO_RELATIVE_WIDTH = 0.17
MEDIUM_UP_TO_RELATIVE_WIDTH = 0.30


def confidence_for(low: float, mid: float, high: float) -> Confidence:
    """From the displayed range: (high - low) relative to the price."""
    if mid <= 0:
        return "low"
    width = (high - low) / mid
    if width <= HIGH_UP_TO_RELATIVE_WIDTH:
        return "high"
    if width <= MEDIUM_UP_TO_RELATIVE_WIDTH:
        return "medium"
    return "low"
