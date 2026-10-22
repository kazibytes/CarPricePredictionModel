# Monitoring and drift (Phase 9)

A daily GitHub Actions job (`monitor.yml`) reads the last 7 days of live traffic and feedback, scores
them against the model's training data **and** against the previous 28 days of traffic, stores every
number in the `monitoring_metrics` table, publishes a report, and opens a GitHub issue for each metric at
**alert** level (closing it again when the metric recovers). GitHub e-mails the repository's watchers, so
that is the alert channel — no mail server or extra secret.

```
live traffic ─┐                       ┌─► monitoring_metrics (history; view monitoring_latest)
(raw_requests)│   run_monitor.py      ├─► report.md  (workflow run summary)
feedback ─────┼─► PSI, rates, errors ─┼─► report.html (artifact: tables + sparklines, one file)
/health probe ┘                       └─► GitHub issue per alerting metric (opened / commented / closed)
```

## What is measured
| Metric | What it tells you | warn / alert |
|--------|------------------|--------------|
| `psi_week_over_week.<feature>`, `input_drift_max_psi_week_over_week` | has the mix of cars users ask about changed vs the previous 4 weeks? (model year, mileage, engine size, make, fuel, transmission, assembly, city, registered) | PSI ≥ 0.20 / ≥ 0.30 |
| `prediction_psi_week_over_week`, `prediction_median_shift` | have the *prices we predict* shifted? | PSI ≥ 0.20 / ≥ 0.30; shift is info |
| `psi_vs_training.<feature>`, `prediction_psi_vs_training` | how far is live traffic from the training data? | warn ≥ 0.25, **never alerts** (see below) |
| `unknown_make_rate`, `unknown_model_rate` | share of requests the model has no vocabulary for (it falls back to a generic guess) — the clearest "retrain me" signal | ≥ 15% / ≥ 35% |
| `latency_p50_ms`, `latency_p95_ms` | server-side time to answer (not network, not cold start) | p95 ≥ 250 ms / ≥ 750 ms |
| `request_count`, `requests_per_day`, `models_in_window` | volume; which model versions served the window | info |
| `feedback.listing_ask.*`, `feedback.user_estimate.*` | median \|price ÷ our estimate − 1\| and the median ratio (bias) of what users tell us. Listing prices are the label closest to what the model predicts | MdAPE ≥ 20% / 30%; bias outside 0.90–1.10 / 0.80–1.25 |
| `feedback.sale_confirmed.ratio` | confirmed sales ÷ our asking-price estimate (expected ≈ 0.9–0.97) | outside 0.80–1.05 / 0.70–1.15 |
| `api_health`, `serving_version_matches_pointer` | `/health` answers 200 with a model; the served version equals the S3 pointer | down = alert; mismatch = warn |
| `unreadable_request_records` | logged requests that could not be re-read (schema change?) | warn above 5% |

**PSI** (population stability index) compares two distributions over the same bins; below 0.1 is stable, 0.1–0.25
moderate, above 0.25 a large shift. Bins come from the training data's deciles (numeric) and top categories
(categorical).

**Why comparison with training never alerts.** Users do not ask about a random sample of listings — they skew
to newer, popular cars — so live traffic differs from the training data from day one. Paging on that would
cry wolf until it was ignored. The week-over-week comparison asks the useful question: *has something
changed lately?* The training comparison stays in the report as context (and can warn).

**Too little data is not judged.** Fewer than 200 requests in the window (or in the baseline), or fewer than 30
feedback rows of a kind, gives `insufficient` instead of a number that would be mostly noise; the report says
so. A new or quiet service will show this for a while.

## Reading an alert (first checks)
| Alert | Look at | Usual cause → action |
|-------|---------|---------------------|
| `unknown_make_rate` / `unknown_model_rate` | which makes/models appear in `raw_requests.features` but not in `/meta` | new cars on the road, or a launch/promotion bringing new users → add listings for them and retrain (Phase 8) |
| `input_drift…week_over_week` (which feature is in the details) | the feature's distribution over the weeks | a campaign, a bot, or a UI change (e.g. a default value) → check traffic first; retrain only if real users changed |
| `prediction_psi…` with stable inputs | model version change (`models_in_window`) | a promoted model predicts differently — expected after promotion |
| `feedback.*.bias_ratio` / `mdape` | the rows behind it (`status = 'accepted'`) and their `client_id`s | market moved (retrain with fresh listings), or one client skewing the median (review rules, `docs/retraining.md`) |
| `latency_p95_ms` | Render instance size/CPU, model size, concurrent load | upgrade the plan or shrink the model |
| `api_health` | Render dashboard and logs; the keep-alive workflow history | model failed to load (S3 access, checksum), service crashed, or Render outage |
| `serving_version_matches_pointer` | `MODEL_POLL_SECONDS`, service logs | the API has not picked up a promotion yet, or rejected the model (look for "was rejected" in its log) |

## One-time setup 🔑 (needs your accounts; none of it has been done for you)
1. **Apply the new migration** `supabase/migrations/20261101000000_monitoring.sql` (adds `raw_requests.latency_ms`,
   the `monitoring_metrics` table with row level security, and the `monitoring_latest` view) — `supabase db push`
   or paste it into the SQL editor after the first three. Redeploy the API so it starts recording latency.
2. The job reuses the **`retrain` environment** from Phase 8: its variables `AWS_REGION`, `S3_BUCKET`,
   `AWS_RETRAIN_ROLE_ARN` and the secret `TRAINER_DATABASE_URL`. Also set the repository variable `API_URL`
   (already used by the keep-alive workflow) so the job can probe `/health`.
3. Nothing else: the workflow's own token opens the issues (`issues: write`) and creates the
   `monitoring-alert` label. Watch the repository (Watch → Custom → Issues) to get the e-mails.
4. **Try it**: Actions → *Monitor* → *Run workflow*; read the run summary and the `monitor-report` artifact.

A useful side effect: the daily query keeps the free Supabase project from pausing after a week of inactivity.

## Where to look without GitHub
```sql
select metric, value, status, computed_at from monitoring_latest order by status desc, metric;   -- right now
select computed_at, value from monitoring_metrics where metric = 'unknown_make_rate' order by 1 desc limit 30;
```

## Not covered (on purpose or not yet)
- **Spend anomalies** are AWS Budgets' job (`infra/aws/budget.yaml`, `docs/deploy.md` step 1).
- **Error rate**: failed requests are not stored, so a 5xx rate is not measured; `/health` failing is.
- **Uptime history**: the keep-alive workflow pings every 10 minutes and a failing run e-mails you; the monitor
  adds one probe per day, not a continuous record.
- **Accuracy per segment** from feedback needs far more feedback than a small service collects.
- **Cold-start latency** is invisible to the server-side timer.
- Alerts depend on a human watching GitHub notifications; there is no pager.

## Verification status
- ✅ Tests (`tests/test_monitoring.py`, `tests/test_monitor_pipeline.py`, 44 in all): PSI maths, every metric family and
  its thresholds, a whole run on simulated traffic (quiet week, drifted week, unknown cars + slow answers, no traffic,
  too little data, API down, stale model, unreadable records), the database source and writer on a real PostgreSQL
  with our roles, the GitHub issue lifecycle (open once, comment while it persists, close on recovery, ignore
  warnings/PRs/foreign issues) against a fake GitHub API, the reports (HTML escapes metric names and fetches nothing),
  the health probe, and the CLI. `actionlint` finds nothing in `monitor.yml`.
- ✅ **A dry run with the real champion and real cars** on an embedded PostgreSQL with the migrations: reference =
  the 39,651-row training pool rebuilt from the base export; four weeks of baseline traffic (1,200 requests) plus a
  week of 300 requests, all sampled from real listings, then the same week replaced by 300 requests for recent
  imported cars with 20% unfamiliar makes.
  - Normal week: **ok** — week-over-week input PSI 0.08, prediction PSI 0.03, unknown makes 0%, p95 86 ms, no alerts.
  - Drifted week: **alert** — week-over-week input PSI 6.2 (worst: `assembly`, then `model_year` 5.7, `mileage` 1.7),
    prediction PSI 2.0, unknown makes 15%.
  - That run exposed a design flaw: every feature alerted separately (nine issues for one event). Per-feature rows now only
    warn and the **aggregate** metric alerts, naming the top three drifting features in its details.
  - 72 metric rows over 2 runs were stored; `monitoring_latest` showed exactly the two alerting metrics.
- ❌ Not run: the GitHub workflow, a real issue being opened, real traffic (the service has none yet), the new migration on
  a real Supabase project. With little traffic most drift metrics will read `insufficient` for a while.
- ⚠ Thresholds (PSI 0.20/0.30, unknown 15%/35%, latency 250/750 ms, feedback bands) are conventional starting points,
  not tuned to this service; expect to adjust them after a few weeks of real traffic.
