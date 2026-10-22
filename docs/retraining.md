# Retraining pipeline (Phase 8)

A weekly GitHub Actions workflow decides whether there is enough new data, trains a **candidate**,
tests it against the model in production, and — only if it clearly passes **and you approve** — publishes
it. Nothing reaches users without a human click.

```
 weekly cron / manual
        │
   ┌────▼────┐   not enough new listings → stop (cheap, ~1 min)
   │  check  │
   └────┬────┘
        │ enough
   ┌────▼────────────────────────────────────────────────────────┐   credentials: read-only AWS role
   │ retrain   S1 select → S2 validate → S3 snapshot → S4 train   │   (+ DB role to review feedback)
   │           → S5 gate (candidate vs champion, same golden set) │   publishes NOTHING
   └────┬────────────────────────────────────────────────────────┘
        │ gate passed
   ┌────▼────┐   environment `production` → required reviewer must click Approve
   │ promote │   S6: upload model + data snapshot → move models/latest.json → registry
   └────┬────┘   (the only job whose AWS role can write to S3)
        │
   running API notices the new pointer within MODEL_POLL_SECONDS (300 s) and swaps models live
```

## What feeds the model
| Source | Used for | Why |
|--------|----------|-----|
| The original PakWheels export (`datasets/…csv`, in git) | training | the base data |
| **New listing batches** in `s3://<bucket>/datasets/listings/*.csv` | training | same quantity as the labels (asking prices), so they can be mixed in safely |
| User **feedback** (`feedback` table) | review, monitoring, sale-vs-ask calibration — **not training** | a sale price or a guess is a different quantity from an asking price; mixing them would bend the model |

**Batch format:** a CSV with exactly the original export's columns (`title, price, city, model, mileage,
fuel_type, transmission, registered, color, assembly, engine_capacity, post_date`; dates as `m/d/YYYY`).
Add a new file for each collection; never edit or overwrite one (a batch is identified by its content
hash, so an edited file looks like a brand-new batch). Re-listed cars are de-duplicated across batches
(the latest listing wins). The scraper that produces batches is **not** part of this repo — read
PakWheels' terms of use and `robots.txt` before writing one, throttle it, and do not redistribute the data.

## The stages
| | Does | Guarantees |
|-|------|-----------|
| **check** | counts listings in batches the champion was not trained on (matched by hash); runs when ≥ `min_new_rows` (default 3,000) or when forced | cheap; a quiet week costs one minute |
| **S1/S2 listings** | base + all batches → `carprice.cleaning` (dedup, placeholder/fake mileage, year conflicts, outliers, …) | bad rows are quarantined with a reason, never silently dropped; an unreadable or wrong-shaped batch is reported and skipped, not fatal |
| **S2 feedback** | pending rows reviewed by `carprice.feedback_review`: implausible ratio to our estimate, floods, repeated values, low trust → `accepted` / `quarantined` / `rejected` in the database | idempotent: only `pending` rows are touched; the DB role can change nothing but the review columns |
| **S3 snapshot** | cleaned train pool + golden set written as Parquet with content hashes | the golden set **never** includes training rows: membership is a hash of the listing, so an existing listing never changes side when data is added |
| **S4 train** | the champion's own hyper-parameters, 3 LightGBM models (point, P10, P90), 5-fold grouped CV picks rounds, conformal calibration of the range; listings weighted by recency (half-life 180 days) | reproducible: same inputs → same model |
| **S5 gate** | candidate vs champion on the same golden set (table below) | **fails closed**: any failed check, or any crash, means "do not promote" |
| **S6 promote** | upload data snapshot + model files, **move `latest.json` (commit point)**, then registry → champion | safe to re-run after a partial failure; refuses a candidate that was altered after gating or a version that already exists with different content |

## The gate
All must pass:
| Check | Rule |
|-------|------|
| not worse than the champion | upper 95% bound (paired bootstrap) of the change in median error ≤ +0.2 pts |
| **clearly** better than the champion | the 95% interval of the change in median error lies entirely below zero overall, **or** entirely below zero on newer listings. A gain within noise does not justify switching models (override with `--allow-equal`) |
| not worse on newer listings | same test on golden listings newer than the champion's data, when there are ≥ 200 |
| no segment gets clearly worse | no make / price band / age band (≥ 100 listings) worsens by more than 1.5 pts |
| 80% range still honest | coverage on golden between 76% and 84% |
| behavioural sanity checks | the `carprice.sanity` suite (newer costs more, mileage direction, band order, unseen inputs, reference cars) |
| fast and small | one prediction ≤ 250 ms; file ≤ 60 MB |

## Limits you should know about
- **No time feature.** The model has no notion of *when* a listing was posted. With data from several
  months, recency weights make it lean towards the newest prices, but it cannot learn "prices rose 3%
  this quarter" as a trend, and the golden set mixes periods. If market drift becomes the main error, the
  fix is a time feature (a model change, not a pipeline change). Until then the gate's "newer listings"
  check is the guard against a candidate that is worse on today's market.
- **The golden set grows** with new listings (10% of each batch). Numbers from different runs are not
  strictly comparable; the gate always compares both models on the *same* set within a run.
- **Feedback is not used to train**, so the pipeline only retrains when new listings arrive. Feedback
  reviewed here feeds monitoring (Phase 9) and the calibration figure in the report (confirmed sales vs our
  estimate), which is reporting only — the API does not yet show a "typical sale price".
- The 2024 year-conflict rows and the other known data gaps (`docs/data_contract.md`) carry over.

## One-time setup 🔑 (needs your accounts; nothing here has been done for you)
1. **AWS roles** (after `docs/deploy.md` steps 1–2):
   ```bash
   aws cloudformation deploy --profile carprice-admin --region ap-southeast-1 \
     --stack-name carprice-github-oidc --template-file infra/aws/github-oidc.yaml \
     --capabilities CAPABILITY_NAMED_IAM \
     --parameter-overrides GitHubOwner=<you> GitHubRepo=<repo> BucketName=<bucket>
   ```
   If the account already has a GitHub OIDC provider, add `CreateOidcProvider=false
   ExistingOidcProviderArn=<arn>`. The outputs are the two role ARNs.
2. **GitHub → Settings → Environments**, create two:
   - `retrain` — deployment branches: `master` only. (No reviewers: it runs unattended.)
   - `production` — deployment branches: `master` only, **Required reviewers: you**. This is the manual approval.
3. **Variables** (Settings → Secrets and variables → Actions → Variables):
   | Variable | Where | Value |
   |----------|-------|-------|
   | `AWS_REGION`, `S3_BUCKET` | repository | `ap-southeast-1`, your bucket |
   | `AWS_RETRAIN_ROLE_ARN` | environment `retrain` | `RetrainReadRoleArn` output |
   | `AWS_PROMOTE_ROLE_ARN` | environment `production` | `PromoteRoleArn` output |
   | `API_URL` | environment `production` | `https://<service>.onrender.com` (optional) |
4. **Secrets:** `TRAINER_DATABASE_URL` in both environments (the `carprice_trainer` pooler URL from
   `docs/database.md`; leave it out to skip feedback review), and `ADMIN_TOKEN` in `production` (optional,
   only to ask the API to reload immediately instead of waiting for its poll).
5. Give the Render service `MODEL_POLL_SECONDS=300` (already in `render.yaml`).
6. **First run:** upload a batch, then trigger by hand.
   ```bash
   aws s3 cp new_listings.csv s3://<bucket>/datasets/listings/2026-11-pakwheels.csv --profile carprice-publisher
   ```
   GitHub → Actions → *Retrain model* → *Run workflow* (tick *force* to skip the row threshold). Read the
   report in the run's summary; if the gate passed, open the pending `promote` job and **Approve**.

## Operating it
- **Roll back:** `training/publish_model.py --bucket B --version <old> --pointer-only` (see `docs/deploy.md`);
  the API follows the pointer within `MODEL_POLL_SECONDS`.
- **A run was blocked:** the summary lists the failed checks. Common causes: not enough new data to beat the
  champion (add more), a segment regressed (inspect it), sanity check failed (a real model problem — do not
  loosen the gate to get past it).
- **A run crashed:** `training_runs.outcome = 'failed'` with the error in `details`; the workflow fails.
- **Dry run on your machine, no cloud:**
  ```bash
  uv run --group train python training/run_retrain.py run \
    --champion-file artifacts/models/v1.0.0/model.json.gz \
    --batches-dir path/to/batches --out artifacts/retrain/dryrun --no-db
  ```
- Candidates not promoted are kept as workflow artifacts for 14 days and recorded in `model_versions` as
  `rejected` (version numbers are never reused).

## Verification status
- ✅ Unit and end-to-end tests (synthetic listings): data assembly, feedback review, the gate, training,
  promotion and its refusals, the API following the pointer, and the CLI — against an in-memory S3 (`moto`)
  and a real PostgreSQL with our migrations and roles.
- ✅ `actionlint` finds nothing in `.github/workflows/`; `cfn-lint` finds nothing in `infra/aws/`.
- ✅ **A real dry run** on the real champion (`v1.0.0`) and the real data, with a *simulated* new batch (3,000
  listings re-sampled from the existing cars, dated two months later, +5% prices, new mileages — so it is
  mechanics, not new market information): 50,657 raw rows → 47,048 clean → 42,318 train / 4,730 golden;
  candidate median error 5.24% vs the champion's 5.25% (change −0.02 pts, 95% CI −0.14…+0.13). The first
  version of the gate **passed** this as "better"; that exposed a flaw (a gain inside the noise should not
  trigger a model switch), so the rule now needs the confidence interval to clear zero. Re-evaluated with the
  corrected gate the same candidate is **blocked** on exactly that check; the other six checks pass (range
  coverage 79.8%, six sanity checks, 59 ms, 16.6 MB). That is the behaviour we want: new data that does not
  help does not ship.
- ❌ Not run: the GitHub workflow itself, real AWS credentials/OIDC, the approval click, the real database.
  Expect small first-contact fixes (an IAM permission, an environment variable name).
- ❌ Real new market data has never gone through this: the first real batch is the real test of the
  time-drift limitation described above.
