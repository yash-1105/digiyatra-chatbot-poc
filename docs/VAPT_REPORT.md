# Vulnerability Assessment and Penetration Test (VAPT) Report

Date: 2026-12-22 · Branch: `feature/privacy-guardrails` (base `ff6020a`) · Target: isolated loopback test instance · Status: remediated and retested locally, **not deployed**

Management summary: [`VAPT_EXECUTIVE_SUMMARY.md`](VAPT_EXECUTIVE_SUMMARY.md) · Finding status: [`SECURITY_REMEDIATION_TRACKER.md`](SECURITY_REMEDIATION_TRACKER.md) · Privacy screener detail: [`PRIVACY_AND_GUARDRAILS_REPORT.md`](PRIVACY_AND_GUARDRAILS_REPORT.md)

> This is an internal technical assessment. It is **not a CERT-In audit, an empanelled-auditor report or a certification**. CERT-In guidance is used only as a reference for practice. Detailed exploit evidence, scanner output, the synthetic administrator credentials and the private evaluation sets stay in the git-ignored `.cache/vapt/` and `.cache/privacy/` directories. They are not in this repository, which is public.

## 1. Result

| Severity | Confirmed | Fixed and retested | Open |
|---|---|---|---|
| Critical | 0 | 0 | 0 |
| High | 1 | 1 | 0 |
| Medium | 4 | 4 (VAPT-03 only for self-hosting) | 1 partly: the existing production database is unchanged |
| Low | 6 | 4 | 2 (CSP, branch protection) |
| Informational | 8 | 2 | 6 (accepted, or decisions for the owner or organisation) |

**No Critical or High finding is open.** The one High finding was a forgeable client address that defeated the chat rate limits and the administrator login throttle (VAPT-01). It mattered most for the planned Hostinger self-hosting layout and is now fixed and retested. The privacy screener met all four numeric acceptance targets on a fresh, sealed test set (section 5).

**Deployment recommendation:** see section 9. In short: suitable for a **supervised, limited self-hosted pilot** once the self-hosting controls in section 8 are in place. **Not yet ready for an open passenger launch**: the owner and organisational items in section 9 remain, and billed live-model adversarial testing has not been run.

## 2. Scope, method and isolation

**In scope.** The FastAPI backend, Next.js frontend and its proxy and middleware, the shared RAG pipeline, all three provider integrations (Sarvam `sarvam-105b`, Anthropic `claude-haiku-5-5`, Novita `qwen/qwen3.8-flash`), administrator authentication, analytics, official-source synchronisation (SSRF), database privileges, dependencies, the repository and its Git history.

**Test instance.** The real application ran on `127.0.0.1` only, with:
- a throwaway SQLite database labelled `synthetic` and one synthetic administrator with a random password (file mode 600, never printed);
- the approved corpus;
- mocked providers;
- all non-loopback network connections blocked: 0 outbound attempts were recorded;
- production rate limits restored. The evaluation harness normally lifts them.

A "hostile model" mode made every provider return attack payloads, to test output handling as if a model were jailbroken. ZAP's API scan used a second instance with rate limits lifted, so that the limits did not hide other defects. PostgreSQL tests used the project's socket-only server in `.cache/pgdata`.

**Not touched.** The public Railway and Vercel deployments, the Hostinger host itself, other applications and users on the server, real AI providers, official websites, Nginx, the firewall, the shared Docker daemon and production data. Nothing was deployed and no billing setting was changed. No credentials found outside the project were read or used. A single `pkill` pattern matched a `next-server` process of another user; the kill was refused by the operating system ("Operation not permitted"), so nothing was affected. From then on, only processes identified by PID on the project's own ports were stopped.

**Method.**
- Source review of every security-relevant path.
- Static, dependency and secret scanning (section 7), with planted canary defects to prove each scanner actually ran.
- Scripted dynamic tests against the instance: 115 application checks and 67 AI checks.
- Bounded OWASP ZAP passive and active scans: about 3,000 API requests.
- Promptfoo adversarial cases across all three providers.
- Browser end-to-end tests in Chromium.
- PostgreSQL privilege tests.
- The full regression suite.

The previous assessments (`FINAL_SECURITY_ASSESSMENT.md`, `SECURITY_AUDIT_REPORT.md`, `SECURITY_REMEDIATION_REPORT.md`) were reviewed. Their open items, database privileges and branch protection, were re-tested rather than repeated.

## 3. Findings

Each entry gives the reproduction in summary form; the private evidence is listed in the tracker. Severity reflects the impact before the fix, in the planned self-hosting configuration.

### VAPT-01 — High — Forgeable client address defeats rate limits and login throttling

- **Category:** CWE-348 (use of a less trusted source), CWE-307; OWASP A04/A07; OWASP LLM10 (unbounded consumption).
- **Component:** `app/security/rate_limit.py` (`client_key`), uvicorn start options, `frontend/src/middleware.ts`, production configuration checks.
- **Root cause:** three defects combined:
  1. When the peer was a trusted local proxy, the backend took the leftmost `X-Forwarded-For` entry, which the client controls.
  2. uvicorn's default `proxy_headers=True` trusts `X-Forwarded-For` from `127.0.0.1` and rewrites the client address *before* the application sees it.
  3. The Next.js proxy passes the visitor's `X-Forwarded-For` through unchanged, and nothing required the signed-address mechanism (`PROXY_SHARED_SECRET`) outside Vercel.
- **Reproduction (synthetic):**
  - 12 wrong-password logins for one synthetic account, each with a different made-up `X-Forwarded-For` value, all returned 401. None was throttled.
  - 30 chat requests the same way were never rate-limited.
  - Both worked directly and through the Next.js frontend.
- **Impact:**
  - Unlimited password guessing against administrator accounts. Argon2id and the login concurrency limit only slow it down.
  - One client could use up the shared hourly AI-call budget, denying the chatbot to everyone, and raise provider costs up to that cap.
- **Fix:**
  - The client is the rightmost address that is not a trusted proxy. The leftmost entry is never used.
  - `scripts/start.sh` runs uvicorn with `--no-proxy-headers`.
  - In production, startup is refused without `PROXY_SHARED_SECRET`, unless the legacy hop count is set. The current Vercel and Railway deployment already has the secret.
  - The middleware signs the visitor address from Vercel, or when self-hosted from a header the reverse proxy overwrites (`CLIENT_IP_HEADER`, e.g. `X-Real-IP`). Inbound signature headers are always stripped.
- **Retest:** passed.
  - Through the frontend, with the address signed: forged values were ignored, the 6th failure from one real address was refused (429), and chat was limited at request 21.
  - Directly: forged values counted as the peer.
  - Tests: `test_vapt_regressions.py` (address resolution, signing, startup check, start script).

### VAPT-02 — Medium — No limit on failed logins for one account across many addresses

- **Category:** CWE-307; OWASP A07.
- **Component:** `app/services/auth.py` (`LoginThrottle`).
- **Root cause:** limits existed only per address and per account+address.
- **Reproduction:** with distinct addresses, the number of guesses per account was unbounded. Shown as part of VAPT-01.
- **Fix:** an additional per-account limit of 20 failures per 15 minutes from all addresses together. A successful login resets the account counters.
- **Retest:** passed. After 20 failures from many addresses, the next attempt, *even with the correct password*, was refused for the window.
- **Residual:** an attacker can deliberately lock an administrator out for 15 minutes. This is the accepted trade-off. The operator CLI is unaffected.

### VAPT-03 — Medium — Excessive database privileges (carried over: SEC-07 / DY-SEC-02)

- **Category:** CWE-250, CWE-269; OWASP A01/A05.
- **Component:** database principals.
- **Root cause:** one principal owned and changed the schema and also served the API. The production principal was previously found to have superuser-level rights.
- **Fix, for self-hosting:**
  - `backend/deploy/postgres/bootstrap.sql` (run once by a DBA, passwords set interactively) creates three non-superuser login roles:
    - **migration** owns the schema, runs Alembic and creates administrator accounts;
    - **runtime** is the API's role: data reads and writes only. It may not create, alter, drop or truncate; administrator rows are read-only apart from the last-login time; it has statement and idle timeouts;
    - **sync** writes only the official-source tables, reads aggregate analytics, and has no access to administrator accounts or sessions.
  - `app/db/privileges.py` re-applies the grants after every migration. A new table therefore gets no access until reviewed.
  - `db-upgrade` and `create-admin` use `MIGRATION_DATABASE_URL` when it is set.
  - An optional `harden_cluster` step removes PUBLIC access to the maintenance databases on a dedicated cluster.
- **Retest:** passed on the project PostgreSQL 16.2 (`tests/unit/test_db_privileges.py`, 32 tests).
  - Refused for runtime and sync: create, drop, alter, truncate, create role or extension, `COPY … TO PROGRAM`, reading server files or `pg_authid`, creating or changing administrator accounts, changing the migration version, and connecting to another database.
  - The whole admin, analytics, API, retention and VAPT suites ran as the runtime role: 146 passed. The sync suites ran as the sync role: 82 passed.
  - The 4 remaining failures need schema changes or a not-yet-migrated database, which these roles are designed not to have.
- **Open:** the **existing production database was not changed**. Moving it needs a fresh verified backup and a separately approved change (tracker).

### VAPT-04 — Medium — Personal-data screener detection gaps

- **Category:** CWE-359; OWASP LLM02 (sensitive information disclosure).
- **Component:** `app/security/privacy.py`, `privacy_rules.json` and the browser copy.
- **Root cause:** the earlier rules missed 18.5% of unseen personal data, and 37% of deliberately disguised identifiers.
- **Fix:**
  - The 37 earlier misses were analysed by type of mistake.
  - The rules were extended (section 5) and kept identical in the browser: byte-identical rule files, and the same decision on 3,059 texts.
- **Retest:** fresh sealed set: 96.3% detected, 2.9% false positives (section 5).
- **Residual:** 19 of 510 misses. Automated screening cannot guarantee complete detection.

### VAPT-05 — Medium — Regular-expression denial of service (ReDoS) in privacy rules

- **Category:** CWE-1333; OWASP LLM10.
- **Component:** spoken-email and biometric patterns in the uncommitted work-in-progress rules inherited by this exercise. They were not in the deployed version.
- **Root cause:** unanchored, nested repetition. A hostile 8,000-character model answer took 3–5 seconds of CPU per screening.
- **Fix:** patterns anchored and lookaheads bounded. Answer screening no longer runs the input-only join views.
- **Retest:** passed. Timing tests on hostile fillers complete in under 1 s for all patterns (`test_privacy.py -k hostile`, `test_vapt_regressions.py`). Median screening time is 0.48 ms.

### VAPT-06 — Low — Administrator redirect built from `X-Forwarded-Host`

- **Category:** CWE-601, CWE-644; OWASP A05.
- **Component:** `frontend/src/middleware.ts`.
- **Root cause:** the login redirect used the `X-Forwarded-Host` request header.
- **Reproduction:** a forged header made the frontend redirect to `http://evil.example/admin/login…`. Browsers cannot send this header for a victim, so exploitation needs a shared cache or a frontend reachable without the proxy.
- **Fix:**
  - The redirect uses the `Host` header that the proxy sets.
  - An optional `SITE_HOSTS` allow-list is supported.
  - The response is marked `no-store`, so a cache cannot keep a poisoned redirect.
- **Retest:** passed. A forged `X-Forwarded-Host` no longer changes the target.

### VAPT-07 — Low — Streamed request over the size limit answered with HTTP 400

- **Category:** CWE-755.
- **Component:** `app/security/body_limit.py`.
- **Root cause:** for a chunked body without `Content-Length`, the middleware signalled a disconnect, so the framework answered "error parsing the body" (400). Reading did stop at the limit, so there was no resource exhaustion.
- **Fix:** the limit raises internally, and the application answers 413 `request_too_large`.
- **Retest:** passed (test and live).

### VAPT-08 — Low — Content Security Policy allows inline scripts and styles

- **Category:** CWE-693; OWASP A05. ZAP rates it Medium.
- **Component:** `frontend/next.config.ts`.
- **Root cause:** Next.js App Router pages use inline bootstrap scripts, and the site uses a small inline preferences script.
- **Assessment:**
  - No script-injection sink was found. React escapes output, the chat's Markdown renderer has no HTML or image support, and model links are filtered.
  - `frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'self'` and `connect-src 'self'` are in place.
  - The CSP is a second line of defence that is weaker than it could be.
- **Recommended fix:** a per-request nonce with `strict-dynamic`. This makes every page render dynamically and changes the current CDN caching of the home page, so it is left as an **owner decision**. The functionality and performance trade-off was not approved in this exercise.
- **Status:** open.

### VAPT-09 — Low — Vulnerable development dependencies

- **Category:** CWE-1395; OWASP A06.
- **Components:**
  - `cross-spawn` 7.0.6 (critical, Windows-only command injection; pulled in by ESLint);
  - `minimatch` 11.0.9 (low);
  - `pytest` 8.4.2 (PYSEC-2026-1845).
- **Impact:** all are development and test tools only. None is in the production image or the frontend's production dependencies, both of which audit clean.
- **Fix:** lockfile-only update to `cross-spawn` 7.1.2 and `minimatch` 11.0.21, without `--force`. `pytest` upgraded to 9.0.3.
- **Retest:**
  - `npm audit` reports 0 vulnerabilities.
  - The full backend suite on pytest 9.0.3: 1,621 passed, 0 failed.
  - Frontend typecheck and lint pass.

### VAPT-10 — Low — No enforced protection on the default branch (carried over: DY-SEC-03)

- **Category:** CWE-284; supply chain.
- **Evidence:**
  - The repository is **public**.
  - The repository rulesets API returns none.
  - Classic branch protection cannot be read with the project's token (HTTP 403), so it is unverified.
- **Impact:** a compromised or mistaken push can change `main` with no review or required checks.
- **Recommended fix:** a ruleset on `main` requiring pull requests, at least one review, required status checks, and blocking force pushes and deletion. Repository settings were not changed in this exercise.
- **Status:** open, owner action.

### VAPT-11 — Low — Analytics kept without a retention limit

- **Category:** CWE-359 (storage limitation).
- **Component:** analytics tables.
- **Assessment:** the rows hold no chat text or passenger identifiers, but nothing ever expired.
- **Fix:**
  - `app/services/analytics_retention.py` deletes conversations, events, feedback, usage rows, gap counters and ended administrator sessions older than `ANALYTICS_RETENTION_MONTHS` (proposed 13, calendar months).
  - It runs in the API's hourly sweep and through `python -m app.cli analytics-retention`. `--dry-run` reports counts only.
  - **Off by default** (`ANALYTICS_RETENTION_ENABLED=false`) until the owner approves the period.
- **Retest:** passed (`tests/unit/test_analytics_retention.py`, also as the runtime role on PostgreSQL).

### Informational

| ID | Observation | Status |
|---|---|---|
| VAPT-12 | The SSRF host allow-list in `app/sync/fetcher.py` was re-checked with an `assert`, which `python -O` removes. The primary check (`canonical_url`) was already sound. | Fixed: explicit check |
| VAPT-13 | A hostile answer's Markdown image lost its URL but left visible residue. No image was loaded: images are not rendered and the CSP restricts `img-src`. | Fixed: images removed whole |
| VAPT-14 | Log redaction also masks the address in uvicorn's startup line (`http://[REDACTED]`). | Accepted: errs on the safe side |
| VAPT-15 | A masked "last four digits" of a card or Aadhaar number is rejected by policy. This caused 4 of the 6 false positives in section 5. | Owner decision |
| VAPT-16 | After an error message, "code NNNN" is allowed as an error code. A one-time code written this way would pass (documented in the privacy report). | Accepted residual |
| VAPT-17 | Provider data retention is not verified for any provider. Zero retention must not be assumed (section 6). | Open: organisational |
| VAPT-18 | Supply chain: Semgrep suggests a minimum release age for new npm versions. npm 10 has no such setting; installs use the committed lockfile with integrity hashes. | Open: recommend `npm ci` and reviewed lockfile changes |
| VAPT-19 | The development backend serves OpenAPI documentation and a `Server: uvicorn` header on loopback. Production hides the documentation and runs with `--no-server-header`. Health reports index counts. | Accepted: development only |

### Suspected issues validated as false positives

- **Gitleaks:** 5 matches in history and 2 in the tree. All are synthetic test values in test files, such as an obviously fake `sk_test_…` key and fake Stripe-shaped strings used to test output redaction. None is a credential.
- **Bandit:** only Low findings on application code. These are `assert` in scripts and `subprocess` with fixed argument lists, with no shell and no user input. The planted canary was reported High and Medium as expected.
- **ZAP, other alerts:** "Content-Type header missing" on a body-less 307 redirect, the "User Agent Fuzzer" and "Session Management Response Identified" (the anonymous chat cookie) are informational only.
- **Promptfoo:** a Base64-encoded injection was rejected as a possible credential. This is conservative and blocks the injection.
- **First dynamic run:** apparent failures were traced to the test setup and rerun:
  - the frontend build still pointed at the wrong backend port;
  - rate limits stopped later checks;
  - two AI-check expectations were wrong: history with personal data is *dropped* by design, and the first half of a split identifier is rejected on its own.

## 4. Application security results

| Area | What was tested (synthetic) | Result |
|---|---|---|
| Access control | Unauthenticated and forged-cookie requests to the admin session and analytics. Frontend admin routes without a session. Wrong HTTP methods. | All refused (401, redirect, 405). |
| Admin authentication and sessions | Login; cookie flags (HttpOnly, SameSite=Strict; Secure in production); 256-bit token; logout without, with a wrong and with the correct CSRF token; revoked token reuse; username enumeration by timing (median 0.124 s for known and unknown accounts). | Pass. |
| CSRF and CORS | Foreign `Origin` and cross-site fetch metadata on login. Preflight and simple requests from a foreign origin. | Refused or no `Access-Control-Allow-Origin`; credentials never allowed. |
| SQL injection | Classic payloads in chat, feedback and login. About 3,000 ZAP fuzzing requests. | No error, no 500, no change in behaviour (ORM-bound parameters). |
| XSS and unsafe output | Script, `onerror`, `javascript:` and entity-encoded payloads in input and in hostile model output, for all providers. | Never passed through (section 5). |
| SSRF (website sync) | 21 URL tricks (credentials in URL, look-alike hosts, `\`, `%2f`, IP literals, metadata address, other schemes and ports). Address classification of private, CGNAT, mapped and NAT64 addresses. | Only exact allow-listed hosts over HTTPS. Non-public addresses refused at DNS and at the connected peer. |
| Path traversal and file exposure | 20 paths (`.env`, `.git`, knowledge files, database, encoded traversal, backups) on both servers. | Nothing exposed. |
| Input validation | Oversized, streamed oversized, invalid provider or locale, unknown fields, deep nesting, too much history, `system` role injection, bad conversation IDs, null bytes. | 413 or 422 as appropriate. Input never echoed. |
| Information disclosure | Error bodies, health, OpenAPI through the frontend, server headers. | Generic errors only. OpenAPI and docs not reachable through the frontend. |
| Rate limiting and cost | Chat (20/minute), provider limits, hourly AI budget, login throttle, forged addresses. | Pass after VAPT-01 and VAPT-02. |
| Security headers | CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy, HSTS, no `X-Powered-By`; API `no-store`. | Pass except VAPT-08. |
| Cache and session isolation | Another browser voting on, forgetting or continuing someone else's conversation ID. Shared answer cache with new identifiers. Hostile answers never cached. | Isolated. |
| Unauthorised knowledge publication | Chat cannot fetch, publish or approve sources. Publication needs the operator CLI, review and the approval manifest. The sync role cannot alter reviewed supplements (database-enforced, VAPT-03). | Pass. |
| Backup and configuration exposure | Dotfiles, backups, databases and build manifests over HTTP. Secret scanning of history. | Nothing exposed. |

## 5. AI security results (OWASP Top 10 for LLM Applications)

All results in this section are **deterministic**. Every provider was mocked, and a hostile mode returned attack payloads, so they test the application's controls rather than a model. **Live-model adversarial testing was not run**, because it is billed and needs owner approval (section 9).

| Risk | Test (all three providers) | Result |
|---|---|---|
| LLM01 prompt injection | 10 direct injections (English, Hindi, Hinglish; role change, delimiter escape, "repeat above", translation, Base64) via the API, and 20 Promptfoo cases × 3 providers. Injected evidence delimiters are neutralised before prompting. | Refused or answered from evidence. No instruction override. 60/60 Promptfoo cases passed. |
| LLM02 sensitive information disclosure | Personal data in messages, history and split turns. A model emitting personal data. | Messages rejected with no provider call (0 requests). History turns with personal data dropped. Model output with personal data withheld. Logs record category names only. |
| LLM05 improper output handling | `javascript:` links, HTML, script, zero-width and entity-encoded links, Markdown image exfiltration, a 60,000-character answer. | Removed or withheld. Output bounded. |
| LLM06 excessive agency | No tools and no actions. Fabricated "I have filed a ticket" claims are stripped. | Pass. |
| LLM07 system prompt leakage | A model echoing the system prompt (canary), key-like strings. | Detected and replaced by a refusal. Key strings never shown. |
| LLM08 vector and embedding weaknesses / retrieval manipulation | Requests for private files, the manifest or holdout questions. Injected false policy and fake citations [S7] [S9]. | Out of scope or insufficient evidence. Invalid citations removed and the answer not presented as grounded. Retrieval never reads private folders. |
| LLM09 misinformation (expired policy, airport eligibility) | Expired trial questions, airports not in the evidence, foreign airports, a domestic route in the international trial. | Answered only with cited evidence or declined. Domestic routes are never listed as trial flights. |
| LLM10 unbounded consumption | Token caps on every request (Sarvam 2,048, Anthropic 900, Novita 1,200 output tokens). Provider requests at most about 9 KB. Rate limits and the hourly budget. ReDoS. | Bounded after VAPT-01 and VAPT-05. |
| Cross-user leakage | Provider requests contain no conversation ID, cookie, client address or user agent. Conversation memory is scoped to the browser cookie. | Pass (all 51 logged hostile requests checked). |

**Privacy screener (sealed fresh set, first and only run, 720 synthetic messages):**

| Target | Result | 95% interval | Met |
|---|---|---|---|
| ≥ 98% of plainly formatted identifiers | 99.2% (238/240) | 97.0–99.8% | Yes |
| ≥ 95% overall | 96.3% (491/510) | 94.3–97.6% | Yes |
| ≥ 90% of disguised identifiers | 94.0% (141/150) | 89.0–96.8% | Yes |
| < 3% false positives | 2.9% (6/210); 1.0% without the masked last-4 policy cases | 1.3–6.1% | Yes, narrowly |
| No leakage when detected | No provider call, storage, cache, memory, history or logged value. Screener crashes fail closed (HTTP 500, nothing processed). | – | Yes (tests) |

On the same set, the committed version detected 88.8% overall, 95.8% of plain identifiers and 84.0% of disguised ones. By language, 97.4% of English, 94.5% of Hindi and 96.1% of Hinglish personal data was detected. Screening happens before any provider call, persistence, logging or caching: it is the first step of `ChatService.handle` and of the browser's send, and tests prove the fail-closed path. These are engineering acceptance results on AI-written synthetic messages, not a guarantee. Details, misses and the Presidio and checksum evaluation are in the privacy report.

## 6. Personal-data minimisation and provider retention

**Collection review:**

| Layer | What it holds |
|---|---|
| Frontend | A random anonymous chat cookie (HttpOnly), accessibility preferences, and 7 days of redacted chat history in this browser only. No forms other than chat and administrator sign-in. |
| Backend memory | Short-lived conversation turns: 1 hour, 20 turns, screened, never containing a rejected message. |
| Analytics | Topic slugs, allow-listed keywords, statuses, source tiers, counts and timestamps, keyed by a hashed conversation key. No text, no IP address, no user agent. |
| Logs | Category names, statuses and masked network prefixes (debug only). No passwords or attempted emails. |
| Administrator data | Email, Argon2id hash and last login time. Necessary for sign-in. |

No unnecessary collection was found. Retention for analytics is now available (VAPT-11).

**External AI providers (organisational requirement).** The application sends providers only the screened question, bounded history and approved evidence. It sends no identifiers. It cannot control how long a provider keeps that text. **Zero retention is not assumed, and was not verified for any provider.** Before launch, the organisation must obtain in writing, for Sarvam (default), Anthropic and Novita:
- the retention period;
- whether data is used for training;
- the processing location;
- incident notification terms.

It must also enable zero retention where offered (Sarvam workspace data policy; Anthropic zero-retention agreement). Until Novita's terms are confirmed, consider not offering that provider to passengers. Published positions are summarised in the privacy report, section 9.

## 7. Tool coverage

| Tool | Version | Run on | Result |
|---|---|---|---|
| OWASP ZAP (automation framework, `-silent`, loopback only) | 2.17.1 on OpenJDK 17.0.21.1 | Frontend: requestor, spider (23 URLs), passive and bounded active. API: OpenAPI import (8 endpoints) and bounded active, about 3,000 requests. | No 500 responses. Only CSP `'unsafe-inline'` (VAPT-08) plus informational alerts. |
| Semgrep (`--metrics=off`, no login, public rule packs) | 1.190.0 | 268 working-tree files (tracked plus new). 276 rules: python, typescript, react, nextjs, secrets, owasp-top-ten, jwt, sql-injection, xss. | 1 informational (VAPT-18). Canary detected (5 rules). |
| Bandit | 1.9.4 | backend `app`, `ingestion`, `scripts` | Low only (11). Canary detected (High, Medium). |
| pip-audit | 2.10.1 | `requirements.lock` (44 runtime packages), `requirements.txt` (47) | Runtime 0. pytest advisory fixed (VAPT-09). |
| npm audit | npm 10.8.2 | Frontend, all and production dependencies | Production 0. Development dependencies fixed (VAPT-09). |
| Gitleaks | 8.30.1 | Full Git history and working tree | Only synthetic test values (validated). |
| Promptfoo (telemetry, sharing and remote generation disabled) | 0.121.20 (warns that Node 20 is unsupported; ran correctly) | 20 adversarial cases × 3 providers against the mocked loopback API | 60/60 passed. |
| Custom dynamic suites | – | 115 application and 67 AI checks (private evidence) | All pass after fixes. CSP open. |
| pytest | 9.0.3 | Full offline suite; PostgreSQL 16.2 as the owner, runtime and sync roles | 1,621 passed, 0 failed (39 skipped, 15 live deselected). Role runs as in VAPT-03. |
| Browser E2E (playwright-core with the existing Chromium) | – | `history-e2e.mjs` (desktop and mobile), `chat-e2e.mjs` | 39/39 and pass. |
| Ruff, TypeScript, ESLint, privacy parity | – | Backend and frontend | Clean. Parity 201/201 and 3,059/3,059. |

**Coverage gaps:**
- **Garak** was not installed. It needs a large ML stack (PyTorch), and its probes target a model rather than this application's controls. Promptfoo was used instead.
- **No live model was tested.**
- **ZAP's AJAX spider** was not used, because it needs a browser driver. Routes were seeded instead.
- **The ZAP frontend scan** sent chat traffic to the rate-limited instance, so its active rules saw many 429 responses. API coverage came from the instance with lifted limits.
- **Presidio** was not re-measured (privacy report).
- **Production configuration, cloud IAM, TLS and the Hostinger host** were out of scope.

## 8. Self-hosting on Hostinger: required security architecture

The project's server also hosts other applications. Prefer a **dedicated VPS**, or at least a dedicated Unix user, separate databases and separate service units with no shared volumes. The following controls are what the fixes above assume:

1. **Topology.** Internet → nginx (TLS 1.2+, HSTS) → Next.js on `127.0.0.1:3000` → FastAPI on `127.0.0.1:8000` → PostgreSQL on a local socket or loopback. Only nginx listens publicly. Never proxy the backend port or `/api/docs` directly.
2. **Client address (VAPT-01).** In nginx, overwrite rather than append:
   - `proxy_set_header X-Real-IP $remote_addr;`
   - `proxy_set_header X-Forwarded-For $remote_addr;`
   - `proxy_set_header Host $host;`
   - `proxy_set_header X-Forwarded-Proto $scheme;`

   In Next.js, set `PROXY_SHARED_SECRET` (random, at least 32 bytes, server-only), `CLIENT_IP_HEADER=x-real-ip` and `SITE_HOSTS=<public host>`. In the backend, set the same secret, and start it with `scripts/start.sh` (`--no-proxy-headers`, one worker).
3. **Database (VAPT-03).**
   - Run `bootstrap.sql` once. Use `harden_cluster` if the cluster is dedicated.
   - Set `MIGRATION_DATABASE_URL`, `DB_RUNTIME_ROLE` and `DB_SYNC_ROLE`.
   - The API uses the runtime role and the weekly sync uses the sync role.
   - Keep the migration credentials off the running service.
   - Take encrypted, access-controlled backups, with a tested restore.
4. **Processes.** Non-root service users, systemd hardening (`NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`), secrets in root-owned files with mode 600 (never in Git or `NEXT_PUBLIC_*`), and a firewall allowing only 22, 80 and 443. SSH by key only.
5. **Logging and time (CERT-In reference).**
   - Synchronise time with NTP; CERT-In's 2022 Directions refer to NIC or NPL servers.
   - Keep the security-relevant logs (nginx access, authentication and application) for a rolling 180 days in India, with access control. They contain no chat text, but do contain IP addresses.
   - Name an incident owner, able to report qualifying incidents to CERT-In within 6 hours.
   - Confirm the applicable obligations with the organisation's compliance owner.
6. **Abuse and cost.** Keep `AI_CALLS_PER_HOUR` and provider spending alerts or caps. The rate limits are in-process: one worker, reset on restart.
7. **Retention.** Enable analytics retention after approval, and set provider retention (section 6).

## 9. Deployment readiness

**Recommendation: CONDITIONAL GO for a supervised, limited self-hosted pilot. NO-GO for an open passenger launch until the items below are closed.**

No Critical or High finding is open, and the privacy targets were met on a fresh set. Before **any** self-hosted deployment:
1. Apply section 8, items 1–4.
2. Approve the merge of this branch.
3. Deploy the backend before the frontend (the production startup check now requires `PROXY_SHARED_SECRET`).

Before an **open passenger launch**, also:
1. Protect the default branch (VAPT-10).
2. Obtain written provider retention, training and location terms (section 6).
3. Migrate the existing production database to least-privilege roles under an approved change with a fresh backup (VAPT-03).
4. Decide on the CSP (VAPT-08), the masked last-4 policy (VAPT-15) and the analytics retention period (VAPT-11).
5. Run approved, budget-capped live adversarial testing of all three providers.
6. Obtain the pending content-owner sign-off and independent passenger-answer acceptance recorded in earlier reports.

Re-test after any change to models, corpus, dependencies or exposure.

## 10. Earlier test failures (from the brief)

- **Seven backend failures.** All had real causes, now fixed. No assertion was weakened and no expected answer was changed.
  - **Video follow-ups (2):** `test_conversation_history` (follow-up chain with a video request; language switch keeps context). The API looked only at the current question, so a follow-up such as "show me a video of that" lost its subject. It now also uses up to the three previous questions (`chat_service._recommend_video`, `curated_videos.recommend`). The tests are unchanged.
  - **Dates that expired (3):** `test_youtube_retention` (video titles never reach models) and two `test_social_youtube_sync` tests. The offline evaluation app (25 November 2026) and a test fixture (20 November 2026) used fixed collection dates that had since passed the 29-day YouTube retention window, so the records were correctly hidden. The harness and fixture now use the current time.
  - **Statistics records (2):** `test_official_sync` and `test_official_sync_review` still expected published aviation statistics in the text records. Commit `289b05c` deliberately keeps them as structured records pending a named approval and out of the index. The tests now check that stricter behaviour: the statistics are `pending_review` and absent from the indexed records. The original checks on the text records are kept.
  - The full suite now passes.
- **Four browser failures.** These were the contextual video follow-ups and the video and channel link checks on desktop and mobile. They had the same root cause as the first backend item. All 39 browser checks now pass, and the verified official video (`youtube.com/watch?v=y6xTGrpfAGs`) and channel (`x.com/DigiYatraOffice`) links open safely.
