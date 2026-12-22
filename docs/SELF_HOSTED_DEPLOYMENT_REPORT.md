# Self-hosted deployment report

Date: 2026-12-22 · Security release on `main`: `37c2495` · Deployment files: branch `feature/self-hosting`

**Status: prepared and rehearsed, NOT deployed.** No container has been started, no image built and no shared Nginx, DNS or firewall setting changed. Those steps need the owner. The hosted Railway and Vercel deployment is still the live one.

Setup steps: [`HOSTINGER_DEPLOYMENT_GUIDE.md`](HOSTINGER_DEPLOYMENT_GUIDE.md) · Operation: [`SELF_HOSTED_OPERATIONS_RUNBOOK.md`](SELF_HOSTED_OPERATIONS_RUNBOOK.md)

## 1. Release

- `feature/privacy-guardrails` was reviewed against the VAPT tracker and fast-forwarded into `main`, without a force push. The secret scan of its commits found nothing, and no private file is included.
- One commit was added first: `frontend/vercel.json` turns off Vercel deployments triggered by Git pushes. After the push, GitHub showed no deployment, and both live sites still served the same builds. A Railway build from GitHub would also fail, because the private corpus isn't there.

## 2. How it was tested

The project account has no access to the Docker daemon. The stack was therefore rehearsed as ordinary processes on loopback: the exact environment Compose resolves for each service, the audited release files, the real `start.sh`, the image's own frontend build steps, a new PostgreSQL 16.2 cluster set up by the real init script, and a private Nginx instance using the real site file. **AI providers were mocked and the "production" knowledge was synthetic.**

| Area | Result in rehearsal |
|---|---|
| Compose file | Valid. Only the frontend publishes a port, on loopback |
| Database set-up | Roles and grants created; superuser refused over the network; wrong password refused; runtime role can't open other databases; no password in the server log |
| Migrations | Up to `0008_evidence_tiers` as the owner role, 42 grant statements |
| Knowledge transfer | 7 documents, 134 statistics and 2 supplements exported, imported, published by the sync role and verified equal; index 183 passages, the same number as production. Damaged, altered and unapproved exports refused |
| Client address | Forged forwarding, `X-Real-IP` and signature headers changed neither the login throttle nor the chat limit; a different real address had its own limit |
| Personal data | Aadhaar, phone, passport, email and last-four-digits messages rejected in English, Hindi and Hinglish, with no provider call and nothing logged |
| Providers (mocked) | All three in all three languages; Anthropic workspace header sent; no visitor identity sent |
| Knowledge answers | Trial dates, domestic Driving Licence, airport count, statistics and curated video |
| Administrator | Hidden password prompt; other origins refused; Secure, HttpOnly, SameSite=Strict cookie; dashboard and analytics |
| Sync | One run at a time (second run skipped); next run Sunday 27 December 2026 03:00 IST; a hung run is stopped |
| Backup and restore | Encrypted; restored into a separate PostgreSQL; schema, record, supplement and administrator counts and publication digest equal |
| Restart | Analytics, feedback, administrator and index survived a backend restart, without an index rebuild |

Automated tests: 282 targeted release tests, 32 database privilege tests, 158 expiry, statistics, sync and self-hosting tests, and 39 of 39 browser checks against the self-hosted frontend build. The full historical suite and the VAPT were not repeated.

**Problems found and fixed on the way:**
- Importing knowledge into a new database would have switched YouTube collection on. The import now forces it off.
- The published statistics and reviewed supplements weren't in any file on the server, and the existing bundle doesn't carry the supplements. The new export covers both.
- Next.js writes a small cache at run time and the frontend's user couldn't have read owner-only assets. Both are handled in the image and Compose file.

## 3. Not verified yet

- Image builds, container networking, volumes and limits in Docker; PostgreSQL 16.16 (the image) rather than 16.2.
- Real production record counts: the export hasn't been run.
- Production's answer settings (`KNOWLEDGE_ENRICHMENT_ENABLED`, `CONVERSATIONAL_ANSWERS_ENABLED`, `SARVAM_MAX_TOKENS`). The export reports any that differ from the defaults.
- Live answers from the three providers, TLS, DNS and the public address.
- That the server's other applications are unaffected by the new containers.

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
- **Node.js 20** no longer receives security updates. It was kept because it is the tested version.
- **Analytics start empty.** Conversations, sessions and usage history were deliberately not transferred.

## 6. To be completed after deployment

| Item | Value |
|---|---|
| Final URL | pending |
| Deployed release | pending |
| Production publication and record counts | pending |
| Live acceptance result and cost | pending |
| First backup and restore check in Docker | pending |
| Other applications unaffected | pending |
