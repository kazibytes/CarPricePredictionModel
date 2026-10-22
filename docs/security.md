# Security review

A review of the whole system as built through Phase 10. It lists what was checked, what was found and fixed, what is
protected by which control, and what only you can verify (🔑). Nothing here has been applied to the real accounts yet.

## Scope and method
Code, workflows, migrations and the web build in this repository; the dependency trees; the full git history. Checked by tooling where
tooling exists (so the checks keep running) and by reading otherwise.

| Check | How | Result |
|-------|-----|--------|
| Python dependency vulnerabilities | `pip-audit` on the frozen `uv.lock` export (`security.yml`, weekly and on every dependency change) | clean when reviewed |
| npm dependency vulnerabilities | `npm audit --audit-level=high` after `npm ci --ignore-scripts` (`security.yml`) | clean when reviewed |
| Secrets in the working tree | `tests/test_no_secrets.py` (patterns in `tests/secret_patterns.py`; runs with the normal suite) | clean |
| Secrets in git history | `scripts/scan_history.py` (prints file and pattern name, never the value); `security.yml` runs it with full history | clean when reviewed |
| GitHub Actions supply chain | every third-party action pinned to a full commit SHA with the version in a comment; Dependabot proposes bumps weekly | done for all workflows |
| Workflow permissions | `permissions:` set per workflow; write access only where needed (`monitor`: issues; `retrain`: OIDC token) | done |
| Browser-side injection | CSP injected into the built page (`web/csp.ts`), no inline scripts, no third-party origins | enforced when tested in a real browser |
| Abuse of the API | rate limits, body limit, trusted-proxy address resolution, feedback ownership rules (`docs/hardening.md`) | exercised over real HTTP |
| Database privileges | least-privilege roles, RLS, SECURITY DEFINER function with fixed search path (`tests/test_database.py`, `tests/test_retention.py`) | tested against a real PostgreSQL |

"Clean when reviewed" means clean on the day of the review. The workflows repeat these checks; the results will change as new
advisories are published, which is why they run weekly and not once.

## Findings and what was done
| # | Finding | Severity | Action |
|---|---------|----------|--------|
| 1 | Third-party actions were referenced by tag (`@v4`), which a compromised tag can change under you | medium | pinned to SHAs in `ci`, `keepalive`, `monitor`, `retrain`; the new workflows were written pinned; Dependabot keeps them current |
| 2 | `ci.yml` and `keepalive.yml` had no `permissions:` block, so they ran with the repository default token | low | `permissions: contents: read` |
| 3 | A short `ADMIN_TOKEN` was accepted at startup, and it is the only protection of the admin endpoints | medium | the service refuses to start with fewer than 24 characters (`MIN_ADMIN_TOKEN_LENGTH`) |
| 4 | Operational data was kept forever, including a browser id and free-text notes | medium (privacy) | retention function, CLI, monthly workflow; see `docs/privacy.md` |
| 5 | No browser-side defence if a script were ever injected | low | CSP at build time; verified in a browser (the `eval` probe was inconclusive because the debug protocol bypasses CSP, so the policy is verified by the blocked cross-origin and inline cases, not by that probe) |
| 6 | No automated detection of a secret being committed | medium | tripwire test plus full-history scan in CI |
| 7 | No audit of dependencies | medium | weekly audit workflow and Dependabot |

No vulnerable dependency, committed secret or exposed credential was found.

## Controls by threat
| Threat | Control | Where |
|--------|---------|-------|
| Guessing prices cheaply at scale / scraping the model | per-address, per-browser-id and global token buckets; 4 KB body cap; `429` with `Retry-After` | `service/ratelimit.py`, `service/main.py` |
| Spoofed `X-Forwarded-For` to dodge limits | only the last `TRUSTED_PROXY_HOPS` entries are trusted; IPv6 grouped by /64 | `service/ratelimit.py`, `/admin/whoami` 🔑 |
| Poisoning the retraining data through feedback | feedback must reference a real estimate, from the same browser id, within 90 days, once; plausibility checks; the retraining job validates and quarantines before training | `service/main.py`, `training/feedback.py`, `docs/retraining.md` |
| A bad model going live | sha256-verified artifacts, no pickle (JSON format), sanity suite, paired-bootstrap gate, manual approval of promotion | `docs/retraining.md` |
| Stolen API database credentials | the API role can only insert requests/feedback and read views; no delete, no update on logs | `supabase/migrations/` |
| Stolen pipeline credentials | the trainer role can read and write only what the pipeline needs, and cannot delete user data directly | same |
| Anonymous access to the database | RLS on, no policies for `anon`/`authenticated`; the app never uses the Supabase REST API | same, tested |
| Stolen AWS keys of the API | read-only on `models/` only | `infra/aws/` |
| CI compromise | OIDC (no stored AWS keys in GitHub), approval gates on `retrain`/`production`, pinned actions | workflows |
| XSS in the web app | React escaping, no `dangerouslySetInnerHTML`, CSP | `web/` |
| Clickjacking, sniffing | `X-Frame-Options: DENY`/`frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy` | API middleware, CSP |
| Data kept longer than needed | retention function | `docs/privacy.md` |

## Residual risks (accepted or open)
- **Limiter state is in memory.** A restart resets the counters, and with more than one instance each keeps its own. Fine for one free
  instance; revisit before scaling out (a shared store, or Cloudflare in front).
- **A determined scraper with many addresses** can still collect estimates at the global ceiling. The price shown is an estimate and
  the model is not secret enough to justify more here.
- **Single owner, no staging.** Changes go to production through the same checks; the approval gate on promotion is the main
  safeguard against a bad model.
- **Free plans.** No SLA, no guaranteed backups (see the runbook), the instance sleeps; GitHub Actions keep it awake.
- **Scraped data.** Terms of use of the source site are your decision (`docs/retraining.md`).
- **The CSP is strict** (`style-src 'self'`, no `unsafe-inline`; verified on the deployed site). A future UI change that adds inline styles will be blocked by the browser: put styles in the stylesheet.
- **Pinned SHAs go stale** unless Dependabot PRs are merged. Merging them is part of the weekly routine.

## 🔑 Only you can do these
1. **GitHub repository settings**: turn on *Dependabot alerts* and *secret scanning with push protection*; *branch protection* on the default branch
   (require the CI check, require a pull request); *Actions → General → Workflow permissions: read repository contents only*;
   *Require approval for outside collaborators*. Confirm the `retrain` and `production` environments have *Required reviewers* (you).
2. **MFA** on GitHub, AWS (root and IAM), Supabase, Render, Vercel. Root AWS user: no access keys.
3. **Run the checks once for real**: Actions → *Security checks* → *Run workflow*; read the three jobs.
4. **`/admin/whoami` on Render** to confirm `TRUSTED_PROXY_HOPS` (`docs/hardening.md`); until then the per-address limit may treat all visitors as one address (fail-closed side) or not at all.
5. **Apply migrations** (`supabase/migrations/`, including `20261108000000_retention.sql`) and run the *Data retention* workflow as a dry run first.
6. **Backups**: check what Supabase provides on your plan, take a manual dump, and rehearse the restore (`docs/RUNBOOK.md`).
7. **Set `ADMIN_TOKEN`** to a random 24+ character value in Render and in the GitHub `production` environment.
8. **Real load test** (runbook, "Load test"), and put limiting back on afterwards.
9. **Rotate** anything you pasted into a chat, a terminal log or a screenshot during setup.

## Reviewing again
Before a public launch, after adding any new endpoint or secret, and about every six months: re-read this table, run the three audit jobs, and
update the findings list. A new endpoint needs: a rate-limit rule, an input size bound, a test of the refusal path, and a line in the table above.
