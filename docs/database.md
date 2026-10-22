# Database (Supabase Postgres)

Schema lives in `supabase/migrations/` (applied in filename order). The API talks to it through
`service/store_supabase.py::SupabaseStore` with **direct SQL** (psycopg), not Supabase's REST API.

## Tables

| Table | Written by | Purpose |
|-------|-----------|---------|
| `raw_requests` | API | One row per `/predict` (features as jsonb, unrounded estimate and P10/P90, model version). **Not** training labels — they contain the model's own output. |
| `feedback` | API inserts; pipeline reviews | What users say the price is. `request_id` is UNIQUE + FK: one feedback per prediction, enforced by the database. `status` starts `pending`; stage S2 of the retraining pipeline sets `accepted` / `quarantined` / `rejected` with a `reason_code` and `trust_score`. |
| `training_runs` | pipeline | One row per retraining attempt (trigger, outcome, snapshot hash, git sha, report URI). |
| `training_run_rows` | pipeline | Which feedback each run consumed. "New data" = accepted feedback not in a *succeeded* run — no timestamp watermarks, so a failed run neither skips nor double-counts rows. |
| `model_versions` | pipeline | Registry. Exactly one `champion` is allowed (partial unique index) and it must carry `approved_at`. |
| `monitoring_metrics` | monitoring job | one row per metric per run (value, status ok/warn/alert/insufficient/info, details); view `monitoring_latest` = newest value of each (Phase 9, migration `20261101000000_monitoring.sql`, which also adds `raw_requests.latency_ms`) |
| views `feedback_quarantine`, `training_candidates` | – | Review queue and the retrain trigger's count. `security_invoker`, so they obey the caller's grants. |

## Security model
- Every table has RLS enabled and **no policy for `anon` / `authenticated`**; their grants are revoked
  too. Supabase exposes `public` over its REST API, so without this the tables would be world-readable
  with the public anon key. The browser/apps never talk to Supabase directly — only to our API.
- `carprice_api` (the API): `insert`+`select` on `raw_requests` and `feedback`, `select` on
  `model_versions`. It cannot update or delete anything.
- `carprice_trainer` (the pipeline): read requests/feedback, update only
  `feedback.status/reason_code/trust_score/reviewed_at`, manage its run log and the registry.
- Both are created `NOLOGIN` by the migration (no secrets in git); you enable them once.
- All of the above is exercised by `tests/test_database.py` on a real PostgreSQL 16 (embedded via
  `pgserver`, so no Docker or install needed; the tests create Supabase's `anon` / `authenticated` /
  `service_role` roles first).

## One-time setup on Supabase
1. Create a project (free tier). Region close to your Render region.
2. Apply the migrations (five files, in order; the last, `20261108000000_retention.sql`, adds `purge_old_data()` — see `docs/privacy.md`) — either `supabase link --project-ref <ref>` then `supabase db push`
   (run `supabase init` first if the repo has no `supabase/config.toml`), or paste the files
   into the SQL editor in order.
3. In the SQL editor set passwords for the two roles (generate long random ones; keep them out of git):
   ```sql
   alter role carprice_api     login password '<generated>';
   alter role carprice_trainer login password '<generated>';
   ```
4. Connection strings: Project → Connect → **Transaction pooler** (port **6543**). Use user
   `carprice_api.<project-ref>`. The direct connection (port 5432) is IPv6-only, which Render's free
   tier cannot reach. Set on Render:
   ```
   STORE=supabase
   DATABASE_URL=postgresql://carprice_api.<ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres
   ```
   The training job (GitHub Actions secret) gets the same string with `carprice_trainer.<ref>`.
5. Smoke test: `POST /predict`, then `POST /feedback`, then `GET /admin/stats` — the counts should be
   1 / 1 and the rows should be visible in the Table Editor.

## Notes and limits
- The pool is small (max 5) because the Supabase free tier allows few connections; the API runs one
  worker. Transaction pooling forbids server-side prepared statements, so `prepare_threshold=None`.
- Free-tier projects pause after a week of inactivity; the keep-alive ping on `/health` does **not**
  touch the database. Real traffic, or a weekly query from the retraining check job, keeps it awake.
- Not yet verified against a real Supabase project (no credentials in this environment) — the first
  deploy is the first time the pooler-specific settings run for real.
- Retention: `raw_requests` grows with every prediction. Decide a retention window (e.g. 12 months,
  keep rows that have feedback) in Phase 10.
