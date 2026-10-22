# Data contract — cleaned PakWheels listings

Produced by `uv run python training/prepare_data.py` from `datasets/pakwheels_pakistan_automobile_dataset.csv`
(raw sha256 in `data/cleaning_report.json`). Code: `src/carprice/cleaning.py`, `src/carprice/split.py`.

**Label:** `price` (PKR, integer) is the **asking price** from the listing, not a sale price.

## Outputs (`data/`, git-ignored, fully reproducible)

| File | Rows | Purpose |
|------|------|---------|
| `train_pool.parquet` | 39,651 | Everything models may train/tune on (use group K-fold on `listing_group`). |
| `golden_test.parquet` | 4,448 | Frozen hold-out (10% of listing groups). **Never train or tune on it.** Used for model selection reporting and the retrain gate. |
| `quarantine.parquet` | 3,558 | Rejected rows with `quarantine_reason` (and `price_z` for outliers). Review, don't discard. |
| `cleaning_report.json` | – | Counts per rule, split stats, raw/golden hashes. |

## Row accounting (47,657 raw rows)

| Outcome | Rows | Rule |
|---------|------|------|
| kept | 44,099 (92.5%) | |
| `duplicate_older_listing` | 1,622 | Same title+city+mileage+engine+colour re-posted; the latest `post_date` is kept. |
| `mileage_placeholder` | 462 | mileage ≥ 999,999 (site "max"), or ≤ 10 km on a car ≥ 2 years old. |
| `year_conflict` | 376 | Title year ≥ 1990 disagrees with the `model` column. All have title year 2024 (new-model marketing names). |
| `price_outlier` | 84 | Robust z of log(price) vs peers: < −4.5 (absurdly cheap) or > +8 (extreme). |
| `implausible_km_per_year` | 100 | > 60,000 km per year of age. |
| `fake_mileage` | 944 | Typed-in filler of 5+ digits: 123456 (419), 12345 (278), 99999, 111111, 66666, 789456 … |
| engine set to missing (row kept) | 37 + 39 | `engine_capacity` < 500 cc is a placeholder (e.g. EVs listed as 100); and engine size > 3.5× (or < 1/3.5) of the make+model median is a typo (e.g. 6600 for a 660 cc car). |

## Columns

| Column | Type | Notes |
|--------|------|-------|
| `source_row` | int | Row index in the raw CSV (provenance). |
| `title` | str | Raw listing title. |
| `make`, `model_name`, `variant` | str | Heuristic title parse (e.g. `Suzuki` / `Wagon R` / `VXL`). `Range Rover` → make `Land Rover`. 59 makes, ~417 make+model pairs. |
| `model_year` | int | From the title for pre-1990 cars (the site's `model` column bottoms out at 1990, so classics carry a filler there); otherwise the `model` column. |
| `mileage` | int | km. |
| `engine_capacity` | nullable int | cc; missing for placeholders. EVs/unknown must be sent as null by clients. |
| `fuel_type` | str | `Petrol`/`Hybrid`/`Diesel`/`Unknown` (site's "Not Available"). |
| `transmission` | str | `Automatic`/`Manual`. The site only records "Automatic" explicitly; "Not Available" (40% of rows, ~all Mehran/Cultus/Bolan) is mapped to `Manual`. |
| `assembly` | str | `Local`/`Imported`. |
| `city` | str | Listing city, title-cased. 306 values — group the rare ones in feature engineering. |
| `is_registered`, `registered_in` | bool, str | Split of the site's `registered` field (city, province, or "Un-Registered"). |
| `color`, `color_group` | str | Raw colour (800 variants) and a 10-value group. |
| `post_date` | datetime | Only used for dedup ordering. Not a feature. |
| `listing_group` | str | `title|city|colour|engine` — identity used for the golden split and group CV. |
| `price` | int | Label, PKR. |

## Feature sets

`carprice.features.build_features(df, version)`: v1 = the columns above; v2 (current) adds title-token flags (89 tokens frozen in `src/carprice/data/title_tokens.json`, built from the train pool only), displacement parsed from the title, an EV flag (engine size is nulled for EVs), round-mileage and pre-1990 flags.

## Deliberately removed

`price_category`, `mileage_category` (tertiles of the label/mileage — leakage), `vehicle_age`
(post year − model year; recompute from the current year at inference), `post_day_of_week` (noise).

## Known limitations (carry into the model card)

- **Posting window is only 2024-04-06 → 2024-05-09.** There is no temporal signal and a time-based
  hold-out is impossible; the golden split is by listing group. Market drift can only be measured once
  fresh scrapes are added (Phase 8).
- **Asking prices**, which run above sale prices.
- **2024-titled cars are under-represented** (376 `year_conflict` rows quarantined). If the new-car
  segment matters, resolve which year field is authoritative and re-admit them.
- **Classics (< 1990)** are kept but priced by collector value; expect large errors there.
- Title parsing is heuristic; `variant` is free text.
- **Label noise dominates the remaining error:** re-listed identical cars change their asking price by a median 2.7% (55% of them change at all), and the worst predictions are mostly implausible asks (a 1986 Corolla at PKR 7.2M).
