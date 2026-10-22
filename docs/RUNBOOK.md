# Operations runbook

For whoever runs the service (today: you). Every command here exists in the repo and is the real one.
Steps marked 🔑 need your accounts. `<…>` are values you fill in. If you are reading this during an
incident, go straight to **[Incidents](#incidents)**.

## What runs where
| Piece | Where | Config | Look here when it misbehaves |
|-------|-------|--------|------------------------------|
| API (FastAPI) | Render, Docker, free plan, Singapore | `render.yaml`, env vars in the Render dashboard | Render → Logs; `GET /health`; `GET /admin/stats` |
| Web app | Vercel (`web/`) | `VITE_API_URL` build variable | Vercel → Deployments |
| Database | Supabase Postgres | `supabase/migrations/` | Supabase → Logs / SQL editor; `select * from monitoring_latest` |
| Model files | S3 bucket, `models/latest.json` → `models/<version>/` | `infra/aws/storage.yaml` | `aws s3 ls s3://<bucket>/models/ --recursive` |
| Retraining | GitHub Actions `Retrain model` | environments `retrain`, `production` | Actions tab; `docs/retraining.md` |
| Monitoring | GitHub Actions `Monitor` (daily) | `docs/monitoring.md` | issues labelled `monitoring-alert` |
| Keep-alive | GitHub Actions `Keep API warm` (10 min) | repo variable `API_URL` | Actions tab |
| Retention | GitHub Actions `Data retention` (monthly) | `docs/privacy.md` | Actions tab summary |
| Spend alarm | AWS Budgets | `infra/aws/budget.yaml` | e-mail; Billing console |

## Routine (about 10 minutes a week)
1. **GitHub → Issues**: any open `monitoring-alert` issue? Handle it with `docs/monitoring.md` ("Reading an alert").
2. **GitHub → Actions**: red runs of *Monitor*, *Keep API warm*, *Security checks*, *Data retention*?
3. **AWS → Billing → Bills** (first month: weekly). Expected: cents. Anything else is a mistake: find and delete it.
4. **`GET /admin/stats`** (`X-Admin-Token`): `rate_limited` counts climbing? `feedback` rising?
5. **Pull requests from Dependabot**: merge after CI is green (tests and the weekly security audit run on them).

## Deploy
| What | How |
|------|-----|
| **API code** | Merge to the default branch. Render builds the Docker image and swaps it in when `/health` answers 200 (a failed build or health check leaves the old version running). Watch Render → Events/Logs for `loaded model <version>`. |
| **API configuration** | Render → Environment → change the variable → the service restarts. Rate limits and proxy hops: `docs/hardening.md`. |
| **Web app** | Merge to the default branch; Vercel builds `web/`. Changing `VITE_API_URL` needs a rebuild (Vercel → Redeploy). After the API's origin changes, update `CORS_ORIGINS` on Render too. |
| **Database change** 🔑 | Add a new file `supabase/migrations/<YYYYMMDDHHMMSS>_<name>.sql` (never edit one that was applied), test it (`uv run pytest tests/test_database.py`), then `supabase db push` or paste it into the SQL editor. Deploy API code that depends on it *after* the migration. |
| **A new model** | Train → `uv run python training/sanity_check.py --model <file>` → publish and promote (below). Normally the retraining workflow does this behind an approval. |

After any deploy: `python scripts/smoke_test.py https://<service>.onrender.com --admin-token <ADMIN_TOKEN>`.

## Roll back
| What | How | Takes effect |
|------|-----|--------------|
| **Model** | `uv run --group api python training/publish_model.py --bucket <bucket> --version <old-version> --pointer-only` (publisher credentials, `docs/deploy.md` step 4) | the API follows the pointer within `MODEL_POLL_SECONDS` (300 s); `POST /admin/reload-model` applies it at once |
| **API code** 🔑 | Render → Deploys → pick the last good deploy → *Rollback* (or revert the commit and merge) | ~2 minutes |
| **Web app** 🔑 | Vercel → Deployments → the last good one → *Promote to Production* | seconds |
| **Database migration** | Forward-fix with a new migration. Restoring a backup loses newer data; only do that for corruption (see "Restore"). | |

The registry follows the pointer: after a manual rollback set the champion row to match, so the next retraining run compares
against the right model: `update model_versions set status='archived' where status='champion'; update model_versions set status='champion', approved_at=now(), approved_by='manual rollback' where version='<old-version>';` (SQL editor, as `postgres`).

## Retrain by hand
- **Dry run on your machine** (no cloud, no database):
  `uv run --group train python training/run_retrain.py run --champion-file artifacts/models/v1.0.0/model.json.gz --batches-dir <dir-with-csvs> --out artifacts/retrain/dryrun --no-db` — read `artifacts/retrain/dryrun/report.md`.
- **Real run** 🔑: upload a batch (`aws s3 cp new.csv s3://<bucket>/datasets/listings/<date>-pakwheels.csv`), then GitHub → Actions → *Retrain model* → *Run workflow* (tick *force* to ignore the row threshold). If the gate passes, approve the `promote` job. Details: `docs/retraining.md`.
- A blocked run is normal. Do **not** loosen the gate to get a model through; add data or fix the cause.

## Rotate a credential 🔑
Rotate on a schedule (about every 6 months) and **immediately if one may have leaked**. When in doubt: revoke first, then investigate.

| Credential | Steps | What breaks until you finish |
|------------|-------|------------------------------|
| **`ADMIN_TOKEN`** (Render) | Render → Environment → regenerate/replace (≥ 24 random characters; the service refuses to start with a shorter one) → save (restarts). Update the `ADMIN_TOKEN` secret in the GitHub `production` environment. | admin calls and the optional reload step in *promote* |
| **AWS reader keys** (Render) | `aws iam create-access-key --user-name carprice-api-reader` → put the new pair in Render's `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` → check `loaded model` in the logs → `aws iam delete-access-key --user-name carprice-api-reader --access-key-id <old>` | nothing, if you delete the old key last |
| **AWS publisher keys** | same with `carprice-publisher` and your local `aws configure --profile carprice-publisher` | manual publishing |
| **AWS admin keys** | IAM → your user → create a new key, update `aws configure --profile carprice-admin`, delete the old one. Keep MFA on. | |
| **Database role passwords** | SQL editor: `alter role carprice_api password '<new>';` / `alter role carprice_trainer password '<new>';` → update `DATABASE_URL` on Render (api role) and the secret `TRAINER_DATABASE_URL` in GitHub environments `retrain` and `production` | the API cannot log requests/feedback until Render has the new URL; pipeline jobs fail until GitHub has it |
| **GitHub → AWS (OIDC)** | nothing to rotate: short-lived credentials per run | |
| **Supabase `postgres` password / project keys** | Supabase → Settings → Database / API → reset. The app does not use them (it connects as the two limited roles). | |
| **Render, Vercel, GitHub personal tokens** | revoke in each service's settings and re-create only if something needs them | |

**If a secret was committed or pasted somewhere public:** (1) revoke/rotate it now (table above); (2) run
`uv run python scripts/scan_history.py` to see what else is in the history; (3) deleting the file in a new commit does *not*
remove it — only rewriting history does, and it is already copied, so the rotation is what protects you; (4) check the
provider's activity log (AWS CloudTrail, Supabase logs) for use you did not make.

## Backups and restore 🔑
What matters and where it lives:
| Data | Where | Protected by |
|------|-------|--------------|
| Code, docs, base dataset (`datasets/*.csv`) | git | GitHub |
| Model files | S3 `models/` | bucket versioning (old versions kept 90 days after being replaced) |
| Listing batches | S3 `datasets/listings/` | same |
| Predictions, feedback, metrics | Supabase Postgres | **check your plan**: do not assume the free plan makes backups |
| Local `artifacts/` and `data/` | your machine only | reproducible (`prepare_data.py`, `train_final.py`); the S3 copy of the model is the source of truth |

- **Check what Supabase gives you**: Supabase → Database → Backups. If the plan has none, take your own logical dump monthly
  (it takes a minute): `pg_dump "postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres" --schema=public --no-owner -Fc -f carprice-$(date +%F).dump`
  (the **session** pooler on port 5432; the transaction pooler on 6543 cannot dump). Keep the file somewhere private and encrypted.
- **Practice the restore once, before you need it** (into a throwaway local database, never into production):
  `createdb carprice_restore_test && pg_restore --no-owner -d carprice_restore_test carprice-<date>.dump && psql carprice_restore_test -c "select count(*) from public.raw_requests;"`.
  Write the date you tested here: ________.
- **Restore a deleted or overwritten model**: `aws s3api list-object-versions --bucket <bucket> --prefix models/<version>/model.json.gz` →
  `aws s3api copy-object --bucket <bucket> --key models/<version>/model.json.gz --copy-source "<bucket>/models/<version>/model.json.gz?versionId=<id>"`.
  The pointer carries a checksum, so a wrong file is refused by the API, never served.
- **Supabase project paused** (free tier, after about a week without activity): Supabase dashboard → *Restore project*. The daily
  *Monitor* job normally keeps it awake.

## Incidents
**API not answering / `/health` is 503**
1. Render → Logs. `could not load the model` → check S3 access (reader keys), `models/latest.json` and the checksum message; roll the pointer back if the newest model is bad.
2. Process crashed or out of memory (free plan: 512 MB; normal use is ~200 MB) → Render → *Manual deploy → Restart*; if it repeats, roll the deploy back.
3. Render outage → status page; nothing to do but wait. The web app shows "waking up / try again".

**Estimates look wrong (all of them, or a whole segment)**
Roll the model back (above) first, investigate second. Compare `models_in_window` and `prediction_psi_*` in the latest monitor report.

**Database unavailable**
`/predict` keeps working (logging is best-effort); `/feedback` and `/admin/stats` return 503. Supabase status; paused project? Wrong
`DATABASE_URL` (pooler port 6543, user `carprice_api.<project-ref>`)? Check Render logs for `store unavailable`.

**Many `429`s / a traffic spike** (`/admin/stats` → `rate_limited`; log lines `rate limit hit`)
Real users blocked → raise `RATE_PREDICT_PER_MIN`/`_PER_HOUR`. An attack → leave the limits, and if the global ceiling keeps tripping,
put Cloudflare in front (`docs/hardening.md`). Check `GET /admin/whoami` if everyone seems to share one budget.

**AWS spend alert**
Billing → Cost Explorer → group by *service*, then by *usage type*. Nothing here should cost more than cents: look for an EC2/NAT/data-transfer item
you did not create. Delete it. If you cannot find it, disable the access keys of `carprice-publisher` and `carprice-api-reader` and investigate with CloudTrail.

**A monitoring alert** → `docs/monitoring.md` ("Reading an alert").

**A leaked credential** → "Rotate a credential", the last paragraph.

**GitHub Actions failing** → open the run; most failures are an expired/renamed secret or variable (`docs/retraining.md` setup table), or a Dependabot bump that broke a test.

## Load test
Rate limiting would refuse almost everything from one address, so the test needs limiting **off, temporarily**.
1. 🔑 Render → Environment → add `RATE_LIMIT_ENABLED=false` → save (restarts).
2. `python scripts/load_test.py https://<service>.onrender.com --concurrency 4 --seconds 30` (try 1, 4, 8). Targets: p95 ≤ 300 ms at low concurrency, no errors.
3. 🔑 **Delete `RATE_LIMIT_ENABLED` again** and confirm `GET /admin/stats` works and a burst of requests returns `429`. Do not leave it off.
4. Record the numbers: ________.

Reference from a laptop (single worker, limits off): about 13–15 predictions/s; p95 72 ms with 1 client, 372 ms with 4, 773 ms with 8 —
latency is queueing, because one worker answers one request at a time. Render's free instance has a fraction of a CPU, so expect it to be slower;
the whole-instance ceiling (`RATE_GLOBAL_PER_MIN`, 600/min = 10/s) was set from the laptop figure — lower it if the real instance saturates earlier.
With limits on, refusals cost about 10 ms each (about 740 refusals/s on the same laptop).

## Things only the owner can do
Create/own the AWS, Render, Vercel, Supabase and GitHub accounts and keep MFA on them; approve model promotions; hold the passwords/keys;
decide retention and respond to deletion requests (`docs/privacy.md`).
