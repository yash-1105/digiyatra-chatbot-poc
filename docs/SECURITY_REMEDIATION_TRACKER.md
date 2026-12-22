# Security Remediation Tracker

Updated: 2026-12-22 · Source: [`VAPT_REPORT.md`](VAPT_REPORT.md) · Previous items: `SECURITY_REMEDIATION_REPORT.md`, `SECURITY_AUDIT_REPORT.md`

Detailed reproduction evidence is private, in the git-ignored `.cache/vapt/run/`: dynamic and AI check results (`dynamic-evidence.json`, `ai-dynamic-evidence.json`), ZAP, Promptfoo and the scanner outputs in `.cache/vapt/out2/`. Reproduction used synthetic data only.

| Severity | Open | Fixed | Total |
|---|---|---|---|
| Critical | 0 | 0 | 0 |
| High | 0 | 1 | 1 |
| Medium | 0 (1 partly: production database) | 4 | 4 |
| Low | 2 | 4 | 6 |
| Informational | 6 | 2 | 8 |

| ID | Severity | CWE / OWASP | Component | Finding | Status | Retest | Regression tests |
|---|---|---|---|---|---|---|---|
| VAPT-01 | High | CWE-348, CWE-307 · A04/A07 · LLM10 | `security/rate_limit.py`, `scripts/start.sh`, `frontend/src/middleware.ts`, `config.py` | Forged `X-Forwarded-For` bypassed chat rate limits, the AI budget's per-client fairness and the login throttle (leftmost entry trusted; uvicorn proxy headers; unsigned self-hosted proxy) | **Fixed** | Pass: direct and through the frontend | `test_vapt_regressions.py` (address tests, startup check, start script) |
| VAPT-02 | Medium | CWE-307 · A07 | `services/auth.py` | No per-account limit across addresses | **Fixed** (20 per 15 minutes per account). Residual: a deliberate 15-minute lockout is possible | Pass | `test_one_account_is_throttled_across_many_addresses`, `test_login_from_a_forged_address_hits_the_account_limit` |
| VAPT-03 | Medium | CWE-250, CWE-269 · A01/A05 | Database principals | Excessive privileges (carried over SEC-07 / DY-SEC-02) | **Fixed for self-hosting** (`deploy/postgres/bootstrap.sql`, `db/privileges.py`). **Open on the existing production database**: needs an approved change, a fresh verified backup and a rollback plan | Pass on PostgreSQL 16.2: 32 privilege tests; suites run as the runtime role (146 passed) and the sync role (82 passed) | `test_db_privileges.py` (needs `DY_TEST_PG_URL`, `DY_TEST_PSQL`); `DY_TEST_PG_ROLE=runtime\|sync` |
| VAPT-04 | Medium | CWE-359 · LLM02 | `security/privacy.py`, rules, browser copy | Screener missed 18.5% (disguised: 37%) | **Fixed**: targets met on the fresh set (96.3% / 99.2% / 94.0%, 2.9% false positives). Residual: 19 of 510 missed | Pass: single sealed run | `test_privacy.py`, `test_vapt_regressions.py`, `privacy-parity.mjs` |
| VAPT-05 | Medium | CWE-1333 · LLM10 | Privacy rules (uncommitted work in progress, never deployed) | ReDoS: 3–5 s per hostile answer | **Fixed** | Pass (< 1 s; median 0.48 ms) | `test_privacy.py -k hostile`, `test_spoken_email_and_hex_patterns_are_linear` |
| VAPT-06 | Low | CWE-601, CWE-644 · A05 | `frontend/src/middleware.ts` | Admin redirect built from `X-Forwarded-Host` | **Fixed** (Host header, optional `SITE_HOSTS`, `no-store`) | Pass | Dynamic check (private) |
| VAPT-07 | Low | CWE-755 | `security/body_limit.py` | Streamed body over the limit answered 400 instead of 413 | **Fixed** | Pass | `test_streamed_oversized_body_gets_the_application_413` |
| VAPT-08 | Low | CWE-693 · A05 | `frontend/next.config.ts` | CSP allows `'unsafe-inline'` scripts and styles | **Open**: owner decision (a nonce needs per-request rendering) | ZAP still reports it | – |
| VAPT-09 | Low | CWE-1395 · A06 | Frontend and backend dev tools | `cross-spawn`, `minimatch`, `pytest` advisories (development only) | **Fixed** (lockfile update; pytest 9.0.3) | Pass: `npm audit` 0; 1,621 tests passed | – |
| VAPT-10 | Low | CWE-284 · supply chain | GitHub repository (public) | No rulesets; classic protection unverifiable (HTTP 403) (carried over DY-SEC-03) | **Open**: owner action (ruleset requiring a pull request, review and checks; no force push) | Rulesets API: none | – |
| VAPT-11 | Low | CWE-359 | Analytics tables | No retention limit | **Fixed in code, off by default**: activation needs owner approval (`ANALYTICS_RETENTION_ENABLED`, proposed 13 months) | Pass (SQLite and PostgreSQL runtime role) | `test_analytics_retention.py` |
| VAPT-12 | Info | CWE-617 | `sync/fetcher.py` | Allow-list re-check via `assert` | **Fixed** | Pass | Sync suites |
| VAPT-13 | Info | LLM05 | `security/guardrails.py` | Markdown image residue in hostile output | **Fixed** (removed whole) | Pass (3 providers) | `test_markdown_images_are_removed_from_model_output` |
| VAPT-14 | Info | – | `logging_config.py` | Redaction also masks uvicorn's startup address | Accepted | – | – |
| VAPT-15 | Info | – | Privacy policy | Masked last-4 mentions rejected (4 of 6 false positives) | Owner decision | – | `privacy_cases.json` expectation kept |
| VAPT-16 | Info | LLM02 | Privacy policy | "code NNNN" after an error message is allowed | Accepted (documented) | – | `test_privacy.py` |
| VAPT-17 | Info | LLM02 · organisational | AI providers | Provider retention, training and location not verified; zero retention not assumed | **Open**: organisation (written terms; enable zero retention where offered) | – | – |
| VAPT-18 | Info | Supply chain | npm | No minimum release age (npm 10 lacks it) | Open: use `npm ci` with a reviewed lockfile | – | – |
| VAPT-19 | Info | A05 | Development server | OpenAPI docs and `Server` header on loopback in development | Accepted (production hides both) | – | `test_production_hides_api_docs_and_stack_traces`, start script test |

## Earlier items

| Earlier ID | Now |
|---|---|
| SEC-07 / DY-SEC-02: database privileges | VAPT-03: fixed for self-hosting; production migration open |
| DY-SEC-03: branch protection | VAPT-10: open |
| Provider retention (privacy report §9) | VAPT-17: open |
| Analytics retention (privacy report §8) | VAPT-11: implemented, pending approval |

## Next retest triggers

- Merge or deployment of this branch.
- The production database role migration.
- Enabling analytics retention.
- Any change to a model, provider, corpus, dependency, proxy or hosting topology.
- Approved live-model adversarial testing.
