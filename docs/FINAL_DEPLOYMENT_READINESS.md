# Final integration and deployment readiness (Tasks 1–4)

Tasks 1–3 were verified on 2026-11-30 and merged into `main` (`a81332e`). Task 4 was verified on 2026-12-01 on `feature/priority-knowledge-retrieval` (§0). **Task 4 hasn't been merged. Nothing was deployed, provisioned or enabled.** Every production step below needs separate owner approval. Where this document differs from an older report or from `DEPLOYMENT_HANDOFF.md` §19, **this document wins**. It contains no secrets or private content.

## 0. Task 4: approved FAQ, source priority and final validation (2026-12-01)

Full results, limits and the MacBook file list: `PRIORITY_KNOWLEDGE_RETRIEVAL_REPORT.md` (the final review is in its §14). **Application code: `a44615d`.**

> **Not ready for an unsupervised customer launch.** On 184 new questions, scored once, the frozen code got **120 right (65.2%; target 90%)**, FAQ **24/36 (66.7%; target 95%)**, with **2 critical flight cases (target 0)**. The previous push got 100/184 (54.3%) with 3. One critical case was a real bug that could call some domestic trips eligible. It is fixed and broadly tested, but has no new independent score. The reply in the other case was correct, but it still counts.

- **FAQ approved for customer-facing use:** this exact file only. Recorded approver: *Issuing office (approval confirmed by project owner)*. Nothing else was approved. Content-owner sign-off of the **original** corpus is still **pending**.
- **Expected corpus: 176 chunks** (119 original + 57 primary) from **27 documents**, with `corpus_sha256` `c66686c9b72f…`. Both package inventories must show this, `chunks_by_tier` `{"1": 57, "3": 119}`, the release commit, `backend_worktree_clean: true` and an **empty** `withheld_pending_approval`. Any other result means **stop**. Below, "the expected corpus" means this one. **Before this release**, production serves the 119-chunk corpus (`adff17c04192…`).
- **Source order for each part of a question:** 1) the approved trial FAQ, 2) verified and published official records, 3) the original corpus. Newer verified official information replaces only the claims it covers. Replaced legacy text is never used as current fact.
- **From 1 January 2027 (Indian date),** trial answers say that the trial has ended, unless newer verified official information applies. No deployment is needed on the day.
- **Migration `0008_evidence_tiers`** adds one nullable analytics column. **Any older image needs the §8 stamp before it can start.**
- **Unchanged:** provider settings, sync schedules, production flags, caches (still off) and YouTube (still off).

- **Driving Licence: resolved, no longer a blocker.** On 2026-12-01, the project owner confirmed that Driving Licence is accepted for domestic registration and travel, after checking with the office and independently online. Domestic journeys use Aadhaar **or** Driving Licence, and this rule doesn't end with the trial. The international trial needs an Indian ePassport credential. This doesn't approve any other document.
- **`knowledge/deploy/phrases.json` is a required private file** (`phrases_sha256` `7956026c5d39…`). `reindex` doesn't create it, so transfer it privately. The packaging script stops without it, and both package inventories must show this hash. The phrases only help to find passages and never reach a model or a customer. The corpus and manifest are unchanged.

| Task 4 check | Result |
|---|---|
| **Independent set D: 184 questions, one run** | **120/184 (65.2%)**; targets missed. Previous push, same questions: 100/184 |
| Domestic trips wrongly "listed" in 11,830 new test questions | Previous push and frozen code **2,380** → **0** after the fix |
| Driving Licence policy: 12 questions × 3 languages × 3 mocked providers | **108/108** |
| Backend, offline / PostgreSQL 16.2 | **1,330 passed** / **347 passed**, 0 failures |
| Larger evaluation, **mocked**: strict / standard | **825/828** / 822/828, 0 critical failures |
| Retrieval P50 / P95 / P99, same benchmark run (frozen code, before the flight fix) | Previous push 4.2 / 46 / 55 ms → **7.0 / 62 / 90 ms** |
| Average complete request (estimated tokens) | **+1.8%** against the previous push; no saving |
| 1–50 simultaneous users, locally, mocked models | 17–21 requests/s, 0 failures |
| Browser tests, **mocked** / migration drill | 27/27 / 16/16 |
| Live model answers, Docker build | **Not tested** |

**Remaining blockers:** retrieval accuracy below target. Live tests of all three models, including the e-gate question, credential questions, unclear flight wording (which goes to the model) and new questions from outside the project, with a passing score agreed in advance. Content-owner sign-off of the **original** corpus. A check for automatic deployments before any merge. The Docker build, and Railway and Vercel settings. The migration 0008 rollback stamp (§8). Review of official records, and the trial's end on 31 December 2026. YouTube compliance.

## 1. Defects found and fixed in this review (Tasks 1–3)

Each was reproduced by a failing test before the fix.

| Defect | Effect in production | Fix |
|---|---|---|
| A source is due one interval after it *finishes*, which is just after the next cron start | Weekly sources refreshed every 2 weeks and fortnightly sources every 3 (`[0,2,0,2]` due instead of `[1,2,1,2]`) | 12-hour due grace (`DUE_GRACE`) |
| `captions.list` is documented as OAuth-only, and a refusal (401/403/404) failed the whole YouTube source | With an API key, video discovery could fail entirely | `captions.list` is **no longer called**. Availability comes from `videos.list` (`contentDetails.caption`) |
| The video cap also dropped known videos | Once the channel passed 60 videos, live videos could be marked withdrawn and the backlog skipped | Known videos are always refreshed. The cap limits new videos per run, and the cursor waits for the backlog |
| Unstable metadata (`discovered_via`, `caption_tracks`) changed the content hash | Unchanged videos were queued for review again | Stable provenance; `caption_tracks` is no longer stored |
| YouTube API data had no retention limit, and deleting a published record would have broken the publication digest, so the API would have kept serving the old index | Policy breach; deleted data could still be served | §3.1 |
| If every oEmbed check failed, the run counted as a success and wasn't retried for 14 days. An older test expected this | Failures looked like refreshes | It now fails and is retried weekly; that test was corrected |
| A video that returned, or whose metadata changed back, was blocked by its old row | It could not be served again | It returns to the review queue |
| One unavailable playlist (403/404) failed the source | No YouTube update | That playlist is skipped and counted |
| Video descriptions were not screened | Injection text or usage statistics could be stored | Statistics stripped; descriptions with injection text dropped |
| The API key was sent in the URL and missing from the log redactor | No leak found (`httpx` is held at WARNING), but URLs are easily exposed | `X-Goog-Api-Key` header, never forwarded on redirects; key added to the redactor |

**Runbook defect (not a code change): rolling back the image alone causes an outage.** Once the new migrations are applied (now up to 0008), an older image exits at start-up with `Can't locate revision identified by '0008_evidence_tiers'`. This was reproduced on SQLite and PostgreSQL. Use §8.

## 2. Test results for Tasks 1–3 (2026-11-30, after the fixes)

These are the earlier results. See §0 for Task 4.

| Check | Result |
|---|---|
| Backend, offline | **716 passed**, 7 skipped (PostgreSQL-only), 15 live tests deselected, 0 failed. One test (no video titles sent to AI providers) was added after that run and passed separately; the application code didn't change |
| PostgreSQL 16.2 (local socket only) | **260 passed** in one run: the PostgreSQL-only, retention, sync, review, social, history, admin, analytics, API, enrichment, FAQ and security tests |
| Ruff | Pass |
| Frontend typecheck, lint and production build | Pass (run before the retention change, which doesn't touch frontend code) |
| Expanded evaluation, **mocked** models: 92 intents × 3 providers × English/Hindi/Hinglish | 828/828, 0 critical failures |
| Browser E2E, **mocked** models, desktop and mobile | 27/27, 0 outbound attempts |
| `pip-audit` (lockfile), `npm audit --omit=dev` | No known vulnerabilities |
| Rollback drill on PostgreSQL: 0004 → 0007 → delete YouTube API data → stamp 0004 → old code's migration step → stamp 0007 → new code's migration step | Pass. All 12 source rows and the non-API record were kept, and the API record was deleted. Only the migration step was run, not the full API |

**Not verified:**
- Live answers from any of the three models: there are no provider keys on this server.
- Retention in real time: the tests use a simulated clock, and nothing has run on Railway.
- The real YouTube key: it can't be read from here, and no request was made with it. A request with a *fake* key confirmed only that Google reads the header.
- The Docker image build, and any current Railway or Vercel setting.

## 3. YouTube integration

- **Configuration:** `Settings.youtube_api_key` reads `YOUTUBE_API_KEY` (tested). An empty value falls back to oEmbed.
- **Discovery (mocked tests):** uploads, up to 10 playlists (first 50 items each), descriptions, duration, language, publication date and the caption flag. Only public videos on the official channel ID are accepted. Runs are fortnightly and incremental. Videos stay metadata-only and captions are never downloaded.
- **Quota:** usually about 5–20 units per run out of the default 10,000 a day. Each call costs 1 unit (retries excluded).

### 3.1 Data retention (Developer Policies III.E.4.d)

The policy page (last updated 2026-11-06) was read directly on 2026-11-30. Non-authorised data may be stored "not longer than 30 calendar days"; after that, the client "must either delete or refresh the stored data."

| Time since the last confirmed refresh | What happens |
|---|---|
| 14 days | Normal refresh. A failure is retried at each weekly run (days 21 and 28) |
| **22 days** | Hidden on every request and left out of index builds. The browser keeps chat history for 7 days, so a copy shown just before this expires by day 29 |
| **29 days** | Every stored version is deleted, whatever its status, with a one-day margin |

- **Refresh time:** `official_record.refreshed_at` (migration 0007) is the last time YouTube returned **exactly that content**. If it is empty, the first fetch time applies. Failed attempts never change it, and a newer version doesn't extend an older one. **Review changed videos within 22 days**: the version being served is no longer being refreshed and will be hidden.
- **What counts as YouTube API data:** every YouTube video record. oEmbed metadata is included as a precaution, because Google's pages don't say whether oEmbed is covered. Data API fields are no longer carried over when only oEmbed is used.
- **What is kept:** the approved corpus (including its video links), the account registry and authorised transcripts. Transcripts no longer copy the API's title or date; use `--title` for a title supplied by the office.
- **Deletion:** one transaction deletes the records, removes them from **every** publication and recalculates its digest, and clears the source's cursor and hash. Other published records can still be served and rolled back to. `sync-rollback` runs this clean-up first. A publication that was already invalid stays invalid.
- **Index copies:** a refresh, expiry or deletion triggers an index rebuild. Older copies are deleted after 60 seconds, including the start-up index if it holds YouTube data. In-place rebuilds also remove LanceDB's old versions. The FAQ cache never holds this data. YouTube titles aren't sent to the AI providers or kept in the server's conversation memory: the video line is added after the answer is saved, and earlier assistant text from the browser is ignored (tested).
- **When it runs:**
  - The time limit is checked on **every request**, using the local clock and no database or network call.
  - The API cleans up **at start-up and every hour**, even with serving off. It doesn't need YouTube, the weekly job or chat traffic, and makes no external request.
  - Every `sync-*` command, `ops-report` and `youtube-retention` also cleans up, including a scheduled run with source lookup turned off.
- **If clean-up fails:** it is logged and retried hourly, and lapsed data stays hidden. Index copies have 7 days of retries before the deletion deadline; database deletion has one day before the 30-day limit. **If the API is stopped or asleep and no sync command runs for longer than that, nothing can delete the data.** Keep the API running, or run `python -m app.cli youtube-retention`.
- **Recovery:** the next successful sync stores the videos again. Records deleted at the deadline lose their review decisions, including rejections, so those videos **need review again**. Without an API key, IDs that came only from an operator's list must be imported again.
- **Monitoring:** `youtube-retention`, `ops-report` and `sync-status` show the oldest refresh, the next deadlines and anything overdue. `overdue_for_deletion` must be 0. `youtube-retention --delete-all` deletes all of it immediately.

**Copies the code can't delete:**
- **Database backups:** a Railway monthly backup is kept for 89 days, longer than the limit. Once YouTube syncing starts, use daily (6 days) or weekly (27 days) backups. A backup can already contain data up to 29 days old, so even these can go past 30 days. **The owner needs to decide how to handle this before enabling YouTube.** Delete manual backups and dumps promptly. After a restore, run `youtube-retention` before serving. The pre-deployment backup (§7 step 0) is taken before any YouTube data exists.
- **Browser history:** it is removed the next time the site loads or saves history. A browser that never reopens the site keeps its copy.
- **Operator copies:** exports no longer include YouTube API records, and imports skip any in older bundles. Review packs hold only their record IDs and hashes; read the metadata with `sync-pending`, and don't save its output. Delete packs and any older exports after use.
- **PostgreSQL:** deleted rows can't be queried, but their disk space is reused only after normal vacuuming. Write-ahead logs and any point-in-time recovery have their own retention. Check those settings too.

### 3.2 Other YouTube API policy requirements

This is a technical review, not legal advice. "Met" refers to this code, not to Google's approval.

| Requirement | Status |
|---|---|
| **III.A.1:** link to YouTube's Terms of Service, and say in our own terms that users agree to them | **Not met.** Neither is on the site |
| **III.A.2:** users must agree to a privacy policy before using the features. It must be easy to find, say that YouTube API Services are used, link to Google's Privacy Policy, and explain data use, sharing and device storage | **Not met.** The site links only to the Digi Yatra Foundation's policy. This POC needs its own, approved by the owner |
| **III.F.2 and Branding Guidelines:** show YouTube as the source using its brand features, and link back | **Partly met.** Video sources are labelled "YouTube video" and link to YouTube. Text alone may not meet the brand-feature rule, so check the Branding Guidelines, including video links in the answer text |
| **Policy guide and III.I.4:** show titles unmodified, and don't modify or replace API content | **Fixed for display; storage needs review.** Sources show the exact title, with no description excerpt and no invented publication date. Stored descriptions are still filtered for safety; they aren't shown or used to choose videos, but are indexed. Confirm that this is allowed, or stop storing them |
| **Policy guide:** don't "merge or combine" API data with other data | **Needs review.** Video recommendations are separate and never used as evidence, but they appear in the same answer and Sources list as other material |
| **III.E.4:** keep data current, with no derived metrics | **Met for this design.** Refreshed every 14 days; no statistics are requested and no metrics are created. Delayed review can leave a changed title out of date for up to 22 days, so review changes promptly |
| **III.E.1, III.E.6 and III.I.7:** no audiovisual downloads, scraping or separated audio | **Met.** No captions or media are downloaded; transcripts come only from the organisation |
| **III.I.14:** use only YouTube API Services to access API data | **Needs review.** With a key, scheduled syncing uses only the Data API. oEmbed is used without a key and by `sync-import-videos`. Its status is undocumented, so prefer the Data API and avoid that import until this is settled |
| **III.D.1:** exactly one Google Cloud API project for this app, and confidential credentials | **Credentials met in the code** (§3). The owner must confirm the project is used only by this app |
| **III.D.3, ToS §15:** no quota circumvention | **Met in the code.** Low usage and one key |
| **III.D.4:** access may be reduced after 90 inactive days | The 14-day sync keeps it active once enabled |
| **Authorised-data rules** (OAuth consent, revocation) | **Not applicable.** The code doesn't use OAuth or YouTube user accounts |
| **Requests to delete stored user data** (III.E.4.g) | Include a contact and a deletion process in the privacy policy. The app stores no YouTube user data; chat can be cleared in the browser |
| **Player and Made for Kids rules** | **Not applicable to the current design.** There is no embedded player; review these rules before adding one |
| **AI and machine learning** | Not found in the pages reviewed. That is not permission, so check again before launch. YouTube titles aren't sent to the AI providers (§3.1) |

**Launch gate:** before making YouTube metadata available to the public, the owner must settle the **Not met**, **Partly met** and **Needs review** items, and the backup decision above. Until then, keep YouTube turned off: leave `YOUTUBE_API_KEY` off `knowledge-sync` **and** run `python -m app.cli sync-disable yt-channel-digiyatrafoundation` before the first sync. Without a key, the source would otherwise use oEmbed. Don't run `sync-import-videos` either. The rest of the release can go ahead.

**Which service needs the key:** only `knowledge-sync`. The API never calls YouTube, and Vercel must never have the key. First check where the variable is now (names only; don't reveal the value):

| Where it is now | What to do |
|---|---|
| Project → Shared Variables | On `knowledge-sync`, set `YOUTUBE_API_KEY=${{shared.YOUTUBE_API_KEY}}`. Don't share it with the backend |
| Backend service | Preferred: enter it directly on `knowledge-sync`, confirm a run, then remove it from the backend. Temporary alternative: `${{<backend-service-name>.YOUTUBE_API_KEY}}`. The reference breaks if the backend's copy is removed |

Railway doesn't document references to **sealed** variables, so don't rely on one. Set the value directly on `knowledge-sync` and seal it there if wanted (this can't be undone). In Google Cloud, restrict the key to **YouTube Data API v3**. Don't use an HTTP-referrer restriction, because this is a server-side job. An IP restriction needs a fixed egress IP.

## 4. Railway configuration migration (hard cutoff 2027-01-01)

**Verified on 2026-11-30:** Railway's Config as Code page says existing files work for legacy services "until **2027-01-01**", and the Infrastructure as Code (IaC) page calls it a "hard cutoff". New services cannot opt in. Neither page mentions an extension; the 2026-12-01 date in older reports is out of date.

Two facts decide the procedure:
1. **File values are never copied to the dashboard.** When the file stops being read, the dashboard values apply. An older report says they were set explicitly; check that.
2. **`railway config apply` deletes resources missing from the IaC file.** The IaC reference doesn't document a Dockerfile path, restart policy or cron schedule. **Don't run `railway config apply`.** Railway's own route is `railway config migrate --apply`, then `cutover`. `--apply` only writes a file, and neither command deploys, but this rollout doesn't need them.

**Procedure: dashboard settings only, after the backend release (§7 step 2) is stable and before 2027-01-01**
1. Record the backend's current settings and take screenshots without variable values.
2. Set these on the **existing** backend service, then review Railway's staged changes. They should list only these settings:

   | Setting | Value |
   |---|---|
   | Variable `RAILWAY_DOCKERFILE_PATH` | `backend/Dockerfile` (root directory unchanged) |
   | Start command | `./scripts/start.sh` |
   | Health check | `/api/v1/health`, timeout 120 s |
   | Restart policy | On failure, 5 retries |
   | Replicas | 1 |

3. If **Config File path** is set, clear it. With no path set, Railway still reads a root `railway.toml`, so step 4 is also needed. Railway doesn't document this rule for `railway up` uploads; the context in step 4 avoids relying on it.
4. Deploy the backend from `.cache/railway-context-sync`. Apart from having no `railway.toml`, it is the same as the API context. The service's start command decides what runs.
5. Check the logs, health, public URL, database and replica count. Only then delete `railway.toml` from the repository in a separate commit. Update `make_railway_context.sh` (it copies that file) and `.dockerignore` in the same commit.

Don't change the Postgres service, domains, other variables, billing or spending limits. **To undo before the cutoff:** restore the Config File path if there was one, then deploy a context that contains `railway.toml`.

## 5. Synchronisation service (designed, not created)

| Setting | Value |
|---|---|
| Service | One service, `knowledge-sync`, in the existing project and environment. No domain, volume or health check; 1 replica |
| Source | `.cache/railway-context-sync` through `railway up` (never GitHub: the corpus is private) |
| Start command | `./scripts/sync.sh` |
| Cron | `30 21 * * 6` UTC = Sunday 03:00 IST. Railway may start it a few minutes off schedule and skips a run if the previous one is still active |
| Restart policy | Never |
| Variables | `DATABASE_URL=${{Postgres.DATABASE_URL}}` (use the real service name), `ENVIRONMENT=production`, `RAILWAY_DOCKERFILE_PATH=backend/Dockerfile`, `KNOWLEDGE_AUTO_PUBLISH_ENABLED=false`, `OFFICIAL_SOURCE_LOOKUP_ENABLED=false` at first, `YOUTUBE_API_KEY` (§3). No AI provider keys |

- **Production configuration check:** it runs in the API app, not in the sync CLI. If the first run reports missing configuration, stop and check. Don't copy the backend's secrets across.
- **Safe first deploy:** Railway doesn't document whether a new cron service runs on its first deploy. With lookup set to `false`, the job runs migrations and exits with code 3 without fetching anything. Railway may show that run as failed, which is expected. This is why the backend is deployed first.
- **Termination:** the job closes its connections and exits. The default run limit is 900 s, and a watchdog stops the process 60 s later. A database lease prevents overlapping runs.

**Extra monthly cost (an estimate; nothing has been measured on Railway).** Rates checked 2026-11-30: $0.000463 per vCPU-minute, $0.000231 per GB-minute, $0.05 per GB egress.

| Case | Per run | Per month (4.35 runs) |
|---|---|---|
| Expected: 2 min, 0.3 GB, 30 CPU-seconds | $0.00037 | **about $0.002** |
| Deliberately high: 1 vCPU and 1 GB for 16 min | $0.011 | **about $0.05** |

- The deliberately high case is **not a billing cap**: it assumes 1 vCPU and 1 GB, and excludes manual runs.
- Plan credit may cover the cost. Not included: container start-up, builds, taxes, egress, and small Postgres growth (the local database is about 0.5 MB).
- There is no Redis, extra database, always-on worker or paid API. YouTube uses free quota.
- Railway's cron page doesn't state how cron jobs are billed, so compare actual usage after two runs. Reaching a compute **hard limit stops all workloads**. Check the remaining headroom, but don't change the limit.

## 6. Merge, package and access status

- **Merge:** `main` (`a81332e`) is an ancestor of `feature/priority-knowledge-retrieval`, so the merge is a fast-forward with no conflicts. Migrations 0001–0008 are in one chain.
- **Private files and secrets:** path and secret-pattern scans of every branch commit were clean. The only `.env` files tracked are the `.env.example` templates.
- **Unfinished code:** a marker search (TODO, FIXME, NotImplemented) of the backend app and frontend source found nothing.
- **Automatic deploys:** GitHub shows no deployments or commit statuses, so there is no sign of any. The token can't list webhooks. **Before merging, check that neither Railway nor Vercel deploys `main` automatically.** A GitHub build of the backend has no private corpus.
- **Packages:** `scripts/make_railway_context.sh` and the same script with `--job` build the private contexts. Use them only if the inventory shows the commit being released, `backend_worktree_clean: true` and the expected corpus (§0).

**Deployment access: use the MacBook for this release.** Hostinger can keep the files separate, but not the risk:
- **Railway CLI:** it stores its login in `~/.railway`, and its config source shows no setting to move that folder. Isolation means changing `HOME` for that one process.
- **Vercel CLI:** it supports `--global-config DIR`, and tokens can be limited to one project with an expiry date.
- **Why not Hostinger:** other projects share this server. Any process running as this user could read a stored token. A Railway project token covers the whole environment and can manage its variables. A Railway browser login has wider access.

If the owner later accepts that risk:
1. Pin the CLIs under `.tools/`, with npm's cache inside the project. `@railway/cli` downloads its binary from GitHub Releases after install, so review that first.
2. Run Railway as `HOME=$PWD/.tools/railway-home .tools/…/railway …` for that command only, with mode 0700 folders.
3. Run Vercel as `vercel --global-config $PWD/.tools/vercel-config …`.
4. Sign in to Railway with `railway login --browserless` and approve the code in a browser. Alternatively, create an environment-scoped project token in the dashboard. For Vercel, create a project-scoped, expiring token in the browser. Enter tokens at a hidden prompt, never in chat or on a command line.
5. Link only the **existing** projects, never run `railway init`, and revoke access afterwards.

On the MacBook, check the existing logins with `railway whoami` and `vercel whoami`. If one has expired, run `railway login` or `vercel login`.

## 7. Deployment plan (each step needs approval)

**0. Before starting**
- Check for automatic deploys (§6), spending headroom, and the Railway and Vercel project and service names.
- In Railway, open the Postgres volume's Backups tab. Take a manual backup and confirm it is listed. If backups aren't available on this plan, make a private `pg_dump` from the MacBook. **Don't continue without a backup.** Once YouTube syncing is on, backups must also follow §3.1.
- Record the current backend and Vercel deployment IDs, the release commit, and the current health result (119 chunks before this release).

**1. Merge:**
```bash
git fetch origin && git switch main && git pull --ff-only
git merge --ff-only origin/feature/priority-knowledge-retrieval
git push --dry-run origin main && git push origin main
```
On the MacBook, update the checkout the same way, add the private files listed in the Task 4 report (§12), including the **approved manifest**, and set up `backend/.venv`. Don't run `approve-source` again. Then run `reindex` and the tests, build both contexts, and check both inventories against §0.

**2. Deploy the backend** with `OFFICIAL_KNOWLEDGE_SERVING_ENABLED=false`, `KNOWLEDGE_AUTO_PUBLISH_ENABLED=false` and `FAQ_CACHE_ENABLED=false`. Leave other variables alone.
```bash
railway up .cache/railway-context --path-as-root --no-gitignore --project <project-id> --environment production --service <backend-service> --detach
```
This is also the first real Docker build. If the build fails, the database is untouched.

**3. Migrations:** `start.sh` applies 0005–0008 (if production is still on 0004) before the API starts. They only add tables, columns and indexes. Check the log, then health: `migrated: true`. **If migrations ran but the release is unhealthy, follow §8 straight away.** The old container may still be serving, but it can't restart.

**4. Existing knowledge:** confirm the expected corpus (§0): **176 chunks**. Also check admin login and analytics. Confirm that the existing reviewed PIB and DigiLocker supplements still answer. Don't reset the database or re-run ingestion of the raw documents.

**5. Reviewed supplemental knowledge:** there is **nothing human-reviewed to import yet**. The local database's 15 `verified` records were auto-approved by a development-only setting and don't name a reviewer.
- **Correction:** an earlier version of this document said a plain import would carry them over as verified. That was wrong: `sync-import-bundle` changes any approval without a named reviewer to `pending_review`. Seven of the 15 are YouTube videos, which are no longer exported.
- **Plan:** collecting records in production (step 9) is simpler. If a bundle is needed later, `--as-pending` is still recommended, because it also sends reviewer-approved records back for review:
```bash
python -m app.cli sync-import-bundle <file> --as-pending --dry-run
python -m app.cli sync-import-bundle <file> --as-pending
```
Then a named reviewer decides.

**6. Deploy the frontend after the backend:** use the existing Vercel project (Root Directory `frontend`) and the MacBook's existing link. Check the project name, then run the same production command as before (`vercel --prod`). No new variables are needed. From reading the code, the new frontend also works with the previous backend: the new response fields are optional and clearing server context is best-effort.

**7–8. Create `knowledge-sync`** with the §5 settings and lookup set to `false`. Add the key as described in §3 **only after the §3.2 launch gate is cleared**. Until then, in the running backend container, run `python -m app.cli sync-disable yt-channel-digiyatrafoundation`. Then deploy:
```bash
railway up .cache/railway-context-sync --path-as-root --no-gitignore --project <project-id> --environment production --service knowledge-sync --detach
```
Confirm that no source was fetched. Leave the cron schedule unset until step 9 succeeds, if Railway allows it. Otherwise, do step 9 before the next scheduled time.

**9. First sync:** set `OFFICIAL_SOURCE_LOOKUP_ENABLED=true` on `knowledge-sync` **only**, apply the change and set the cron schedule. If that doesn't start a run, start one:
```bash
railway cron run --project <project-id> --environment production --service knowledge-sync
```
- **Process:** it must exit. Exit codes 1 and 2 need investigating.
- **Logs:** look at the failure reasons. `budget_exhausted_remaining` means some sources are still due, so run it once more. The Foundation site is expected to be blocked.
- **YouTube (only if enabled):** `youtube-retention` should show `overdue_for_deletion: 0`. The source's `quota_note` should say "units used". If it says the key isn't configured, the job used oEmbed.
- **Cost:** record the run time and usage.

**10. Review, then enable serving.** In the running backend container (`railway ssh`, if available), from `/app/backend`:
```bash
umask 077; python -m app.cli sync-review-report --out /tmp/review
# A named reviewer edits the decision sheet; every group defaults to "defer"
python -m app.cli sync-review-apply /tmp/review/<pack>.decisions.json --reviewer "<name>"
python -m app.cli sync-publish && python -m app.cli ops-report
```
Copy the pack and the edited decision sheet out privately **before** any restart, because `/tmp` is temporary. Once a publication exists, set `OFFICIAL_KNOWLEDGE_SERVING_ENABLED=true` on the backend. Check the expected corpus (§0) plus the published records. Keep auto-publish off.

**11. Live models:** the owner sets the spending caps. Run this on the MacBook, reading the secret at a hidden prompt:
```bash
cd backend
read -rs PROXY_SHARED_SECRET; export PROXY_SHARED_SECRET
PYTHONPATH=. .venv/bin/python -m evaluation.expanded --live --url https://digiyatra-chatbot-poc.vercel.app --inr <cap> --usd <cap>
unset PROXY_SHARED_SECRET
```
Review Sarvam, Anthropic and Novita separately in English, Hindi and Hinglish. A provider failure must never switch to another provider.

**12. History on the production site:** in a fresh browser profile, check these by hand with made-up, non-personal questions:
- refresh, browser restart and follow-up questions
- switching model and language
- Clear, including while an answer is loading

These chats count in production analytics, so keep them few. Run the expiry and redaction tests only on the synthetic stack. Never run the E2E scripts against production.

**13. Security review:** repeat the public checks for health, 401 and 404 responses, cookies, CSP and headers, rate limiting, and secrets in the browser bundle. Check the sync logs for secrets and confirm that the backend and Vercel don't have the YouTube key. Confirm that chat doesn't fetch external sources, then update `SECURITY_AUDIT_REPORT.md`. This is not a CERT-In certification.

**14.** If a release fails, follow §8. Once it is stable, complete §4 before **2027-01-01**.

## 8. Rollback

| Failure | Action |
|---|---|
| Build failed, or the database is still on 0004 | Leave or redeploy the previous version. No database change is needed |
| **The database is on 0008 and an older backend is needed** | Use the procedure below **before** starting or restarting the old image |
| Bad published knowledge | `python -m app.cli sync-rollback`, or set `OFFICIAL_KNOWLEDGE_SERVING_ENABLED=false` |
| Sync problem | Remove the cron schedule, set `OFFICIAL_SOURCE_LOOKUP_ENABLED=false` on `knowledge-sync`, and stop any active run. Serving continues from the last publication |
| Frontend problem | Promote the previous Vercel deployment. The backend can stay on the new version |
| Database damage | Stop writes and get owner approval. Restoring the Railway backup **loses later data**. It creates a new volume and leaves the old one unmounted |

**Older backend after migration 0008 (keeps all data except YouTube API metadata):**

Use the version the **older image** expects. Check it in that commit's `backend/migrations/versions`:
- `0004_supplemental_knowledge` for the production version before Tasks 1–4
- `0007_youtube_retention` for `a81332e` (Tasks 1–3). That version enforces YouTube retention itself, so skip `--delete-all` in step 2

The drill tested both versions. Step 2 uses 0004 as its example. The new column is nullable, so older code can still write to the table.
1. Pause the cron schedule and make sure no sync is running, because `sync.sh` also runs migrations. Take a backup. Prefer turning off flags or fixing forward if the new backend is healthy.
2. In the **new** release's environment (`/app/backend`, or the matching MacBook checkout connected privately to production), run `python -m app.cli youtube-retention --delete-all` **first**. The old release can't enforce the 30-day limit. Check that `api_derived_records` is 0 and delete any backup from step 1 in time (§3.1). Then run `python -m alembic stamp 0004_supplemental_knowledge`. This changes only the version marker. Don't run `downgrade`, which drops tables. Don't restart the new image now: it would try to create tables that already exist, and fail.
3. Roll back straight away to the recorded Railway deployment. This restores its image **and custom variables**. Retention of removed images depends on the plan: 72 hours on Hobby, 120 hours on Pro. If the image is gone, rebuild the recorded production commit with its matching private corpus. Don't assume that commit is the old `main`. Check health, then variables.
4. Before any new release, pause the old service's restarts and deploys. From the new release's code, run `python -m alembic stamp 0008_evidence_tiers`, then deploy the new version straight away. The old image can't restart after this stamp. If a newer release adds migrations, still stamp 0008 first, so that its start-up applies only the later ones.

**Keep access to a working environment for the new release's code** in case its container won't start. Without one, the stamp can't be run.

## 9. Pending content (does not block deployment preparation)

- **Local review queue:** **122** records (118 website and document records, 4 social posts). Nothing was approved in this review. Production will build its own queue. Sign-off of the original manifest is also pending.
- **Office FAQ:** **approved** and ingested in Task 4, for this exact file only (§0). A future version needs its own file hash, review, approval and backend deploy. Scraping never overwrites it. Website captures of allow-listed Foundation pages use `sync-import` and always need review. No architecture change is expected for formats the pipeline already reads (Markdown, DOCX, CSV); convert and check other formats first.
- **Transcripts (VTT/SRT)** use `sync-import-transcript`. **Official X and LinkedIn exports** use `sync-import-social`. Both exist now, and consequential content needs review. Instagram and Facebook imports stay refused until an official account is verified.
- **Foundation website:** still blocked for automated collection (HTTP 403 when last checked on 2026-11-25). No workaround was attempted.
