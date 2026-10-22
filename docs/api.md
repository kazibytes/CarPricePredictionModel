# API reference (Phase 4)

Service code: `service/` (FastAPI). Model: `carprice.predictor.PricePredictor`. Interactive docs at
`/docs` (Swagger) and `/openapi.json` when the server is running.

```bash
uv run uvicorn service.main:app --reload          # local, reads .env-style variables from the shell
```

| Variable | Default | Meaning |
|----------|---------|---------|
| `MODEL_PATH` | `artifacts/models/v1.0.0/model.json.gz` | Packaged model file (used when `MODEL_S3_BUCKET` is unset). |
| `MODEL_S3_BUCKET` | unset | Download the model at startup from `s3://<bucket>/<prefix>latest.json` → `…/<version>/model.json.gz` (checksum-verified, cached in `MODEL_CACHE_DIR`). AWS credentials via the standard `AWS_*` variables. |
| `MODEL_S3_PREFIX` | `models/` | Key prefix inside the bucket. |
| `MODEL_POLL_SECONDS` | `0` (off) | With S3: re-read `latest.json` this often and swap to a new model live (promotions and rollbacks). A model that fails to load or answer a test prediction is ignored. |
| `AWS_REGION` | unset | Region of the bucket. |
| `STORE` | `memory` | `memory`, `jsonl` (writes `STORE_DIR/*.jsonl`) or `supabase` (needs `DATABASE_URL`; see `docs/database.md`). |
| `DATABASE_URL` | unset | Postgres connection string of the `carprice_api` role (Supabase pooler, port 6543). |
| `ADMIN_TOKEN` | unset | Enables `/admin/*`; sent as the `X-Admin-Token` header. Unset → those routes return 404. |
| `CORS_ORIGINS` | none | Comma-separated allowed browser origins (e.g. the Vercel URL). |
| `PRICE_ROUNDING_PKR` | `5000` | Displayed prices are rounded to this step (low ↓, high ↑). |

## `GET /health`
`200 {"status":"ok","model_loaded":true,"model_version":"v1.0.0"}`; `503` with `model_not_loaded`
when the model file could not be loaded. Use it for the platform health check and the keep-alive ping.

## `GET /meta`
Everything a client needs to build its form: `makes`, `models_by_make`, `fuel_types`,
`transmissions`, `assemblies`, `cities`, `registered_in`, limits, `model_version`. Values are the
categories the model has seen at least 15 times; other spellings are still accepted and priced with a
warning (unknown make/model).

## `POST /predict`
```json
{
  "make": "Toyota", "model_name": "Corolla", "variant": "Altis Grande 1.8",
  "model_year": 2018, "mileage": 65000, "engine_capacity": 1800,
  "fuel_type": "Petrol", "transmission": "Automatic", "assembly": "Local",
  "city": "Lahore", "registered_in": "Lahore", "color": "White", "client_id": "web-abc123"
}
```
`variant`, `engine_capacity` (omit for EVs/unknown), `fuel_type` (default Petrol), `registered_in`
(omit if unregistered), `color` and `client_id` are optional. Response:
```json
{
  "request_id": "req_0bc87a6c2d1241af",
  "predicted_price": 5280000, "price_low": 4830000, "price_high": 5710000,
  "currency": "PKR", "price_basis": "asking_price",
  "model_version": "v1.0.0", "warnings": []
}
```
`price_low`/`price_high` are the 10th/90th percentiles (80% range). The prediction is logged in the
background with the unrounded values; a logging failure never fails the request. `422` for invalid
input, `503` while the model is not loaded.

## `POST /feedback`
```json
{"request_id": "req_0bc87a6c2d1241af", "label_type": "sale_confirmed", "price_pkr": 6200000,
 "notes": "sold in 2 weeks"}
```
`label_type` ∈ `sale_confirmed` (price it sold for), `user_estimate` (what you think it is worth),
`listing_ask` (price you list it at). `201 {"feedback_id": "fb_…", "status": "pending"}`; `404` for an
unknown `request_id`; `409` if that request already has feedback; `503` if storage is down. The server stores the ratio to the
prediction; the retraining pipeline (Phase 8) validates and quarantines rows before use.

## Admin (`X-Admin-Token`)
- `GET /admin/stats` → model version, prediction/feedback counts, feedback by label type.
- `POST /admin/reload-model` → reloads the model (re-reading the S3 pointer when `MODEL_S3_BUCKET` is set) and swaps it in atomically; on failure the old
  model keeps serving (`500`).

## Container
```bash
docker build -t carprice-api .
docker run -p 8000:8000 -v "$PWD/artifacts/models/v1.0.0:/models:ro" carprice-api
```
The image installs only runtime + API dependencies (no scikit-learn, pyarrow, CatBoost or TensorFlow)
and runs one worker (the model lives in memory). `$PORT` is honoured for Render. The model file is not
baked in: set `MODEL_S3_BUCKET` (+ AWS read-only keys) to download it at startup, or mount a file at `MODEL_PATH`. Deployment steps: `docs/deploy.md`. _The Dockerfile has not been built in the dev
environment (no Docker installed); the dependency set was verified with an equivalent clean
`uv sync --no-default-groups --group api` environment._

## Limits and refusals (Phase 10, `docs/hardening.md`)
`429` + `Retry-After` when an address (or `client_id`) is too fast; `413` for bodies over 16 KB; `403` for
feedback on an estimate another client made; `410` for feedback on an estimate older than 90 days.
`GET /admin/whoami` shows how the service resolves the caller's address (use it to verify `TRUSTED_PROXY_HOPS`);
`/admin/stats` now includes `rate_limited` counts. `/health` is never limited.

## Not yet in place (later phases)
A bot challenge on the feedback form. The legacy `api/` folder (PyCharm scratch files and the old classifier contract that asked
users for the price) is superseded by `service/` and can be deleted.
