# Phase 11: Android app (plan)

A native Kotlin / Jetpack Compose client for the **same API** the web app uses. No backend work is planned: `/meta`, `/predict`
and `/feedback` already do what the app needs, and the abuse protection from Phase 10 covers mobile traffic with one change (below).
The app lives in its own repository, `D:\AndroidProjects\CarPricePrediction` (package `com.ai.carpricepredictionapp`, minSdk 29,
targetSdk 37, Compose + Material 3 already set up, no commits yet). This document stays here because the contract it depends on lives here.

## Scope

**v1, in:** the prediction form, the estimate with its range, the feedback flow, friendly handling of every API error, a feedback queue that
survives being offline, light/dark theme, accessibility basics (TalkBack labels, font scaling, 48 dp targets).

**v1, out** (decide later): Urdu / RTL strings (`supportsRtl` is already on, so strings should come from resources from day one), saving a history of
estimates on the device, push notifications, sign-in, tablets, a Play Store public release.

**Not possible offline:** getting an estimate. The model lives on the server, so offline means "cannot estimate right now, retry".
What *can* work offline: the form (using the last `/meta` it cached) and feedback.

## Decisions (and why)

| Topic | Choice | Reason |
|-------|--------|--------|
| API client | Hand-written DTOs and a thin Retrofit/OkHttp interface with kotlinx.serialization, **not** a generated OpenAPI client | Four endpoints. A generator adds a build step and a large dependency; the contract fixtures below catch drift just as well. |
| Contract safety | Copy `contract/*.json` into the app's unit-test resources (a Gradle sync task, or a copied folder with a CI check that it matches) and parse each with the DTOs | Python and web tests already share these files; this makes Android the third consumer. |
| Architecture | Single module; `data` (API, queue), `domain` (small models, validation), `ui` (Compose screens + ViewModels, `StateFlow`) | Enough structure to test; no multi-module overhead. |
| DI | Manual (an `AppContainer` in the `Application`) | Hilt is not worth it for this size. |
| Local storage | DataStore for the random id and the cached `/meta`; Room for the feedback queue | Small, supported, testable. |
| Background work | WorkManager (network-constrained, exponential backoff) to flush the feedback queue | Survives process death and reboots. |
| Network security | HTTPS only; `cleartextTrafficPermitted=false`; API origin from a `BuildConfig` field per build type | The API is public and has no key; never put a secret in the APK. |
| Timeouts | 90 s total for the first call, with a visible "server is waking up" state | Render's free instance sleeps and takes about a minute to wake. Same rule as the web app. |
| Identity | A random `app-<16 hex>` id kept in DataStore, sent as `client_id` | The API accepts `[A-Za-z0-9_-]`, up to 64 characters. Same abuse-check and feedback-ownership role as the web id. |
| Analytics / crash reporting | None in v1 | Keeps the privacy statement identical to the web app's (`docs/privacy.md`) and the Play data-safety form trivial. Add crash reporting later only if you want it, and then say so in the policy. |

## Behaviour to match (from `web/src/api.ts`)

| API result | What the user sees |
|------------|--------------------|
| network error / timeout | "Cannot reach the server. It may be waking up; try again." Estimate: retry. Feedback: queued automatically. |
| `422` | field-level messages on the form (the `loc[-1]` field name maps to the input) |
| `429` | "Too many requests, try again in N seconds" (`Retry-After`); the button is disabled for that time |
| `403` (feedback for another client's estimate) | "This estimate was made on another device." Not retried, not queued. |
| `410` (estimate older than 90 days) | "This estimate is too old for feedback." Not retried, not queued. |
| `409` (feedback already sent) | treated as success for the queue (remove the item) |
| `503` | "The service is not ready", retry later |

A queued feedback item keeps the `request_id`, label type, price and note, and is dropped after the same 90 days the server allows.

## Status
- **M1 done** (API client, error mapping, contract-fixture and MockWebServer tests, opt-in live smoke test).
- **M2 done** (form and estimate screens, view model, validation, waking-up notice, rate-limit countdown): 52 JVM tests, 9 on-device UI tests (Pixel 6 emulator, Android 17), and a real estimate fetched from the deployed API.
- **M3 done** (feedback card under the estimate: three price kinds, lakh/crore price parsing, note, error handling as in the web app): 68 JVM tests, 17 on-device UI tests, and a real feedback row sent from the emulator to the deployed API (then deleted, it was test data).
- **M4 done** (offline): the last dropdown lists are kept and shown at once, even with no connection; feedback that cannot be sent is saved in a private file and delivered by WorkManager when a connection returns (oldest first, once each; 409 counts as delivered; permanent refusals and items older than 90 days are dropped). 96 JVM tests, 24 on-device tests, and an airplane-mode run on the emulator (queued, survived an app restart, delivered about 10 s after reconnecting, one row, then deleted).
- **M5 done** (polish): the result page names the car the price is for; form, result and feedback draft survive rotation and the system destroying the app (SavedStateHandle); About and privacy screen (retention periods, the device id for deletion requests); headings and field-error semantics for screen readers with automated accessibility checks; large-font layout fixed; placeholder app icon. 107 JVM tests, 33 on-device tests. UI, design, screens and data flow are to be reworked next in a separate chat.
- **Redesign pending**: the owner's handoff (`design/…/design_handoff_askwheels/screenshots/android`) is applied to the web first (`docs/web.md`). The API now also returns `confidence` (high/medium/low) with every estimate and `model_info` in `/meta`; the app ignores unknown fields, so it keeps working, and can show both when its screens are redone.
- Differences from the decisions below: OkHttp directly instead of Retrofit; the random id and the cached `/meta` are kept in SharedPreferences and the feedback queue is one JSON file instead of Room (a handful of items, no queries needed); app backups are switched off so the id and queue stay on the device.
- Build and test here: use Android Studio's bundled JDK (`JAVA_HOME="C:\Program Files\Android\Android Studio\jbr"`), then `./gradlew :app:testDebugUnitTest` and, with an emulator running, `./gradlew :app:connectedDebugAndroidTest`.

## Milestones

| # | Milestone | Done when |
|---|-----------|-----------|
| M1 | **Skeleton + contract**: DTOs, API interface, error mapping, contract-fixture tests, `MockWebServer` tests for 200/422/429/403/409/410/503 and timeouts | `./gradlew test` green; every fixture in `contract/` parses |
| M2 | **Form + estimate**: `/meta`-driven pickers (make → model chain, year range, mileage, city), validation, estimate screen with the range and the "asking-price estimate" wording | works against the live API on an emulator; Compose UI tests for the form |
| M3 | **Feedback**: the three label types, price input in PKR with grouping, note field with the privacy hint, 90-day rule | feedback row appears in Supabase from the app |
| M4 | **Offline**: cached `/meta`, Room queue, WorkManager flush, airplane-mode test | a feedback sent offline arrives after reconnecting, exactly once (the server's `409` makes retries safe) |
| M5 | **Polish**: dark theme, TalkBack pass, font scale 200%, rotation/process death, privacy screen, app icon | manual checklist done on a real phone |
| M6 | **Release build**: R8 on (already enabled), signed release APK / AAB, internal testing track | installable from a Play internal-test link (needs your account) |

Each milestone is committed separately, with tests, in the app repository. M1 to M3 are the minimum for something usable.

## Risks and mitigations

- **Shared mobile addresses.** Pakistani mobile carriers put many users behind one public IP (carrier-grade NAT). The per-address limit
  (`RATE_PREDICT_PER_MIN=30`, `…_PER_HOUR=400`) is shared by everyone on that address, so a few active users on one carrier could be refused. Before a wider
  rollout: raise those two limits on Render (the global ceiling `RATE_GLOBAL_PER_MIN` still protects the instance), keep `client_id` limits as they are,
  and watch `rate_limited` in `/admin/stats`. The app already shows a friendly wait message, so a refusal is not a crash.
- **Cold start.** The first request after idle takes about a minute. Call `/health` when the app opens, with the waking-up state, so the user's real first
  estimate is fast. The existing keep-alive workflow helps but is not guaranteed.
- **Lost or reinstalled app = new id.** Feedback for an old estimate from the previous install is refused with `403`; acceptable, the message explains it.
- **Contract drift.** If the API changes a field, the contract fixtures change in this repository first and the Android tests fail until the DTOs match.
- **Newest toolchain** (AGP 9.4, targetSdk 37, Compose BOM 2026.02): if a library does not support it yet, pin one version down and note it here.

## What I need from you (🔑)

- **Nothing for M1 to M5**: it builds and tests on this machine against the live API (`https://carprice-api-1b4e.onrender.com`). An emulator or a USB-connected phone
  is needed for M2 onwards; Android Studio's emulator is fine.
- **For M6**: a Google Play developer account (a one-time registration fee, currently about USD 25; please check the current price), and you generate and
  keep the upload keystore (I will give the exact steps; the keystore and its passwords never go in git or in this chat).
- **A privacy policy URL** for the Play listing: `docs/privacy.md` can be published as a page, and the app version of the table gets one extra row (`app-…` id, same retention).

## Order of work

M1 → M2 → M3 are one stretch (a usable app). Then M4, M5. M6 whenever the Play account exists. At every step the web app keeps working: the API is not
changed, except raising the two per-address limits if carrier sharing shows up in `rate_limited`.
