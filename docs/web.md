# Web front-end: AskWheels

React 19 + Vite 8 + TypeScript, in `web/`. No UI library, no analytics, no external fonts or scripts: the fonts (Geist and
Geist Mono) are bundled from npm, so the site makes no request to anyone but our own API. About 80 kB of JavaScript gzipped.

```bash
cd web
npm install
npm run dev        # http://localhost:5173  (needs the API on :8000, see below)
npm test           # 139 tests (vitest + Testing Library)
npm run typecheck
npm run build      # -> web/dist
```
API for development: `uv run uvicorn service.main:app --port 8000` with `MODEL_PATH` pointing at a model file. The dev server
**proxies** `/predict`, `/feedback`, `/meta` and `/health` to it (`DEV_API_URL` overrides the target), so the browser sees one
origin and CORS never gets in the way.

## The design
The 2026-11 redesign follows `design/…/design_handoff_askwheels/` (README, tokens and eight screens per platform; the
folder is the owner's handoff and is not committed). Tokens live at the top of `web/src/styles.css`: ink `#121212`, teal
`#0f766e` only for the estimate and positive signals, Geist for text and Geist Mono for every number, pill buttons,
thin dividers instead of cards. One light theme (the handoff has no dark one).

## Pages (hash routes: `#/estimate` etc., so no server rewrites are needed)
| Route | What it is |
|-------|------------|
| `#/` Home | The mark, the headline, one black "Estimate a price" button, three **real** numbers from `/meta` (listings learned from, typical error, share within 10%) and the popular makes. Shows dashes, never invented numbers, until the server answers. |
| `#/estimate` | The form from `GET /meta`: make and model (typed text is fine; the model copes with unknown cars), optional variant, year, mileage, city, registered in (or "Not registered"), optional engine capacity and colour; segmented controls for engine type (Petrol, Diesel, Hybrid, CNG and an "Other…" list for LPG, plug-in, range-extender and electric), transmission and assembly. Transmission and assembly have **no silent default**: the user chooses. Validation mirrors the API limits and moves focus to the first problem. |
| `#/result` | The car, the price in South Asian grouping (`PKR 54,50,000`) and in lacs, a **High / Medium / Low** confidence label, the range bar, notes from the model, what the number is (an asking price from PakWheels listings of September–October 2026), the measured answer time, model version, and the feedback card. Actions: Edit inputs, Compare, Save to history. |
| `#/compare` | Two cars side by side: pick the second one by estimating it or from saved estimates; a sentence with the price difference and a spec table with the differing values in bold. |
| `#/history` | Estimates saved **in this browser** (`localStorage`, at most 50): search, sort, compare, remove, clear. There are no accounts. |
| `#/about` | How it works, the model facts from `/meta`, how to read the confidence label, the privacy statement. |

| `#/insights` | Market at a glance from `GET /insights`: filter by make and city; median price, average mileage, automatic share, median price by city, median price by model year, listings by make. Combinations with too few listings say so instead of showing a number. |

The result page also shows, when the server sends them: **What moved the price** (`factors`: the effect of each detail in PKR, "estimate with minus
estimate without", so the lines do not add up), **Price by model year** (`year_trend`) and **Similar listings** (`similar`: statistics of the same model
within one model year, never individual listings). An older server without these fields simply gets a page without those sections.

Not built (in the handoff): **Sign in**. See "What the handoff asks for that does not exist yet" below.

## Market data
`service/data/market.json` holds aggregates only (medians and quartiles by model and year, a make × city cube; cells under 30 listings are dropped,
prices rounded to PKR 1,000), made by `python training/make_market.py` from the training data and committed with the service. Regenerate it
whenever the data or model is refreshed; `tests/test_market.py` checks its period matches `DATA_PERIOD` in `web/src/lib/data.ts`. `MARKET_PATH` overrides the
file; set it empty to run without market data (estimates still work, the extra sections are just absent).

## Confidence label
The design shows "91% confidence". The model gives an 80% price range, not a per-car probability, so the label is derived
on the server from how narrow the range is (`service/confidence.py`; the web only displays it). Measured on 6,749 unseen listings
of model v2.1.0: a range under 17% of the price means a median error of about 3% (**High**), 17% to 30% about 6% (**Medium**),
over 30% about 11% (**Low**). The About page says so. Re-measure the two limits when the model is retrained.
An older server that does not send the label simply gets a page without it.

## What the handoff asks for that does not exist yet
| Handoff item | What it needs | Status |
|--------------|---------------|--------|
| "Total inference time / results evaluated / operations performed" | Home and About show real numbers instead: listings learned from, typical error, share within 10%; the result shows the measured answer time | done |
| "91% confidence" | see above | done (label) |
| Sign in, History across devices | accounts (Supabase Auth), new privacy and retention rules | not built: History is per browser |
| What moved the price | per-input contributions from the model (LightGBM `pred_contrib`, grouped into the form's fields) and an API field | done (`factors`) |
| Price by model year | a median-price-by-year series per model in the API | done (`year_trend`) |
| Similar listings | statistics of comparable listings (not individual scraped rows, by decision) | done (`similar`) |
| Market insights | aggregated medians by city, year and make from the training data, served as static JSON | done (`/insights`) |
| Variant | the handoff's form has no variant field; it is kept (optional) because it makes the estimate noticeably better | deviation |

## Accessibility
Every control has a real `<label>`; errors are `role="alert"` and linked with `aria-describedby`; segmented controls are groups of
buttons with `aria-pressed`; the page title changes per route and the result price takes focus when it appears; a skip link; the
range bar has a text equivalent; visible focus rings; below 900 px the navigation collapses behind a Menu button; no animation
except what the OS asks for.

## Privacy
One random id (`web-<16 hex>`) in `localStorage` is sent with requests for abuse checks, and saved estimates stay in
`localStorage`. There are no cookies, trackers or third-party requests. The About page states what is saved and for how long
(`docs/privacy.md`).

## Content-Security-Policy
`web/csp.ts` builds the policy and a Vite plugin (`vite.config.ts`, build only) writes it into `index.html` as a meta tag, with
`connect-src` limited to the origin of `VITE_API_URL`; fonts and images only from the site itself. Build with the real API URL set
(`VITE_API_URL=https://… npm run build`) or the page cannot call the API. Checked on the production build: no violations.

## Contract with the API
`/contract/*.json` holds example requests and responses, including a **real 422 body**. `tests/test_contract.py` checks the fixtures
against the Pydantic models *and* live responses; the web tests use the same files as mock responses (`confidence` and `model_info`
are in them). `web/src/types.ts` mirrors `service/schemas.py` by hand: update both together.

## Deploy to Vercel
Root directory `web`, framework Vite, environment variable `VITE_API_URL=https://<service>.onrender.com`. `web/vercel.json` adds
security headers. The site and the API deploy separately: the web app tolerates an API that predates a field (no label, dashes
for the model facts), so either can go first.

## Verified / not verified
- ✅ 139 web tests and 406 Python tests; type-check and production build clean; every screen compared with the handoff screenshots
  in a real browser against the real API and model (desktop and phone width); the production build runs under the enforced
  Content-Security-Policy with the bundled fonts.
- ⚠ Not tested: Safari and Firefox, a screen reader, Urdu (English only), and the Vercel↔Render path after this release (first
  thing to check after deploying).
