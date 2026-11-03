# Retraining on the October 2026 scrape (candidate v2.1.0)

First model trained on data scraped by the owner (`datasets/pakwheels_2026.csv`, 73,557 listings posted between
September and October 2026).

**Status: v2.1.0 is the serving model** (published to S3 and promoted by the owner on 2026-11-03, with the two sanity-check waivers below; the
registry in Supabase lists it as champion and v1.0.0 as archived). Roll back with `publish_model.py --version v1.0.0 --pointer-only` (`docs/RUNBOOK.md`).
The model card `docs/model_card.md` still describes v1.0.0: its generator has the 2024 dates built in, so the numbers for v2.1.0 live here.

## The data
| | 2024 dataset (v1.0.0) | 2026 scrape |
|---|---|---|
| rows in / clean | 47,657 / 39,651 train + 4,448 golden | 73,557 / 68,900 (62,151 train + 6,749 golden) |
| transmission | 40% `Not Available` (cleaner treated as Manual) | real Automatic / Manual on every row |
| fuel types | Petrol, Hybrid, Diesel | + CNG, LPG, Electric, PHEV, REEV |
| makes | 34 | 69 after cleaning |
| extra columns | none | `make`, `version`, `body_type`, `ad_id`, `url`, `scraped_at`, `flags` (not used as features) |

Cleaning (`training/prepare_data.py --raw datasets/pakwheels_2026.csv --out data/2026`) quarantined 4,657 rows: 3,758 re-posts (latest kept), 586 placeholder
mileages, 195 impossible km per year, 75 price outliers, 23 fake mileages, 22 oversized engines. One fix was needed: `engine_capacity` arrives as text with
`Not Available` for electric cars; it is now converted to a number or missing (`tests/test_cleaning.py`).

The golden set was drawn again from the 2026 data with the same stable hash split (seed `carprice-golden-v1`): 6,749 rows, 0 listing groups shared with the training pool.
Raw file sha256 `d06d3ed0…56b`.

Price level check: for the same make-model-year, the 2026 median is about 1.02 times the 2024 median overall (0.93 for 2021+ cars, 1.09 for pre-2000), so there was no unit problem.

## Feature set 3
`features.py` measured ages from a fixed 2024 reference, so every 2025 and 2026 car would have had age 0. Feature set 3 is feature set 2 with the reference year 2026;
sets 1 and 2 are unchanged, so the served v1.0.0 model keeps working. (The title-token vocabulary is unchanged. Rebuilding it from the new data is a possible later step.)

## Results (2026 golden set, 6,749 listings never used for training or tuning)
| | MdAPE | within 10% | within 20% | RMSLE | bias (log) |
|---|---|---|---|---|---|
| **v1.0.0** (served, trained on 2024) | 9.25% | 53.4% | 83.6% | 0.176 | -0.030 |
| v2.0.0 (2024's hyperparameters, 2026 data) | 5.74% | 70.5% | 90.4% | 0.134 | +0.001 |
| **v2.1.0** (hyperparameters re-tuned, 40 Optuna trials, CV only) | **5.63%** | **71.6%** | **90.6%** | **0.132** | +0.001 |

Cross-validation on the training pool: 5.34% MdAPE for v2.1.0 (5.5% before tuning). For reference, v1.0.0 scored 5.1% on its own 2024 golden set, so the 2026 market is
a little harder (more makes, EVs and hybrids), but v1.0.0 is clearly out of date: it under-predicts by about 3% and misses by more than 10% on nearly half of the listings.

Price range (P10 to P90, conformal): 78.9% of golden prices fall inside the nominal 80% band; median relative width 22.5%. The weakest segments are cars over 20 years old (band coverage 76%),
cars under 1M PKR and the "other makes" group, which is where data is thinnest.

Promotion gate (`carprice.gate`), v2.1.0 against v1.0.0 on the 2026 golden set: paired-bootstrap change in median error -3.6 points (95% CI -3.9 to -3.4); no make, price band or age band gets worse;
coverage 0.789 is within 0.76 to 0.84; 52 ms per prediction; 11.6 MB. **The one failure is the behavioural sanity suite (two of six checks).**

## The two sanity-check failures
| Check | What happens | What the data says |
|---|---|---|
| higher mileage costs less | A 2016 Toyota Corolla / Honda City is priced about 10-15% higher at 50,000 km than at 10,000 km, then falls normally | 10,000 km on a ten-year-old car is rare and often wrong in the data; the model follows a few odd listings. The check's probe sits exactly there. |
| city changes price only slightly (cap 30%) | Largest spread 32% (Karachi lowest, Islamabad highest) for the Suzuki Mehran | In the 2026 data the Mehran really is about 18% below its median in Karachi and 6% above in Islamabad (a 30% spread). The cap was set from the 2024 data. |

Monotone constraints (`training/experiment_constraints.py`, CV only, 2026 data) make the mileage check pass but cost about 0.3 points of MdAPE (5.3% to 5.6%) and 1.3 points of within-10%, and the city check still fails (31% to 39%).
This matches the earlier model-card conclusion that constraints cost more accuracy than they are worth.

The checks were not changed and the model was not tuned against them. **Whether to ship v2.1.0 with these two documented waivers, ship a constrained variant, or retune the checks to the 2026 data is the owner's decision.**

## Rollout checks (live, after promotion)
The API reported `v2.1.0` within five minutes; `/meta` lists the five new fuel types. Nine test estimates (Corolla, Civic, Alto, Aqua, Yaris, Mehran on CNG, Sportage, Prado, BYD Atto 3)
landed within a few percent of what the segment medians in the data imply, allowing for trim and mileage. The electric car got the 'rare or unknown model' warning and a wide range (5.9M to 12.3M).

## What was needed before it could serve (done)
- The API validates against `/meta`: fuel types (Petrol/Hybrid/Diesel), makes and model lists come from the training data, so serving v2.1.0 widens them automatically, but the web form and the `schema.py` enums must be checked for the new fuels (CNG, LPG, Electric, PHEV, REEV).
- Electric cars have only 14 usable rows: estimates for them should carry a "thin data" warning.
- Publishing needs the publisher credentials (`docs/deploy.md`, step 4); promotion changes what the live site serves.
- Reproduce: `CARPRICE_DATA_DIR=data/2026 CARPRICE_ARTIFACTS_DIR=artifacts/2026`, then `run_lightgbm.py`, `tune_lightgbm.py --features 3`, `train_final.py --version v2.1.0` (see `training/common.py`).
