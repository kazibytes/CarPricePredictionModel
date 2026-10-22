# Deploy checklist (Phase 6)

Do the steps **in this order**. Everything marked 🔑 needs your own accounts or credentials; those
steps are instructions only — nothing here has been run against a real AWS, Render or Supabase
account. Never paste access keys into chat, issues or git; keep them in a password manager.

| Piece | Where | Cost |
|-------|-------|------|
| Model files | S3, private bucket, `ap-southeast-1` | cents per month |
| API | Render free web service, `singapore` | free (sleeps when idle) |
| Database | Supabase free, `ap-southeast-1` | free |
| Budget alarm | AWS Budgets | free |

Co-locating everything in Singapore keeps latency low for users in Pakistan and between the services.

---

## 0. Accounts and safety 🔑
1. AWS root user: turn on **MFA**, and never create root access keys.
2. Create an IAM admin user for yourself (IAM → Users → attach `AdministratorAccess`, MFA on) and give
   the AWS CLI v2 an access key for it: `aws configure --profile carprice-admin`.
3. Open **Billing → Credits** and note your balance and expiry date. Credits expire, and they hide
   spend until they run out — which is why the budget below measures *gross* usage.

## 1. Budget alarm — before creating anything else 🔑
```bash
aws cloudformation deploy --profile carprice-admin --region us-east-1 \
  --stack-name carprice-budget --template-file infra/aws/budget.yaml \
  --parameter-overrides AlertEmail=you@example.com MonthlyLimitUsd=25
```
Alerts (email) at 20%, 50% and 100% of actual spend and when the forecast passes 100%. The expected
bill for this project is well under USD 5 a month, so any alert means something is wrong.

Then, in the console (5 minutes, free):
- **Billing → Billing preferences**: enable *Free Tier usage alerts* and *Invoice delivery by email*.
- **Cost Management → Cost Explorer**: enable it (first use takes ~24 h to populate).
- **Cost Management → Cost Anomaly Detection → Create monitor** (AWS services, individual alerts to
  your email, threshold USD 5).
- Check the confirmation emails (and spam) and mark the sender as trusted.

Limits you should know: AWS Budgets **cannot stop** spending and its numbers lag by up to a day. It is
an early warning, not a cap. Look at *Billing → Bills* and *Cost Explorer (group by service)* once a
week while the project is new.

## 2. Storage stack (bucket + two IAM users) 🔑
Pick a globally unique bucket name, e.g. `carprice-models-<initials>-<random>`.
```bash
aws cloudformation deploy --profile carprice-admin --region ap-southeast-1 \
  --stack-name carprice-storage --template-file infra/aws/storage.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides BucketName=<your-bucket-name>
```
Creates a private bucket (all public access blocked, encryption on, versioning on, HTTPS-only, old
versions expire after 90 days, **retained** if you delete the stack) and:

| IAM user | Can do | Used by |
|----------|--------|---------|
| `carprice-api-reader` | `s3:GetObject` on `models/*` only | the Render service |
| `carprice-publisher` | put/get on `models/*` and `datasets/*`, list; **no delete** | you now, the GitHub Actions retrain job in Phase 8 |

## 3. Access keys 🔑 (secrets — handle with care)
Access keys are deliberately not in the template, so they never end up in CloudFormation.
```bash
aws iam create-access-key --profile carprice-admin --user-name carprice-publisher
aws iam create-access-key --profile carprice-admin --user-name carprice-api-reader
```
Each command prints a `SecretAccessKey` **once**. Save both pairs in your password manager straight
away, clear your terminal, and store the publisher pair as its own CLI profile:
`aws configure --profile carprice-publisher` (region `ap-southeast-1`). The reader pair goes only into
Render (step 7). Rotate by creating a second key, switching, then deleting the old one
(`aws iam delete-access-key`).

## 4. Publish the model 🔑
The model is already in `artifacts/models/v1.0.0/` (gzip-JSON format; see `docs/model_card.md`).
```bash
export AWS_PROFILE=carprice-publisher            # PowerShell: $env:AWS_PROFILE = "carprice-publisher"
uv run --group api python training/publish_model.py --bucket <bucket> --version v1.0.0 --promote
aws s3 ls s3://<bucket>/models/ --recursive
```
You should see `models/latest.json` and `models/v1.0.0/{model.json.gz,metrics.json,model_card.md,model.sha256}`.
Versions are immutable (re-publishing one is refused), and the pointer is written last.

## 5. Try the S3 path on your machine first 🔑
Using the **reader** keys, exactly as Render will:
```bash
# bash
export MODEL_S3_BUCKET=<bucket> AWS_REGION=ap-southeast-1 \
       AWS_ACCESS_KEY_ID=<reader-key-id> AWS_SECRET_ACCESS_KEY=<reader-secret> STORE=memory
uv run uvicorn service.main:app --port 8000
```
```powershell
# PowerShell
$env:MODEL_S3_BUCKET="<bucket>"; $env:AWS_REGION="ap-southeast-1"; $env:STORE="memory"
$env:AWS_ACCESS_KEY_ID="<reader-key-id>"; $env:AWS_SECRET_ACCESS_KEY="<reader-secret>"
uv run uvicorn service.main:app --port 8000
```
The log should say `downloaded model v1.0.0` then `loaded model v1.0.0`. In a second terminal:
```bash
python scripts/smoke_test.py http://127.0.0.1:8000
```
(Use `--no-feedback` unless `STORE` points at a database you are happy to write a test row to.)
`AccessDenied` here means the reader policy or key is wrong; `checksum mismatch` means the object in S3
is not the one the pointer describes.

## 6. Database 🔑
Follow `docs/database.md` (Supabase project in `ap-southeast-1`, apply the three migrations, set the two
role passwords, copy the **transaction pooler** URL for `carprice_api`).

## 7. Render 🔑
1. Push the repository to GitHub and merge the work you want deployed into the default branch.
2. Render dashboard → **New + → Blueprint** → select the repo. It reads `render.yaml`
   (Docker, free plan, Singapore, health check `/health`).
3. Fill the prompted values:

   | Variable | Value |
   |----------|-------|
   | `MODEL_S3_BUCKET` | your bucket name |
   | `AWS_REGION` | `ap-southeast-1` |
   | `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | the **api-reader** pair (never the publisher's) |
   | `DATABASE_URL` | the `carprice_api` pooler URL from step 6 |
   | `CORS_ORIGINS` | `http://localhost:5173` for now; replace with the Vercel origin in step 10 |

   `ADMIN_TOKEN` is generated for you — copy it from the service's *Environment* tab for admin calls. If you replace it,
   use 24+ random characters: the service refuses to start with a shorter one.

   Operations (rollback, rotation, backups, the load test) are in `docs/RUNBOOK.md`. The monthly *Data retention*
   workflow needs the same `TRAINER_DATABASE_URL` secret as the other pipeline jobs (`docs/privacy.md`).
4. First deploy takes several minutes (Docker build). In the logs look for `downloaded model v1.0.0` and
   `loaded model v1.0.0`. If `/health` stays 503 the deploy is marked failed — read the log line above it.

## 8. Verify the deployment
```bash
python scripts/smoke_test.py https://<service>.onrender.com --admin-token <ADMIN_TOKEN>
```
It checks health, `/meta`, a prediction, input validation, feedback (stored once, a second attempt
refused) and that `/admin` is closed without the token. Then open the Supabase table editor: one row in
`raw_requests` and one in `feedback`. Delete the test rows afterwards (SQL editor, as the `postgres` role).

### 8b. Check how the service sees visitors (abuse protection) 🔑
```bash
curl -H "X-Admin-Token: <ADMIN_TOKEN>" https://<service>.onrender.com/admin/whoami
```
`client_key` must be **your own public IP**. If it is a shared address instead, adjust `TRUSTED_PROXY_HOPS`
(`docs/hardening.md`) before sharing the site: otherwise all visitors would share one rate-limit budget.

## 9. Keep-alive
Free Render services sleep after ~15 minutes without traffic; the next request waits about a minute while
the container boots and re-downloads the model. In GitHub: *Settings → Secrets and variables → Actions →
Variables → New repository variable* `API_URL` = `https://<service>.onrender.com`. The workflow
`keepalive.yml` then pings `/health` every 10 minutes. (GitHub pauses scheduled workflows after 60 days of
no repository activity; cron-job.org is an alternative.) One always-on free service uses ~720 of the
750 free instance-hours in a month, so do not add a second one.

## 10. Web front-end on Vercel 🔑
1. vercel.com → **Add New → Project** → import the GitHub repo.
2. **Root Directory: `web`** (Vercel then picks up `web/vercel.json`; the framework is detected as Vite).
3. Environment variable `VITE_API_URL` = `https://<service>.onrender.com` (no trailing slash). It is baked in
   at build time and is public by design — never put a secret in a `VITE_` variable.
4. Deploy, then copy the site's URL (e.g. `https://carprice-xyz.vercel.app`).
5. **Back on Render → Environment**: set `CORS_ORIGINS` to exactly that origin (scheme + host, no path, no
   trailing slash; comma-separate to allow several, e.g. a custom domain). Save — Render redeploys.
6. Open the Vercel URL on your phone and a laptop: the form should load (first load may say the server is
   waking up), an estimate should appear, and feedback should say "Thank you". If the form shows an error
   instead, open the browser console: a CORS message means step 5 is wrong or has not finished deploying.
7. Vercel preview deployments get their own URLs; they will not be allowed by CORS unless you add them, which
   is the safe default.

---

## Releasing, rolling back, rotating

**New model** (manual until Phase 8 automates it): train → `training/sanity_check.py` passes →
```bash
uv run --group api python training/publish_model.py --bucket <bucket> --version v1.1.0          # upload
uv run --group api python training/publish_model.py --bucket <bucket> --version v1.1.0 --promote # go live
curl -X POST https://<service>.onrender.com/admin/reload-model -H "X-Admin-Token: <ADMIN_TOKEN>"
```
**Roll back** (nothing is deleted, only the pointer moves):
```bash
uv run --group api python training/publish_model.py --bucket <bucket> --version v1.0.0 --pointer-only
curl -X POST https://<service>.onrender.com/admin/reload-model -H "X-Admin-Token: <ADMIN_TOKEN>"
```
The service verifies the sha256 in the pointer before loading anything, and a failed reload keeps the
current model serving.

**Weekly cost check (first month):** Billing → Bills; Cost Explorer grouped by service. Expected: S3
storage of a few tens of MB and a handful of requests — cents. Anything else (EC2, NAT gateway, data
transfer, other regions) means a resource was created by mistake; find and delete it.

## What was and was not verified
- ✅ `cfn-lint` finds nothing in `infra/aws/*.yaml` (offline schema check).
- ✅ The S3 layer (publish, pointer, checksum, cache, rollback, reload, tampered pointers/objects) is
  tested against an in-memory S3 (`moto`), and the real 12 MB model was published to a local
  S3-compatible server and served end to end by the runtime-only dependency set, including the smoke test.
- ❌ Nothing has been run against real AWS, Render or Supabase, and the IAM policies and budget have not
  been applied. Expect to fix small things on first contact (an IAM permission, a pooler string).
- ❌ `render.yaml` has not been validated by Render and the Dockerfile has not been built locally (no
  Docker here); the CI `docker` job builds it on your first push.
- ❌ No rate limiting yet: `/predict` and `/feedback` are public. Free-tier limits bound the damage, but
  add per-IP limits (Phase 10) before sharing the URL widely.
