# Task 4: primary FAQ and three-tier knowledge retrieval

Verified 2026-12-01 on `feature/priority-knowledge-retrieval`, based on `main` at `a81332e`. Code commit: **`6e8a851`** (this report is in a later, documentation-only commit). **Nothing was merged, deployed, enabled or approved.** This report contains no FAQ text, route rows or secrets.

## 1. Status

| Item | Status |
|---|---|
| Three-tier retrieval | Done, shared by all three providers |
| Primary FAQ | Ingested for **local testing only** (`local_test`) |
| Approval of the primary FAQ | **Pending. Nobody has been recorded as the approver** |
| Production package | Contains only the original 119 chunks. The primary FAQ is **withheld** until it is approved |
| Live answers from the three models | **Not tested.** There are no provider keys on this server. Every AI result below uses mocked models |

## 2. Architecture

```
question ─► up to 3 parts (facets): scope = trial | domestic | neutral, flight details, dates
   each part ─► TIER 1  primary FAQ          own matcher; covers the part? ─► stop
            └─► TIER 2  verified official    only for what is still open ─► enough? ─► stop
                                             (plus the reviewed PIB/DigiLocker statements)
            └─► TIER 3  original corpus      minus statements that newer knowledge replaced
   ─► applicability, contradictions ─► bounded evidence (best passage of every part first)
   ─► the selected provider ─► citation and sentence grounding
```

- **Code:** `app/rag/tiers.py` (question parts, scope, primary matching), `app/rag/retriever.py` (`plan` → `complete` → `lower`), `app/rag/routes.py` (flight matching), `app/services/trial_answers.py` (fixed wording), `app/rag/clock.py` (Indian dates).
- **No model decides the tier.** No extra model call, service, database, cache or worker was added, and chat never contacts an external site.
- **Isolation:** tier 1 has its own in-memory matcher. Its text is left out of the other tiers' BM25 and TF-IDF weights. On the same corpus, legacy rankings **and scores** matched the previous code for the two questions compared directly. A unit test covers the isolation.
- **Metadata:** every index row has a `source_tier` (1, 2 or 3). Primary rows also carry `source_id`, `document_type`, `authority`, `publication_date`, `source_version`, `effective_from`, `expires_on` (effective until), `supersedes`, `applicable_topics`, `language`, `scope`, `content_hash` and `approval_status`. `applicable_topics` is descriptive: matching doesn't use it. Official rows get the equivalent fields that exist for them. Legacy rows get their tier in the index, so their JSON lines don't change.

### 2.1 When a tier is enough

| Rule | Value (`app/rag/tiers.py`) |
|---|---|
| A primary record answers a part by itself | It covers at least 0.55 of the part's weighted terms, scores at least 0.45, and its **heading** matches |
| A primary record counts as evidence at all | Coverage of at least 0.40 |
| A question that doesn't mention the trial | Only records marked for all journeys or shared rules (score of at least 0.60), or a near-exact match with a heading that doesn't name the trial. Except for records marked for all journeys, lower-tier evidence is added too |
| Tier 2 makes tier 3 unnecessary | Coverage of at least 0.75, a score of at least 0.35, and at least 0.8 × the best tier 3 score. Otherwise tiers 2 and 3 are ranked together |

There is no tier score multiplier. The primary thresholds were set using the private question set. In the last calibration run, correct matches had coverage of at least about 0.60, apart from one route-list question that now uses a structural tag. Apart from the helpdesk phone-number question, uncovered trial questions were at most about 0.35. That one overlaps on purpose (about 0.59): the document has a support email but no phone number. These thresholds were set and tested on the **same** questions, so the coverage results are not an independent test. The tier 2 thresholds are conservative defaults checked with synthetic records, because no real tier 2 corpus has been approved yet.

### 2.2 Dates and replaced information

- **Each record has its own window.** 42 of the 57 primary chunks apply only from 1 November to 31 December 2026 (Indian dates). The other 15 stay valid, for example physical documents and what happens to data after the trial. Each record is checked on every request.
- **From 1 January 2027:**
  - The chatbot never presents the trial as current.
  - "Can I use it today?" gets a fixed reply saying when the trial ended and that no extension is verified.
  - Historical questions are still answered, with the trial dates first. Sentences about the ended evidence that claim it is current are removed.
- **Newer official information wins only for the claim it covers.** The record must be verified, published, within its dates, and carry a **source-stated** date after the FAQ's. Primary records that contradict it on a date, version, number of hours or Yes/No are dropped. Our own fetch date never counts. A current reviewed announcement can also replace an expired trial.
- **Limits of the contradiction check:** it compares only those values, not meaning. Human review of tier 2 records remains the safeguard for other conflicts.
- **Old statements stay replaced.** The legacy "domestic only" and "ePassport roadmap" answers can't be retrieved, even after the trial ends. The old airport list is hidden while a newer published official count applies. It can still be used for answers clearly labelled as historical. Nothing was deleted.
- **Manifest conflict C4:** its internal guidance now says that newer trial evidence takes precedence. The legacy chunks didn't change.

### 2.3 Flights and routes

Flight questions use **exact matching on the 15 rows**, not similarity. Airline names and codes, IATA codes, common city spellings (English, Hindi and Hinglish) and flight numbers are recognised. Eligibility comes only from the private rows; the code contains only public airport and airline names.
- A pure eligibility question gets a fixed, cited answer **with no model call**, so every provider gives the same answer. Mixed questions go to the model with the route table as evidence.
- The answer separates a listed flight, an unlisted flight, the wrong route, and an airline or departure airport that isn't listed. It also handles transit, arrivals and missing details.
- The "all flights" rows apply only to Air India's direct international flights from the two listed airports. They never extend to other airports, Air India Express or IndiGo.
- Each answer that checks the list says it isn't live flight status. When listed flights are shown, it also says terminal-entry availability doesn't guarantee the boarding gate. If details are missing, it asks for flight details but never a PNR or passport number. Delay or status questions still get the live-status reply.

### 2.4 Behaviour that would have overridden the FAQ

| Existing behaviour | Now |
|---|---|
| The PIB announcement replaced all evidence for international questions | It is used only for a part the FAQ leaves open |
| An expired announcement ended the reply, even if newer evidence existed | Newer tier 2 evidence is checked first |
| "My ePassport" and "my flight" were refused; "is my flight…" was always treated as live status | Answered from the document. Drafts, account access and real-time questions are still refused |
| The prompt and the completeness check put domestic rules first for international questions | Skipped when the FAQ or newer trial evidence is used |
| Qwen alone pinned legacy documents for some questions | Skipped when the FAQ or newer trial evidence is used |
| Hinglish "beta" (son) was applied to "in Beta"; "chalega" (will it work) was read as "continue" | Both corrected |
| The bilingual pattern was recompiled on every call | Compiled once |

### 2.5 Caches, sources and analytics

- **Cache:** the reviewed-FAQ version now includes the priority policy, every tier's content and a new answer-rules revision. Older entries therefore become stale. Questions the primary FAQ answers skip the cache, and time-limited or replaced passages can't be cached. No cache was enabled. There is no semantic cache.
- **Conversation:** only the user's own earlier questions provide context. Earlier assistant replies are still labelled as not evidence.
- **Sources panel:** it shows the document title, section and date (23 November 2026), labelled "FAQ document". It doesn't show the private filename, a path or an invented URL. No matching public page has been verified, so the FAQ isn't linked.
- **Analytics:** migration `0008_evidence_tiers` adds one nullable column, for example `1,2`. It stores no text or identifiers. The API also returns `source_tier` for evaluation; the interface doesn't show it.
- **Synchronisation:** schedules, review, publication and YouTube retention rules weren't changed. Official records now also get tier metadata. Scraping can't overwrite the primary FAQ. A new version needs its own hash, review and approval. No YouTube feature was enabled.

## 3. Primary FAQ: integrity and provenance

| Check | Result |
|---|---|
| SHA-256 | `100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab`: **matches** the expected value, and ingestion refuses any other file |
| Document date | 23 November 2026, read from the file and checked against the manifest |
| Structure | **37** questions with their complete answers, **5** overview sections (including the guides) and **15** exact route rows linked to their question |
| Provenance | Supplied by the owner's office and recorded as the intended primary source. The file itself says it came from website content. This has not been independently verified |
| Removed line | The closing line naming an internal source-code path isn't passenger information, so it isn't indexed. The original file wasn't changed |
| File permissions | Uploaded as `root`, world-readable, inside a private (0700) folder. Not changed |

### 3.1 Corpus

| | Before | Local, approval pending | Production package now | After approval |
|---|---|---|---|---|
| Documents / chunks | 26 / 119 | 27 / **176** | 26 / **119** | 27 / **176** |
| `corpus_sha256` | `adff17c04192…` | `96b0a15b7513…` | `adff17c04192…` | **`c66686c9b72f…`** (simulated in a temporary copy) |

- All 119 original lines are **byte-identical and in the same order**. The hashes of the 37 original files are unchanged.
- A fresh ingestion produces the same corpus. The DY-IPT draft is still excluded.
- **A problem fixed on the way:** files are numbered alphabetically, so just adding the new file, even unlisted, renumbered the legacy chunks. Primary and unlisted files are now processed last.

### 3.2 Approval

`local_test` is a separate status that production rejects in three places: the corpus loader, the application start-up, and the packaging script. Older code also refuses it. The manifest won't load an "approved" primary document without a named approver, a date and the matching hash.

**The action for you:** the person with authority to approve the content reviews the file. On the machine that holds the private files, run this from `backend/` with their real name or role:

```bash
.venv/bin/python -m app.cli approve-source INTERNATIONAL_PASSENGER_TRIAL_FAQ.md \
  --sha256 100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab \
  --approver "<real name or role>"
EMBEDDING_PROVIDER=lexical .venv/bin/python -m app.cli reindex   # expect corpus c66686c9b72f…
cd .. && scripts/make_railway_context.sh && scripts/make_railway_context.sh --job
```

Both inventories must then show **176 chunks** and an empty `withheld_pending_approval`. This doesn't deploy anything. The older content-owner sign-off for the original corpus is separate and also **pending**.

## 4. Test results

| Check | Result |
|---|---|
| Backend, offline | **1,035 passed**, 0 failed, 7 skipped (PostgreSQL only), 15 live tests deselected. After that run, only test wording changed. The two new test files were then rerun: 318 passed, then 59 in the synthetic file after one last wording edit |
| PostgreSQL 16.2 (local socket only) | **320 passed**, including those 7 tests |
| Migration drill on PostgreSQL, with real old code | **16/16 steps:** 0004 → 0008; the 0004 and 0007 code both fail without the version stamp, then work after it; 0008 is restored; every analytics row is kept; the 0008 → 0007 downgrade and re-upgrade work |
| Retrieval, original / paraphrase / Hindi / Hinglish | **37/37 in each**, after the context budget |
| Contextual follow-ups / critical facts / uncovered questions | **28/28 / 20/20 / 24/24** |
| General availability wordings / later-date questions | **16/16 / 4/4** |
| Route rows | **15/15**, each in English, Hindi and Hinglish, using names, codes and numbers. The "all flights" rows are tested in English and Hindi only. Wrong number, airline, origin and destination are rejected for every listed flight |
| Providers (**mocked** models) | Identical first evidence for Sarvam, Anthropic and Novita in three languages, on every fourth FAQ question |
| Expanded evaluation, **mocked** models | **825/828**, 0 critical failures (§4.1) |
| Browser tests, **mocked** models, desktop and mobile | **27/27**, 0 outbound attempts |
| Ruff; frontend typecheck, lint and production build | Pass |

### 4.1 The expanded evaluation: 825 rather than 828

- **The three misses are one English question about e-gates** (`egate`), once per provider. Its earlier pass was false: it cited the obsolete "domestic only" answer, and the case accepted that file. The right passage ranks first, but the mock echoes only its list number (`1.`). That isn't an answer, so it triggers a retry. I didn't accept an unrelated file just to get 828.
- **Eleven cases now also accept the primary FAQ as a source.** The other expected sources didn't change.
- **New `--strict-mock` option:** the mock skips a leading list number, so a retry can't hide a wrong first passage. The result is **807/828 for both the old and the new code, with the same 21 misses**. The new option exposed a real bug in this work, now fixed: "Does Digi Yatra work for international flights?" got the airport checklist.
- **Other bugs this evaluation found, now fixed and tested:** a flight number alone counted as a trial topic, and "foreign" overrode an explicit "domestic".
- **Found by existing tests:** an uncited answer caused 4 paid calls instead of 2. This is fixed.

Tests marked `pending_approval` use the approved-only corpus. Their assertions about pre-approval behaviour weren't changed, because production behaves that way until approval. Other tests now check the new totals as well as the 119 original chunks.

### 4.2 Context size and speed

`evaluation/priority_retrieval.py` ran the old code (`a81332e`) and the new code on the same questions with the same budget. No model was called.

| Questions | Average evidence tokens (estimate) | Average passages | Median retrieval time | p95 |
|---|---|---|---|---|
| 168 trial questions | 353 → **225 (−36%)** | 1.86 → 1.14 | 212 → **1.6 ms** | 466 → 5.6 ms |
| 24 other questions | 448 → 447 | 2.38 → 2.29 | 204 → **99 ms** | 257 → 126 ms |

- Token counts are the application's own estimate (UTF-8 bytes ÷ 3). They **aren't provider usage or billed savings**, and they cover only the evidence, not the whole prompt.
- The old code couldn't read the primary FAQ, so its answers used a different corpus. **Compare size and speed, not answer quality.**
- 160 of the 168 trial questions used tier 1 only, and 8 used tiers 1 and 3. Pure flight questions make no model call in the chat flow, which isn't counted here.
- For the 24 other questions, most of the speed-up comes from compiling the bilingual pattern once.
- Times are from one run of each version on this shared server, with no database. Railway will differ. The benchmark didn't include any tier 2 records, so it doesn't measure the extra tier 2 search.

## 5. Private deployment context

Both contexts were built from `6e8a851` with a clean backend worktree: 101 files for the API and 100 for the sync job, which deliberately leaves out `railway.toml`. They are rebuilt after the documentation commit, so use the commit in the inventory.
- They include the retrieval, sync and retention code and migrations 0001–0008. The corpus metadata includes the source tiers.
- They don't include raw or curated files, the manifest, evaluation questions, credentials or databases. They also contain **no primary FAQ chunks**. The packaged chunks are byte-identical to the current production corpus. The FAQ's filename appears only in the package's private list of excluded documents.
- A production-mode `ensure-index` run on the API package built 119 chunks. **The Docker image wasn't built** on this server.

## 6. MacBook handoff

Transfer these privately (SFTP) and keep the same relative paths. Never commit them.

| File | SHA-256 | Action |
|---|---|---|
| `knowledge/raw/INTERNATIONAL_PASSENGER_TRIAL_FAQ.md` | `100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab` | **Add.** Can't be regenerated |
| `knowledge/approval_manifest.json` | `83b742791f937f6dc38581e5ed9e235539ee2e94a93236cecc76c851660a5b76` | **Replace.** Can't be regenerated. `approve-source` changes this file and its hash |
| `knowledge/evaluation/primary_faq_cases.json` | `8b25ffe1eedda059c69a735044635eed08a7ca8d7cc217de9abb162614304b87` | **Add.** Can't be regenerated. Only needed for the private tests and the benchmark |
| The 37 original files in `knowledge/raw/` | Unchanged | Keep them. Transfer them only if they are missing, because ingestion needs all 37 |
| `knowledge/deploy/chunks.jsonl` | `96b0a15b751378e424c6804743a202e49d30781b37f11b6b5d18caba162b9d55` (pending) | **Regenerate** (preferred) or replace |
| `knowledge/deploy/corpus.json` | Contains a timestamp, so its hash changes on every run. Compare the `corpus_sha256` inside it | **Regenerate**, or transfer it together with `chunks.jsonl` |
| `knowledge/curated/`, `backend/data/lancedb/`, `.cache/railway-context*` | Not applicable | **Regenerate.** Don't transfer |

`scripts/make_transfer_package.sh` creates one audited archive with all the source files in this table. **Approve on only one machine.** If that's Hostinger, transfer the manifest afterwards. If the pending manifest was already copied to the MacBook, replace it.

**Reproduce it on the MacBook**, after checking out this branch and installing `backend/.venv`:

```bash
shasum -a 256 knowledge/raw/INTERNATIONAL_PASSENGER_TRIAL_FAQ.md knowledge/approval_manifest.json \
  knowledge/evaluation/primary_faq_cases.json
cd backend && EMBEDDING_PROVIDER=lexical .venv/bin/python -m app.cli reindex
shasum -a 256 ../knowledge/deploy/chunks.jsonl        # 96b0a15b7513… pending, c66686c9b72f… after approval
.venv/bin/python -m pytest                            # the private tests run only if the private files are present
PYTHONPATH=. .venv/bin/python -m evaluation.priority_retrieval
cd .. && scripts/make_railway_context.sh && scripts/make_railway_context.sh --job
```

Stop if a hash differs. Don't edit `knowledge/deploy` by hand.

## 7. Remaining blockers and limits

1. **Approval of the primary FAQ** (§3.2) is pending. If you deploy without it, production has the new code but **not** the FAQ, and the existing PIB and domestic behaviour continues. Sign-off of the original corpus is pending too.
2. **Live checks of all three models** are needed in English, Hindi and Hinglish, with spending caps set by the owner. Mocked results don't show how real models word answers.
3. **Migration 0008 changes the rollback procedure.** An older image **won't start** until the database is stamped back. Follow `FINAL_DEPLOYMENT_READINESS.md` §8.
4. **The trial ends on 31 December 2026.** No deployment or job is needed on the day. To reflect an extension, publish a verified official record or approve a new version of the FAQ.
5. **No real tier 2 records are approved for production yet**, so that tier is tested only with synthetic and reviewed test records.
6. **Matching is lexical, not semantic.** Unusual wording can miss the FAQ, and questions are split into at most three parts. Watch the `knowledge_gap` data and `evidence_tiers` after launch. Test with new passenger questions, because the thresholds were set on the same questions used for testing.
7. **YouTube stays disabled**, and its compliance questions are still open. The first Docker build and the current Railway and Vercel settings are also unchecked.
