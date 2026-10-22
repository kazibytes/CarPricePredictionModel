# Car Price Prediction — Roadmap (Train → Ship → Retrain)

Single source of truth for "what comes next". Work top to bottom. A phase is done only when
its **Exit criteria** are all true. Tick boxes as you go.

## 0. Locked decisions

| # | Decision | Consequence |
|---|----------|-------------|
| D1 | Data = PakWheels **asking prices** (not sale prices) | Product wording: "estimated market asking price". Sale-price feedback is used for *calibration*, not mixed into training (see Phase 8). |
| D2 | Currency = **PKR** | API returns PKR; no FX anywhere. Round to nearest PKR 5,000 for display. |
| D3 | Priority = **quality of predictions** | Benchmark several model families; regression on log(price); give a price *range*, not just a point. |
| D4 | Training runs on **GitHub Actions** (scheduled/manual), not Lambda | Free, 6h limit, 7 GB RAM, easy logs + approval step. Lambda is dropped. S3 stays for artifacts. |
| D5 | One shared Python package used by training **and** API | Prevents train/serve skew. |

## 0.1 Findings from the current code (fix in Phase 1–4)

- `model/car_price_prediction.py` is a **3-class classifier** (`price_category`, one softmax layer), not a price regressor.
- `price_category` is *derived from price* → target leakage if used as a feature. `api/api_endpoints.py` even asks the **user for `price`** and `price_category` as inputs — the API would require the answer to predict the answer.
- API loads `model.joblib`, but training never produces it. Preprocessing (scaler, one-hot columns) is not saved.
- `title` (e.g. "Toyota Sienta 2019") is used as a high-cardinality one-hot; `model` column is actually the **year**; `post_date`, `post_day_of_week`, `color` are weak/noisy; `mileage_category` is derived.
- Random `train_test_split` on scraped listings leaks: the same car re-posted appears in both train and test.
- Dataset is 47,657 rows (not 30k) — use the real number everywhere.

---

## Phase 1 — Repo foundations  _(½ day)_ — ✅ DONE

- [x] Restructure into a package (root `pyproject.toml`, `src/carprice`; legacy `model/`, `api/` left untouched for now; `project_config/` is the TF/WSL environment):
  ```
  src/carprice/        # schema.py, features.py, model.py, predict.py, validate.py
  training/            # retrain.py, stages/, configs/
  api/                 # FastAPI app (imports carprice)
  tests/
  docs/
  ```
- [x] Root `.gitignore`; `uv.lock` kept; Python >=3.12,<3.14. (`.idea/` files are still tracked — untrack when convenient.)
- [x] `ruff`, `pytest`, `pre-commit` config (run `uv run pre-commit install` once) and `.env.example`.
- [x] Decided: `data/` is git-ignored and reproducible from the CSV; hash-named snapshots go to S3 in Phase 6/8. Original dataset decision:: keep CSV out of git history growth → store snapshots in S3 (hash-named), keep only a small sample in repo.
- [x] (optional, later) Rename project/IDE module (`learningtensorflow` → `carprice`) when convenient.

**Exit:** `uv run pytest` and `ruff check` pass; CI workflow (`.github/workflows/ci.yml`) runs them on every push. ✅ (CI not yet seen running — needs first push.)

## Phase 2 — Data audit & cleaning of the base dataset  _(2–3 days)_ — ✅ DONE (see `docs/data_contract.md`)

Goal: a trustworthy `clean_base.parquet` + a frozen **golden test set**.

- [x] Profile every column (nulls, ranges, cardinality, weird values like `registered = "Un-Registered"` vs city, `"Not Available"` transmission).
- [x] Parse `title` → `make`, `model_name`, `variant`, (year is already in `model`; rename to `model_year`).
- [x] **Drop leakage/derived columns** from features: `price_category`, `mileage_category`, `vehicle_age` (recompute from `model_year` & `post_date` if kept), `post_day_of_week`.
- [x] Hard-rule cleaning (log counts removed per rule): year range, mileage 0–1M and plausible for age, engine cc range per fuel type, price floor/ceiling, placeholder prices (e.g. 1, 12345, 111111).
- [x] Statistical outliers: per `(make, model_name, model_year)` group use median/MAD on `log(price)`; **flag, inspect, then drop** — don't drop blindly.
- [x] **Deduplicate re-posts**: key on `(title, city, mileage, engine_capacity, color)` ± price; keep latest.
- [x] Normalize categories (city spelling, `registered` → registered_city / unregistered boolean).
- [x] **Golden test set** (e.g. 10%): split **by group** (duplicate-key group) and, if `post_date` span allows, hold out the **most recent** period. Save with hash; never train on it, never tune on it.
- [x] Write `docs/data_contract.md`: columns, types, allowed ranges, vocab files (`makes.json`, etc.).

**Exit:** `train_pool.parquet` + `golden_test.parquet` exist, reproducible from `uv run python training/prepare_data.py`, cleaning report in `data/cleaning_report.json`. ✅

## Phase 3 — Model development  _(1–2 weeks, the quality phase)_ — ✅ DONE except TF refit + ensemble (optional, later)

Target: `y = log(price)`. Metrics (report all, on CV and golden set): **MdAPE**, MAPE, **% within ±10% / ±20%**, RMSE on log price, plus per-segment (make, price band, age band).

- [x] Baseline 0: median price by `(make, model_name, model_year)` with fallbacks. **Golden MdAPE 7.2%, within-10% 61.7%, within-20% 84.2%.** Anything fancier must beat this.
- [ ] Baseline 1: ridge regression on a clean feature set.
- [x] Contender A (CatBoost, untuned `catboost_v0`): **CV MdAPE 5.7%, golden MdAPE 5.6%, within-10% 71.5%, within-20% 89.3%.** Weak spots: cars > 20y old (13.6%), price < 1M (11.0%), > 10M (8.1%). Best iterations hit 1.7k–2.9k of 3k max → not converged, tune next.
- [x] CatBoost tuning (Optuna, 13 trials, 2 CV folds, no golden): hyperparameters barely matter (best vs untuned: RMSLE 0.1475 vs 0.1476). `catboost_v1` confirmed on 5 folds: CV MdAPE 5.7%, golden 5.6% — same as v0. Gains must come from features/data, not tuning.
- [x] LightGBM (`lightgbm_v0`, 3 s/fold): **CV MdAPE 5.4%, golden 5.3%, within-10% 71.8%, within-20% 89.7%** — best single model so far, and ~100x cheaper to train than CatBoost.
- [x] TF embeddings MLP (`tf_embed_v0`): CV MdAPE 5.5% (best CV RMSLE 0.140) but golden 5.8% / bias −2% — the fixed-epoch refit on the full pool is unstable (best epochs varied 65–179). Next: average the 5 fold models instead of refitting.
- [x] Error analysis (OOF, train pool only; `training/error_analysis.py`) → new cleaning rules (fake mileage like 123456, engine-size typos) and feature set v2 (EV flag, title tokens, title displacement). Re-cleaned data: 39,651 train / 4,448 golden rows. v2 features alone: ~no gain (golden MdAPE 5.2%, within-10% 72.5%) — error is mostly label noise.
- [x] **LightGBM tuned (`lightgbm_v1`, Optuna 60 trials, 5-fold OOF, no golden): CV MdAPE 5.08%, within-10% 73.8%; GOLDEN MdAPE 5.2%, within-10% 73.9%, within-20% 91.0%, RMSLE 0.140.** Winner: Huber loss (alpha 0.13), extra_trees, 26 leaves, ~3.5k rounds at lr 0.04 (`artifacts/lightgbm_v1_params.json`). Current best single model.
- [x] Blend (older, pre-re-clean numbers; `training/blend.py`, weights fit on OOF only): CV MdAPE 5.2%, golden 5.3%, within-10% 72.5%, RMSLE 0.138 — a small gain over LightGBM alone on golden.
- [ ] Contender B: TensorFlow/Keras MLP with **embeddings** for categoricals (keeps your TF learning goal; may win as part of an ensemble).
- [ ] Group K-fold CV (same grouping as golden split); tune with Optuna (budgeted).
- [x] **Uncertainty:** quantile models (P10/P50/P90) or conformal prediction → API returns `price_low / price_mid / price_high`.
- [x] Error analysis: worst 100 predictions, per-segment bias, rare make/model behaviour (fallback to make-level when model unseen).
- [x] Sanity/invariant tests (`carprice.sanity`, `training/sanity_check.py`, `tests/test_model_artifact.py`; thresholds set from measured data effects): newer year ↑ price, lower mileage ↑ price, same car different city small delta.
- [x] Winner: tuned LightGBM (Huber) + P10/P90 quantile models with conformal calibration (golden 80% band covers 79.9%). Monotone constraints tested and rejected (cost ~0.2 pt MdAPE). Model card: `docs/model_card.md`.
- [x] Packaged as one artifact: `artifacts/models/v1.0.0/model.joblib` (encoder + 3 LightGBM boosters + conformal offset + metadata), loaded by `carprice.predictor.PricePredictor`. No separate scaler.

**Exit:** champion `v1` beats baseline 0 by a clear margin on golden set, model card written, artifact loads and predicts in a fresh process via `carprice.predict`.

## Phase 4 — Inference package & API contract  _(2–3 days)_ — ✅ DONE (code in `service/`, docs in `docs/api.md`)

- [x] `carprice.predict.predict(features) -> {low, mid, high, model_version}` — the *only* inference path.
- [x] New request schema (no price, no category fields):
  `make, model_name, variant?, model_year, mileage, fuel_type, transmission, engine_capacity, assembly, city, registered_city/unregistered, color?, client_id`
- [x] Unknown-category handling (graceful fallback + `warnings[]` in response).
- [x] Endpoints: `GET /health`, `GET /meta` (versions, allowed vocab for front-end dropdowns), `POST /predict`, `POST /feedback`, `GET /admin/stats` (auth).
- [x] Response: `predicted_price`, `range`, `currency="PKR"`, `model_version`, `request_id`.
- [x] Model loading from local file now (S3 pointer later, Phase 8). Loaded at startup; `ModelHolder` swaps atomically; `/admin/reload-model`.
- [x] Tests: schema validation and API behaviour (`tests/test_api.py`), reference-car regression via `carprice.sanity`. Latency measured by hand (≈41 ms/request), not yet an automated budget test.
- [x] Dockerfile (runtime + api deps only, no TF/sklearn/pyarrow). `/predict` ≈ 41 ms per request over HTTP locally. ⚠ Image not built here (no Docker installed) — build it once in CI or on a machine with Docker.

**Exit:** all endpoints verified against the real model in a clean runtime-only environment; tests green; OpenAPI generated. `docker build` is verified by the new CI job on first push (not run locally).

## Phase 5 — Supabase schema  _(1–2 days)_ — ✅ DONE (code verified on embedded PostgreSQL 16; **not yet applied to a real Supabase project** — see `docs/database.md`)

Use SQL migrations in `supabase/migrations/` (not click-ops).

- [x] `raw_requests` — one row per prediction (`features jsonb`, unrounded estimate + P10/P90, `model_version`); format and band constraints.
- [x] `feedback` — `request_id` UNIQUE + FK (one feedback per request, enforced by the database), `label_type`, `price_pkr` bounds, `status` (pending/accepted/quarantined/rejected), `reason_code`, `trust_score`.
- [x] Views `feedback_quarantine` and `training_candidates` (accepted, not yet consumed by a *succeeded* run); `training_run_rows(run_id, feedback_id)` for idempotent consumption.
- [x] `model_versions` — registry; a partial unique index allows exactly one `champion`, and a champion must be approved.
- [x] `training_runs` — trigger, outcome, snapshot hash, git sha, report URI.
- [x] RLS on every table with no policy for `anon`/`authenticated` (public keys read nothing). Least-privilege roles `carprice_api` (insert/select only) and `carprice_trainer` (column-limited feedback review, run log, registry), each tested.
- [x] `SupabaseStore` (`service/store_supabase.py`): pooled psycopg, pgbouncer-safe, duplicate feedback → 409, store outage → 503 on `/feedback`/`/admin/stats` while `/predict` keeps serving.
- [x] Async logging in API (background task, never blocks or fails `/predict`) — Phase 4, now persisted.

**Exit:** migrations apply on a clean PostgreSQL with Supabase's roles; `/predict` + `/feedback` write rows end-to-end (tests). Remaining manual step: create the Supabase project, run the migrations, set the two role passwords, set `STORE=supabase` + `DATABASE_URL` (`docs/database.md`).

## Phase 6 — Infrastructure & first deploy  _(2–3 days)_ — 🟡 CODE & CONFIG DONE; the account steps are yours (`docs/deploy.md`)

- [x] Budget alarm as code (`infra/aws/budget.yaml`: gross-spend budget, alerts at 20/50/100% actual + 100% forecast) — **deploy it first**. 🔑 not yet deployed.
- [x] Storage as code (`infra/aws/storage.yaml`): private, encrypted, versioned, HTTPS-only bucket; read-only `carprice-api-reader` and no-delete `carprice-publisher` IAM users; keys created by hand. 🔑 not yet deployed. `cfn-lint` clean.
- [x] S3 layout + pointer: `models/latest.json` → `models/<version>/model.json.gz` (+ metrics, card, sha). `training/publish_model.py` uploads (immutable versions, pointer written last, `--promote`, `--pointer-only` rollback).
- [x] **Download-at-startup** (`service/model_source.py`): pointer validated, sha256-verified, cached by version, atomic file replace, retried on network errors; `/admin/reload-model` re-reads the pointer. Model file format changed to **gzip JSON — no pickle** (a file fetched over the network must not be unpickled); predictions identical to before on all 4,448 golden rows.
- [x] Render blueprint (`render.yaml`, Docker, free, Singapore, `/health`), keep-alive workflow (`keepalive.yml`, needs repo variable `API_URL`), `scripts/smoke_test.py`.
- [ ] 🔑 Run the checklist: budget → bucket → keys → publish → Supabase → Render → smoke test → `API_URL`.
- [ ] CORS to the Vercel domain (Phase 7); **rate limiting per IP / `client_id` still open** (public endpoints) → do before sharing the URL widely.
- [ ] CI/CD: Render auto-deploys the linked branch on push; wire "deploy only after CI passes" when the repo is on GitHub.

**Exit:** public `POST /predict` works from curl, rows land in Supabase, model loaded from the S3 pointer — verified locally with a fake S3 server; real-account verification pending.

## Phase 7 — Web front-end  _(1 week)_ — ✅ BUILT & TESTED (`web/`, `docs/web.md`); 🔑 Vercel deploy pending (`docs/deploy.md` step 10)

- [x] React 19 + Vite 8 + TypeScript; form built from `GET /meta` (make → model suggestions, free text allowed for unseen cars), client-side validation mirroring the API limits.
- [x] Result: estimate in rupees and lakh/crore, 80% range bar, model warnings, and plain "asking price from PakWheels (April–May 2024), not a sale price" wording.
- [x] Feedback UI: sold for / worth / listing at, price field that understands "28 lakh", optional notes with a privacy reminder; 409/404/503/network each handled; resets per estimate.
- [x] Loading, cold-start ("server is waking up"), error + retry, and validation states; light/dark; mobile-first (375 px, no horizontal scroll); keyboard- and screen-reader-friendly markup.
- [x] 75 front-end tests + backend contract tests on shared fixtures (`/contract`, including a recorded real 422). Verified in a real browser against the real model.
- [x] CI job (`web`: typecheck, tests, build); `web/vercel.json`; `VITE_API_URL`.
- [ ] 🔑 Deploy to Vercel and set `CORS_ORIGINS` on Render; then test the deployed pair on a phone.
- [ ] Not done: Urdu, Content-Security-Policy (needs final domains), real-device / Safari / screen-reader testing, rate limiting (Phase 10).

**Exit:** a stranger can get a prediction and submit feedback on mobile and desktop — verified locally; deployed verification pending.

## Phase 8 — Retraining pipeline  _(1–2 weeks)_

Two data streams (this is the key design point):

1. **Fresh listings (primary training data):** periodically re-scrape/refresh PakWheels listings. Same label meaning (asking price) → safe to merge. This keeps the model current with the market. _Check PakWheels ToS/robots, throttle politely, don't redistribute the data._
2. **User feedback (secondary):** `sale_confirmed` rows are used to learn a **calibration ratio** (sale ÷ ask, by segment) shown as "typical sale price ≈ …", and for monitoring real-world error. `user_estimate` is monitoring-only. Do **not** mix sale prices into the asking-price training set unless explicitly weighted and tested.

Pipeline (`training/retrain.py`, stage functions, each idempotent, each writes output + report):

- [ ] **S1 Select** new listings + unconsumed accepted feedback (tracked via `training_run_rows`, not timestamps).
- [ ] **S2 Validate** with the Phase-2 rules as code (`carprice.validate`): schema (pandera), hard rules, group outlier test, dedup, abuse checks for feedback (1 per request, rate/identical-value flags). Failures → `quarantine` with reason codes; mid-score ones await manual `verified`.
- [ ] **S3 Snapshot** merged clean set → `datasets/<sha256>.parquet`; golden set is fixed and excluded.
- [ ] **S4 Train** with the Phase-3 recipe, fixed seeds, log git SHA + snapshot hash + params.
- [ ] **S5 Gate** challenger vs champion on the **same golden set** (+ a rolling "recent data" set): must improve MdAPE, no segment regresses > X%, invariant tests pass, latency/size limits. Fail closed.
- [ ] **S6 Promote:** upload artifact + model card, insert `model_versions` as `candidate`, post report as workflow summary / PR comment. **Manual approval** (GitHub Environment protection) flips it to `champion` and updates `models/latest.json`.
- [ ] API polls `latest.json` every few minutes → atomic swap; optional authenticated `/admin/reload-model` as "check now".
- [ ] Rollback = repoint `latest.json` to previous version (documented, tested once).
- [ ] **Triggers:** weekly *check* job; full train only if (≥ N new validated rows) OR (drift alert) OR manual dispatch.
- [ ] Workflow secrets stored as GitHub Environment secrets; workflow has least-privilege AWS role.

**Exit:** a manual-dispatch run produces a candidate, gate report, approval, live swap, and a verified rollback.

## Phase 9 — Monitoring & drift  _(3–4 days)_

- [ ] Weekly job computes: input drift (PSI per feature vs training snapshot), prediction distribution shift, unknown-category rate, rolling error on `sale_confirmed/user_estimate` feedback, request volume, p95 latency.
- [ ] Write results to a `metrics` table; simple dashboard (Supabase SQL view or small page behind `/admin/stats`).
- [ ] Alerts (GitHub issue or email) on: drift > threshold, error spike, API down, S3/AWS spend anomaly.

**Exit:** a drift alert can be triggered on purpose in a test and reaches you.

## Phase 10 — Hardening  _(ongoing, first pass 3–4 days)_

- [ ] Privacy: no PII; `client_id` random per browser; privacy note on the site; retention policy for `raw_requests`.
- [ ] Abuse: rate limits, request-size limits, bot protection for `/feedback`.
- [ ] Backups: Supabase backups checked; S3 versioning on.
- [ ] Load test `/predict` (a few hundred RPS burst isn't needed — verify Render instance memory/latency).
- [ ] Runbook `docs/RUNBOOK.md`: deploy, rollback, rotate keys, retrain manually, restore.
- [ ] Security review pass (secrets, admin auth, CORS, dependency audit).

## Phase 11 — Android app  _(after web is stable)_

- [ ] Jetpack Compose client over the same API (`/meta`, `/predict`, `/feedback`); reuse OpenAPI to generate the client.
- [ ] Offline-tolerant feedback queue; Play internal testing track.

---

## Operating loop (steady state)

```
weekly   check job → enough new validated data? drift? ──no──► stop
                                  │yes
                          retrain.py (S1..S5) ─► gate fails ─► stop, keep champion, file report
                                  │pass
                      candidate + report ─► you approve ─► champion + latest.json ─► API swaps
monthly  refresh listings, review quarantine, review segment errors, review costs
quarterly re-run model-family benchmark (Phase 3) — a new architecture may beat the incumbent
```

## "What's next?" cheat-sheet

| If you're at… | Next action |
|---------------|-------------|
| Phases 1–7 built | **Finish `docs/deploy.md` (incl. Vercel step 10), then Phase 8: the retraining pipeline** |
| Clean data exists | Phase 3 baseline 0, then CatBoost |
| Winner chosen | Phase 4 `carprice.predict` + API schema |
| API local-green | Phase 5 Supabase migrations → Phase 6 deploy |
| Deployed | Phase 7 web UI with feedback |
| Feedback flowing | Phase 8 pipeline (start by coding S2 validation + S5 gate as tests) |
| Pipeline live | Phase 9 monitoring → Phase 10 hardening → Phase 11 Android |
