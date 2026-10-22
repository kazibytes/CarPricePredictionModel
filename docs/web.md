# Web front-end (Phase 7)

React 19 + Vite 8 + TypeScript, in `web/`. No UI library, no analytics, no external fonts or scripts:
the production bundle is ~75 kB gzipped and talks only to our own API.

```bash
cd web
npm install
npm run dev        # http://localhost:5173  (needs the API on :8000, see below)
npm test           # 75 tests (vitest + Testing Library)
npm run typecheck
npm run build      # -> web/dist
```
API for development: `uv run uvicorn service.main:app --port 8000` (default `MODEL_PATH`, in-memory store).
The dev server **proxies** `/predict`, `/feedback`, `/meta` and `/health` to it (`DEV_API_URL` overrides the
target), so the browser sees one origin and CORS never gets in the way.

## What the user sees
1. **Form** built from `GET /meta`: make → model dropdown (typed free text is allowed, so cars the model has
   not seen still work and come back with a warning), variant, year, mileage, engine size (optional), fuel,
   transmission, assembly, city, registration ("Not registered" checkbox) and colour (optional).
   Validation mirrors the API limits and puts focus on the first problem. Only filled-in optional fields
   are sent.
2. **Result**: the estimate in rupees *and* lakh/crore, an 80% range bar, any warnings from the model
   (unknown model, pre-1990, no engine size), and a plain statement of what the number is: an **asking price
   from PakWheels listings of April–May 2024**, not a sale price, with no knowledge of condition.
3. **Feedback**: "It sold for" / "I think it is worth" / "I am listing it at" (the API's three
   `label_type`s), a price field that understands `28 lakh`, `2.8m`, `28,00,000`, optional notes with a
   reminder not to include personal details. Duplicate (409), expired (404), storage-down (503) and
   network cases each get their own message; a new estimate resets the form.
4. **Cold start**: the free Render server sleeps and takes ~a minute to wake; the page says so after 4 s
   instead of looking broken, and offers "Try again" if loading fails.

Accessibility: every control has a real `<label>`, errors are `role="alert"` and linked with
`aria-describedby`, the result card takes focus after an estimate (and scrolls into view on phones), the
range bar has a text equivalent, focus rings are visible, and light/dark follow the OS. Layout is
mobile-first (checked at 375 px: no horizontal scroll).

## Privacy
The page stores one random id (`web-<16 hex>`) in `localStorage` and sends it with requests for abuse
checks. There are no cookies, trackers or third-party requests. The footer tells users what is saved and for how long
(`docs/privacy.md`).

## Content-Security-Policy
`web/csp.ts` builds the policy and a Vite plugin (`vite.config.ts`, build only) writes it into `index.html` as a meta tag, with
`connect-src` limited to the origin of `VITE_API_URL`. Scripts are limited to the app's own files. Build with the real API URL set
(`VITE_API_URL=https://… npm run build`) or the page cannot call the API. Meta-tag CSP cannot set `frame-ancestors`; the API's headers cover its own
responses, and Vercel can add the header for the page if you want clickjacking protection there (`vercel.json` headers).

## Contract with the API
`/contract/*.json` holds example requests/responses, including a **real 422 body** recorded from the API.
`tests/test_contract.py` checks the fixtures against the Pydantic models *and* against live responses; the
web tests use the same files as mock responses. Change an endpoint and one of the two suites fails.
`web/src/types.ts` mirrors `service/schemas.py` by hand — update both together.

## Deploy to Vercel 🔑 (needs your Vercel account; see `docs/deploy.md`, step 10)
Root directory `web`, framework Vite (auto-detected), environment variable `VITE_API_URL=https://<service>.onrender.com`.
`web/vercel.json` adds basic security headers. Then add the Vercel origin to `CORS_ORIGINS` on Render.

## Verified / not verified
- ✅ 75 component/unit tests; mutation-checked (breaking the lakh parser or the payload builder fails
  them); type-check and production build clean; run in a real browser against the real API and model:
  estimate (PKR 5.18M for a 2018 Corolla Altis Grande, 65,000 km), range, feedback `201`, mobile layout.
- ⚠ Not tested: Safari/Firefox, screen readers (labels and roles are standard but unlistened), Urdu
  (English only), and the deployed Vercel↔Render path (CORS) — that is the first thing to check after
  deploying.
- No Content-Security-Policy yet (it needs the final API origin); add it after the domains are known.
