# Privacy and data retention

This describes what the service stores, why, for how long, and how to delete it. It is an engineering policy for a hobby
project, **not legal advice**; if the service grows or handles anyone's data commercially, get it reviewed against the law that applies to you
and your users.

## What the service collects
| Data | Where it comes from | Purpose | Stored in | Retention |
|------|--------------------|---------|-----------|-----------|
| Car details of an estimate (make, model, variant, year, mileage, engine, fuel, transmission, assembly, city, registration, colour) | the form | log of predictions: monitoring drift, checking feedback against the estimate, reviewing the model | `raw_requests.features` | **180 days** unless feedback was sent on it (then kept, see below) |
| The estimate (price, range, model version, latency) | computed | same | `raw_requests` | same |
| Random browser id `web-<16 hex>` | generated in the browser, kept in `localStorage` | abuse checks; tying feedback to the estimate it is about | `raw_requests.client_id`, `feedback.client_id` | removed after **120 days** (the feedback window is 90) |
| Feedback: kind, price, link to the estimate | the feedback form | monitoring, calibration, review | `feedback` | kept (no personal data in these fields) |
| Free-text feedback notes | the feedback form | context for review | `feedback.notes` | removed after **90 days** |
| Monitoring metrics | computed | operating the service | `monitoring_metrics` | kept (aggregates only) |

**Not collected:** names, phone numbers, e-mail, plate numbers, accounts, location, device fingerprints, analytics, advertising identifiers.
There are **no cookies**. The web app makes no requests to third parties.

Honest caveats:
- The car details and an exact mileage can describe a specific car. They are not tied to a person, but someone who knows the car
  could recognise it. That is why unreferenced logs are deleted after six months.
- The notes field warns users not to enter personal details, but users can type anything; that is why notes expire after 90 days.
- **IP addresses**: the application does not store them. Its rate limiter keeps them in memory only (cleared on restart) and logs a salted hash. The
  hosting providers' own request logs (Render, Vercel, Supabase, AWS, GitHub) can include addresses under *their* retention terms — read theirs.

## Who else sees data
Render (API logs and traffic), Vercel (serving the web app), Supabase (the database), AWS S3 (model files and listing batches, no user data), GitHub
(code; Actions logs show job output, which contains aggregate counts, never user records; alert issues contain metric values only).
The listing data in the training set was scraped from public PakWheels listings; see `docs/retraining.md` about its terms of use.

## Retention in practice
- `supabase/migrations/20261108000000_retention.sql` adds `public.purge_old_data(requests_days, client_id_days, notes_days, dry_run)`;
  `.github/workflows/retention.yml` runs it **monthly** (`uv run --group api python training/run_retention.py`). A manual run defaults to a **dry run**
  that only counts. The pipeline database role cannot delete or update these tables directly; the function is the one controlled way, and it
  refuses periods under 30 days.
- Requests that have feedback are kept as long as the feedback exists, because the review and calibration jobs read their features. The browser id
  is removed from them after 120 days either way.
- Feedback rows (price, kind, ratio) stay. They contain no personal data once the id and note are gone.
- Applying it 🔑: apply the migration, set the `retrain` environment's `TRAINER_DATABASE_URL` (already needed by the other jobs), then run the workflow once with *dry run*, read
  the counts in the run summary, then run it for real (or wait for the schedule).
- Change a period: edit the defaults in `training/run_retention.py` (and this table, and the footer text in `web/src/App.tsx`).

## Deleting one person's data on request 🔑
Visitors have no account, so they can only be identified by the random id in their browser (`localStorage` key `carprice.client_id`) —
ask them to read it from the browser's developer tools — or by a request id (`req_…`) from their estimate. In the Supabase SQL editor, as `postgres`:
```sql
-- by browser id (feedback first: it references the request)
delete from public.feedback     where client_id = '<web-id>';
delete from public.raw_requests where client_id = '<web-id>';
-- or by request id
delete from public.feedback     where request_id = 'req_<id>';
delete from public.raw_requests where request_id = 'req_<id>';
```
This does not change a model that was already trained on listing data (that contains no user data) and does not affect the aggregates in `monitoring_metrics`.
Note it in a private log (date, what was deleted).

## Not done / decisions for you
- A longer-form privacy notice page for the website (the footer is a summary).
- A contact address for requests.
- Whether to log estimates at all: turning logging off (`STORE=memory`) removes all of the above at the cost of feedback and monitoring.
