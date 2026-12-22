# Self-hosted deployment report

Date: 2026-12-22 · Security release on `main`: `37c2495` · Deployment files: branch `feature/self-hosting`

**Status on 2026-12-23: live over HTTPS behind the pilot password, with open points.** Sarvam works. Anthropic and Novita answer with an error, and the administrator sign-in check failed (section 6). The hosted Railway and Vercel deployment is unchanged and still running.

Setup steps: [`HOSTINGER_DEPLOYMENT_GUIDE.md`](HOSTINGER_DEPLOYMENT_GUIDE.md) · Operation: [`SELF_HOSTED_OPERATIONS_RUNBOOK.md`](SELF_HOSTED_OPERATIONS_RUNBOOK.md)

## 1. Release

- `feature/privacy-guardrails` was reviewed against the VAPT tracker and fast-forwarded into `main`, without a force push. The secret scan of its commits found nothing, and no private file is included.
- One commit was added first: `frontend/vercel.json` turns off Vercel deployments triggered by Git pushes. After the push, GitHub showed no deployment, and both live sites still served the same builds. A Railway build from GitHub would also fail, because the private corpus isn't there.

## 2. How it was tested

The project account has no access to the Docker daemon. The stack was therefore rehearsed as ordinary processes on loopback: the exact environment Compose resolves for each service, the audited release files, the real `start.sh`, the image's own frontend build steps, a new PostgreSQL 16.2 cluster set up by the real init script, and a private Nginx instance using the real site file. **AI providers were mocked and the "production" knowledge was synthetic.**

| Area | Result in rehearsal |
|---|---|
| Public address | `digiyatra.<server host name>` resolves to the server through Hostinger's wildcard DNS. In a private Nginx with stand-ins for the existing sites (same listener layout, site names and shared-zone names, on private ports), every other name kept its own route |
| Publication script | In a private Nginx: installs, repeats and removes only its own file. It undid its change after an invalid configuration, an untrusted certificate and a simulated restart of another container, and refused a name used by another site, a file it didn't write and a changed baseline |
| Compose file | Valid. Only the frontend publishes a port, on loopback |
| Database set-up | Roles and grants created; superuser refused over the network; wrong password refused; runtime role can't open other databases; no password in the server log |
| Migrations | Up to `0008_evidence_tiers` as the owner role, 42 grant statements |
| Knowledge transfer | 7 documents, 134 statistics and 2 supplements exported, imported, published by the sync role and verified equal; index 183 passages, the same number as production. Damaged, altered and unapproved exports refused |
| Client address | Forged forwarding, `X-Real-IP` and signature headers changed neither the login throttle nor the chat limit; a different real address had its own limit |
| Personal data | Aadhaar, phone, passport, email and last-four-digits messages rejected in English, Hindi and Hinglish, with no provider call |
| Logs | Nothing personal found, even after a wrong pilot user name, a phone number in a URL, forced rate limiting and a database error containing an email address |
| Providers (mocked) | All three in all three languages; Anthropic workspace header sent; no visitor identity sent |
| Knowledge answers | Trial dates, domestic Driving Licence, airport count, statistics and curated video |
| Administrator | Hidden password prompt; other origins refused; including the parent host name; Secure, HttpOnly, SameSite=Strict cookie; dashboard and analytics |
| Sync | One run at a time (second run skipped); next run Sunday 27 December 2026 03:00 IST; a hung run is stopped |
| Backup and restore | Encrypted; restored into a separate PostgreSQL; schema, record, supplement and administrator counts and publication digest equal |
| Restart | Analytics, feedback, administrator and index survived a backend restart, without an index rebuild |

Automated tests: 282 targeted release tests, 32 database privilege tests, 158 expiry, statistics, sync and self-hosting tests, and 39 of 39 browser checks against the self-hosted frontend build. After the change to Node.js 24, the log and YouTube changes: 165 affected backend tests, type check, lint, the acceptance script and all 39 browser checks again, on Node.js 24. The full historical suite and the VAPT were not repeated.

**Problems found and fixed on the way:**
- Importing knowledge into a new database would have switched YouTube collection on. The import now forces it off.
- The published statistics and reviewed supplements weren't in any file on the server, and the existing bundle doesn't carry the supplements. The new export covers both.
- Next.js writes a small cache at run time and the frontend's user couldn't have read owner-only assets. Both are handled in the image and Compose file.

**Address check on 2026-12-23.** The recommended address showed another application with an untrusted certificate. Cause: this site had not been installed, so Nginx used its default site. The name isn't assigned to any site, and no site uses a wildcard, a pattern or a catch-all name. No existing site needs to change.

**Review before the first root command (2026-12-23).** Every file that root runs or builds was read again. Changed: root now installs one checksummed package in its own folder instead of running files that another account can change; CPU limits were lowered from 4.5 to 2.5 CPUs in total, with low priority and first place in the kernel's out-of-memory order; images are built in a temporary, limited builder; the Python base image is pinned by digest for this deployment; the modes of the frontend's temporary folders are explicit; the comparison of other applications now includes their listening processes.

**First run in Docker (2026-12-23).** Both images were built, and the database, roles, migrations and the import of the real production knowledge (141 records, 3 supplements) worked. Publishing then failed with `index_validation_failed`: the job test-builds the index next to `INDEX_DIR`, which was `/data`, and that folder is read-only in the sync container. The rehearsals ran outside Docker, where it was writable. The failure was reproduced with a read-only folder, `INDEX_DIR` was moved to the container's `/tmp`, and two tests now cover it. No image changed. A trial import of the same export matched production in every content field.

## 3. Not verified yet

- Answers from Anthropic and Novita, and the administrator sign-in and dashboard, on the public address.
- The first scheduled synchronisation (Sunday 27 December 2026, 03:00 IST).
- Automatic certificate renewal; the test request succeeded.

## 4. Resources

| | Measured in rehearsal | Limit |
|---|---|---|
| Backend | 282 MB | 1.5 GB |
| Frontend | 118 MB | 512 MB |
| Backup set (synthetic data) | 144 KB | – |

The server had about 11 GB of memory and 71 GB of disk free, and no swap. All limits together come to 3.5 GB while running.

## 5. Security notes and residual risks

- **Access:** Nginx asks for a pilot password before anything else and doesn't pass it on. The earlier site-wide password prompt was removed from the public hosted site on purpose; this one is only for the supervised pilot.
- **Unchanged from the VAPT:** the CSP still allows inline scripts (VAPT-08), `main` isn't protected on GitHub (VAPT-10) and the providers' data terms are unconfirmed (VAPT-17). Content-owner sign-off of the original corpus is still pending.
- **Shared server:** anyone with root or Docker access can read the secrets. A user with a local account could reach the loopback port and bypass the pilot password. A dedicated server avoids both.
- **Node.js 24.24.0 LTS** (supported until 30 April 2028) replaces version 20, which no longer receives security updates.
- **Decisions recorded on 2026-12-22:** 13-month analytics retention approved for this deployment only; last-four-digit screening stays on; automatic publication and YouTube collection stay off; pilot password stays; all three providers unchanged.
- **Analytics start empty.** Conversations, sessions and usage history were deliberately not transferred.

## 6. Results in production (2026-12-23)

| Item | Result |
|---|---|
| Address | `https://digiyatra.<server host name>`, Let's Encrypt certificate valid until 22 March 2027, HTTP redirects to HTTPS |
| Release | images `aea355d65eaa`, Compose file from `cedbc02` |
| Knowledge | 141 records (7 documents, 134 statistics) and 3 supplements, verified equal to production; 183 passages |
| Private and public security checks | passed: personal data, prompt injection, forged addresses, login limit, foreign origins, security headers, hidden API documentation |
| Sarvam | passed in English, Hindi and Hinglish, and for trial, airports, statistics, Driving Licence and video |
| Anthropic, Novita | **failed**: 503 in all three languages, cause being diagnosed |
| Administrator sign-in, dashboard | **failed**: the email or password typed was not accepted |
| Restart | database content, publication and index unchanged |
| Backup and restore | encrypted backup restored in a separate container with equal content |
| Exposure | only the frontend, on loopback; database, API and frontend ports closed from outside |
| Memory shortly after start | backend 175 MB, database 32 MB, frontend 49 MB, sync 51 MB |
| Other applications | unchanged after each stage: addresses, certificates, containers with start times, listening processes and Nginx files; Nginx was reloaded, not restarted |
