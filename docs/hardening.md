# Hardening (Phase 10, part 1: abuse protection)

The API is public: anyone can call `/predict`, `/feedback` and `/meta`. The free Render instance is one small
worker, so the first threat is not a clever attacker but a script that eats the CPU, a flood of junk rows in
the database, or someone guessing the admin token. This part adds the limits and checks below. The rest of
Phase 10 is in `docs/RUNBOOK.md` (operations, backups, load test), `docs/privacy.md` (retention) and
`docs/security.md` (review); the admin token must now be at least 24 characters or the service refuses to start.

## What is enforced
| Protection | Rule (defaults) | Refusal |
|-----------|-----------------|---------|
| Per-address limit on `POST /predict` | burst of 30, then 30/min, and 400/hour | `429` + `Retry-After` |
| Per-address limit on `POST /feedback` | 20/hour and 60/day | `429` |
| Per-address limit on `GET /meta` | 120/min | `429` |
| Admin routes (`/admin/*`), right token or wrong | 20/min per address | `429` — the token cannot be brute-forced |
| Per-`client_id` limit (second key) | predict 30/min, feedback 20/hour | `429` — hopping addresses with one id does not help |
| Whole-instance ceiling (predict + feedback + meta + admin) | 600/min | `429` — protects the single worker |
| Request body size | 16 KB, declared or streamed | `413` |
| Feedback must come from the client that made the estimate | `client_id` on the estimate and on the feedback, when both are present, must match | `403` |
| Feedback on a very old estimate | older than 90 days | `410` |
| One feedback per estimate | database unique constraint | `409` (Phase 5) |
| Response headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`; no `Server:` header | |
| **Never limited** | `/health` (the keep-alive ping and the platform health check), CORS preflights | |

All limits are token buckets (a burst up to the limit, then the average rate) and are set by environment
variables (`.env.example`: `RATE_*`, `MAX_BODY_BYTES`, `FEEDBACK_MAX_AGE_DAYS`, `RATE_LIMIT_ENABLED`).
The limiter runs **before** the request body is read or validated, so a flood of malformed requests is throttled
cheaply instead of being parsed. Measured over real HTTP against the real model with 8 threads hammering one
address: 31 of 80 requests allowed (the 30-request burst plus one refill), 49 refused; a refusal costs about
10 ms while an allowed prediction took ~600 ms under that contention. Other addresses and `/health` were unaffected.

Web app: the 429/403/410 responses are turned into plain messages ("Please wait 42 seconds and try again"),
the form stays usable, and nothing is lost.

## Who is "an address"? (read this before deploying)
Behind a reverse proxy the TCP peer is the proxy, not the user, so the service reads `X-Forwarded-For`. That
header is only partly trustworthy: each proxy **appends** the address it saw, so everything to the *left* of
the entries added by your own proxies was written by the client. The service therefore takes the entry
`TRUSTED_PROXY_HOPS` positions from the **right**, ignores the rest, and falls back to the TCP peer when the
header is missing, too short or malformed. A client that adds fake addresses to the left changes nothing
(tested). IPv6 clients are grouped by `/64`, because one subscriber owns the whole range and could otherwise
rotate through it. Addresses are used in memory only; logs carry a salted short hash.

- Locally and in tests `TRUSTED_PROXY_HOPS=0`: only the TCP peer counts and the header is ignored.
- On Render `render.yaml` sets `3`: measured on the first deploy, `X-Forwarded-For` was `<client>, <Cloudflare edge>,
  <Render internal>` (1 left the shared internal address as the key). Re-verify after platform changes. Call, from your own machine:
  ```bash
  curl -H "X-Admin-Token: <ADMIN_TOKEN>" https://<service>.onrender.com/admin/whoami
  ```
  `client_key` must be **your own public address** (compare with what a "what is my IP" site shows).
  If it shows an address that is not yours and is the same for everybody (a CDN or load balancer), the chain
  is longer than assumed: raise `TRUSTED_PROXY_HOPS` until `client_key` is you. If it is wrong, the failure
  is safe but unpleasant: all visitors share one budget and are refused together.
- Do not set `TRUSTED_PROXY_HOPS` above the real number of proxies; the extra hop lets a client choose its own address.

## Operating it
- **Watch:** `GET /admin/stats` → `rate_limited` (refusals since the last restart, by scope), and the service log
  (`rate limit hit: scope=… client=<hash>`, at most one line per client and scope per minute).
- **Legitimate users refused?** Mobile carriers put many people behind one address (CGNAT), as do campuses and
  offices. If real users hit `429`, raise `RATE_PREDICT_PER_MIN`/`RATE_PREDICT_PER_HOUR` rather than turning the
  limiter off; the global ceiling still protects the instance.
- **Tune** by changing the environment variable on Render (it restarts the service; counters reset).

## What this does not do
- **State is per process.** It resets on restart and is not shared between instances; with more than one
  worker or instance each keeps its own counts (limits multiply). Move the counters to Redis or the database
  before scaling out. Render's free plan is one instance, which is what this assumes.
- **A distributed flood** (many addresses) is held at the global ceiling, which protects the server but also
  turns away real users while it lasts. Real DDoS protection needs a CDN/WAF in front (e.g. Cloudflare, free tier).
- **No bot challenge** (CAPTCHA/Turnstile) on the feedback form. If junk feedback appears despite the limits, add
  one; the review rules (`docs/retraining.md`) already quarantine implausible submissions before they matter.
- **`client_id` is self-declared**, so it only adds friction; the address limits are the real control. Feedback
  binding checks the id only when both the estimate and the feedback carry one.
- Admin endpoints are protected by a long random token over TLS plus the limit above; there is no second factor or IP allow-list.

## Still open in Phase 10
Written, but needing your accounts (see `docs/security.md`, "Only you can do these"): the Supabase backup check and a
restore rehearsal, the load test on the real Render instance, `/admin/whoami`, applying the retention migration, and the
GitHub security settings. The CSP is built in; it takes its API origin from `VITE_API_URL` at build time.

## Verification status
- ✅ 53 tests for the limiter (refill, burst, multiple rules, atomic refusal, bounded memory, thread safety),
  address resolution (spoofed and malformed headers, hop counts, IPv6, mapped IPv4), the middleware (declared and
  chunked bodies) and the API (every limit above, CORS-readable refusals, log privacy, feedback binding/age,
  admin brute force); mutation-checked — trusting the spoofable header or dropping the per-address limit fails
  12 of them. 6 more web tests cover the user-facing messages.
- ✅ Real HTTP flood against the real model (numbers above), including spoofed `X-Forwarded-For` prefixes,
  a 40 KB body (`413`) and the response headers.
- ❌ Not verified: Render's real proxy chain (use `/admin/whoami`), behaviour under real mobile-carrier traffic,
  and anything through Cloudflare or another CDN.
