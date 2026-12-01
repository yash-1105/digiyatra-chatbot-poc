# Task 4: primary FAQ, three-tier retrieval and final validation

> **Final release (2026-12-02): application code `3c5747c`.** Read `HYBRID_RETRIEVAL_BENCHMARK_REPORT.md` first. It covers the selected architecture, curated knowledge, release settings, final development results and the problems found. **§12 below is the current MacBook file list.** Sections 1 to 11 and 13 to 14 are the earlier record (code `a44615d` and before). Where they differ, the benchmark report and §12 win. In particular, adaptive selection replaces the three-passage limit.
>
> **Correction to earlier test results:** the shared test corpus then had no search phrases or review decisions. Many of the earlier "all tests pass" counts (1,330 and before) therefore didn't cover the real release configuration. The benchmark report §9 lists the problems this hid. They are now fixed and tested in that configuration.

Verified 2026-12-01 on `feature/priority-knowledge-retrieval`, based on `main` at `a81332e`. Application code: **`a44615d`** (this report is in a later, documentation-only commit). **Nothing was merged, deployed or enabled.** This report contains no FAQ text, route rows, test questions, search phrases or secrets.

Sections 4 to 8 describe the earlier review (code `989f9c5`). **Section 14 has the final accuracy review and replaces earlier results where they differ.**

## 1. Summary

| Item | Status |
|---|---|
| **Independent accuracy (set D, 184 new questions, one run)** | **120/184 (65.2%). Target of 90% missed.** Primary FAQ 24/36 (66.7%); target of 95% missed |
| **Critical errors in that run** | **2, both flight cases. Target of 0 missed.** One was a real bug, also in the previous push. It is fixed, but **that fix has no independent score**. The other reply was correct, but still counts (§14.4) |
| Previous push on the same 184 questions | **100/184 (54.3%), 3 critical errors.** The new code gained 22 questions and lost 2 (p < 0.0001) |
| Driving Licence policy | **Resolved** by the project owner (§14.3). All 12 policy questions pass in 3 languages with 3 mocked providers |
| FAQ approval and corpus | Unchanged: this exact FAQ file only; **27 documents, 176 chunks**, `c66686c9b72f…` |
| Speed | Slower than the previous push, but much faster than the original code (§14.6) |
| Live answers from the three models, Docker build | **Not tested** |

**What this means:** the new code is clearly better and safer than the previous push, but **it is not accurate enough for an unsupervised customer launch**. Scores on the development sets (about 93%) were much higher than on new questions, so they must not be quoted as accuracy.

## 2. Architecture

```
question ─► spelling-tolerant matching copy ─► up to 5 parts (trial | domestic | neutral, flights, dates)
   each part ─► TIER 1  approved trial FAQ     covers the part? ─► stop
            └─► TIER 2  verified official      only for what is still open ─► enough? ─► stop
            └─► TIER 3  original corpus        without statements that newer knowledge replaced
   ─► dates, contradictions ─► bounded evidence ─► chosen provider ─► citation and grounding checks
```

- **Code:** `app/rag/tiers.py`, `retriever.py`, `routes.py`, `spelling.py`, `clock.py`, and `app/services/trial_answers.py`.
- **No model chooses sources.** There is no extra model call, embedding service, reranker, Redis, database, worker or external request in chat. All three providers share one pipeline. Provider settings didn't change.
- **Work done once:** the FAQ is parsed at ingestion. Each index loads into memory once and is reused, including the exact flight table. Place and airline patterns are compiled when the process starts. Passage relevance is remembered **per index**. Questions are never stored in it, and it is discarded with the index, so deleted YouTube data can't outlive it. 676 benchmark searches gave identical results, order and scores with and without it.
- **Coverage decides when to stop.** Unfamiliar words no longer make a relevant trial record unusable. Related but incomplete records are marked partial, so lower tiers are searched too. Uncertain trial matches also get the FAQ's summary. An approved "all journeys" record can answer a general question by itself only if it covers **every known subject** in it.
- **Spelling correction** changes only words the knowledge base doesn't know, and only when one closest match is clear. It is used for matching only. The provider and conversation keep the passenger's own words.

**Dates and newer information**
- 42 of the 57 primary chunks apply only from 1 November to 31 December 2026 (Indian dates). The other 15 stay valid.
- **From 1 January 2027,** every trial answer says that the trial has ended, including answers from records that stay valid, unless newer verified official information applies. A loosely related record can't hide this. Historical questions are answered with the dates.
- A verified, applicable official record **dated after the FAQ** replaces only the claims it covers. Once the trial window closes, a current official trial record is always used. Contradictions are detected only for dates, versions, hours and Yes/No answers, so human review is still needed.
- Replaced legacy text can't be used as current evidence. This covers the old domestic-only and ePassport-roadmap statements, and "other IDs may come later". The approved FAQ now lists Aadhaar **and Driving Licence** for domestic journeys, so questions about accepted IDs use that rule. The project owner has since confirmed it, and **it no longer ends with the trial** (§14.3).

## 3. Approval and corpus

| Field | Recorded value |
|---|---|
| File | `INTERNATIONAL_PASSENGER_TRIAL_FAQ.md`, dated 23 November 2026 |
| SHA-256 | `100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab`: matches; ingestion refuses any other file |
| Approved by | **Issuing office (approval confirmed by project owner)**. The project owner chose this wording when asked; no name or role was made up |
| Date | 2026-12-01 |
| Basis | The project owner's explicit confirmation in the project session, for this file hash only. It was recorded with `approve-source --basis`, a small new option, and the command was run again from the saved pending manifest. The record is stored in the private manifest and corpus |

**Not approved:** other pending or supplemental records, social posts, scraped content, drafts and historical documents. Content-owner sign-off of the **original** corpus is separate and still **pending**.

| Corpus check | Result |
|---|---|
| Source files / approved documents / chunks | **38 / 27 / 176** (119 tier 3 + 57 tier 1: 37 FAQs, 5 sections, 15 route rows) |
| Original 37 files / 119 chunks | Unchanged / **byte-identical and in the same order** |
| Change from the tested pending corpus | Only `approval_status` changed |
| `corpus_sha256` | `c66686c9b72f9c0f2c282abf2e0259ab42a06ddeba9fe13caeef34159f866b6c`; two fresh ingestions match |
| Manifest SHA-256 | `19527e6e30bab54b1239a15f0571ee97cf11aec9628a6149c359c197b2ff32b5`; matches `corpus.json` |
| Production loader, index build and API start-up | Pass with **no approval override**. The isolated check allowed SQLite only for its throwaway database |
| DY-IPT draft | Still excluded |

The closing line naming an internal source path isn't indexed. No public page matching the FAQ has been verified, so citations show its title and date without a link.

## 4. Independent question sets

**The earlier 37/37 was not independent:** those questions were also used to tune the matcher. For this review, two separate writing sessions created three sets of 72 questions from the source documents: one wrote A and B, and the other wrote C. The sets include English, Hindi, Hinglish, misspellings, follow-ups, multi-part, expired, conflicting and uncovered questions.

**How it worked**
- The question sets, scorer, official test statements, corpus and application code were hashed **before the first run**. The scorer refuses to run if the set, scorer, statements or corpus changed, and reports whether the application code changed. Between the two freezes, only its command line and freeze-file location changed. A code comparison showed that the scoring functions and test harness were identical.
- Each set's first result was saved read-only. After that, the set was used only to find problems.
- A case passes only if the **evidence** contains the required facts, the right tier comes first, required tiers are present, and replaced text is absent. Flight, expiry and live-information cases have their own checks. HTTP 200 is never enough. "Uncovered" passes if an incomplete FAQ match isn't treated as complete. A real model must still decline to answer from any related evidence.
- Models were mocked. This measures retrieval, source order and fixed answers, **not real answer wording**.

| First and only independent run | Code | Score | FAQ | Flights | Expired | Conflict | Uncovered | Misspelled |
|---|---|---|---|---|---|---|---|---|
| **Set A** | Pushed retrieval code, plus model-free usage counting | **27/72 (38%)** | 4/20 | 4/12 | 3/4 | 1/4 | 5/5 | 0/10 |
| **Set B** | After the first fixes | **47/72 (65%)** | 14/20 | 10/12 | 3/4 | 3/4 | 4/5 | 8/10 |
| **Set C (final)** | After the second fixes, code frozen | **50/72 (69%)** | 17/20 | 10/12 | 3/4 | 3/4 | 5/5 | 7/11 |

- **Set C by language:** English 21/28, Hindi 14/20, Hinglish 15/24. **Its weakest categories:** official pages 0/3, ambiguous 1/4, legacy 3/8, multi-part 3/6.
- The sets have different questions, so scores aren't a like-for-like comparison. With 72 questions, a set's margin of error is roughly ±11 percentage points.
- All three providers got the same evidence in all 216 cases.
- **Limits:** the writers had already seen some project instructions and commit titles, so this was independent authorship, **not a fully blind test**. Sets A and B share some facts. Some cases have more than one reasonable answer, such as listing a route's eligible flights when the expected reply asks for details. Expectations weren't changed afterwards.
- **After set C**, fixes were made for a wrong "listed" answer and a missing "trial has ended" message, plus related problems. A speed change that doesn't affect results followed. On the final code, **as regression checks only**, the sets score A 63/72, B 55/72 and C 54/72. Across all three, flights are 36/36, expired 12/12, uncovered 15/15 and conflict 11/12. **These aren't independent scores.**

**Main problems found and fixed**

| Problem | Where it was found |
|---|---|
| Unfamiliar or misspelled words could hide a relevant FAQ answer | Set A |
| Air India Delhi–Mumbai could be reported as listed; two flights in one question were checked against both destinations | Set A |
| "Is Aadhaar mandatory?" could be answered with "Digi Yatra is voluntary" (**already in the version pushed before this review**) | Fix review after set A |
| Replaced "other IDs may come later" text was still used | Set A |
| Unrecognised Hindi words could make a generic match look complete; a live queue question in Hindi was answered; another "Beta" was read as "son" | Set B |
| **Hinglish Delhi–Mumbai wording could still be reported as listed; a trial answer after the end date didn't say it had ended** | Set C |
| Hindi city names, or cities missing from the place list, could make a domestic journey look listed | Broad safety test added after set C |

## 5. Flights and safety tests

> **Correction:** this section and the earlier summary said there was no known wrong "listed" answer. That was true only for the wordings tested then. Set D found a real one, and wider tests then found many more in the same code. See §14.4.

- **All 15 rows** match names, codes and number formats in English, Hindi and Hinglish; the "all flights" rows use English and Hindi. For every row with a flight number, wrong numbers, airlines, origins and destinations are rejected.
- **More than 3,000 domestic questions** cover each trial departure airport with every other Indian airport in the place list, 12 wordings (English, Hindi and Hinglish) and both participating airlines. **None gets a fixed "listed" answer or a request for more details.** Arrivals and connections are tested across all listed foreign places. If the direction or destination isn't clear, the fixed answer isn't used.
- On 1 January 2027, the original, paraphrase, Hindi and Hinglish versions of all 37 FAQ questions are tested through chat. Every question treated as a current trial question gets an answer saying the trial has ended.
- "Listed" answers include the passenger conditions and the document date, and say that they don't show live flight status. They also say that terminal entry doesn't guarantee the boarding gate. If details are missing, the bot asks for them but never for a PNR or passport number. Delay and status questions get the live-information reply.
- **Pure eligibility questions make no model calls:** 0 in all 90 benchmark flight questions. They are counted as `model_free_answers`, separately from AI requests and costs. They use the existing telemetry table, so an older version won't count them as AI requests.

## 6. Performance

**Method:** `evaluation/performance.py` and `perf_worker.py`, run on 1 December 2026 on the same 4-core shared server at low priority.
- Three setups ran in separate processes, in A-B-C-C-B-A order: **A** = `a81332e`, 119 chunks; **B** = new code, 119 chunks; **C** = new code, 176 chunks. B compared with A shows the effect of the code. C compared with B shows the effect of the FAQ.
- Every setup used 341 questions (111 FAQ, 32 follow-up, 114 legacy, 18 official, 9 multi-part, 12 unanswerable, 45 flight) in three languages, and six synthetic official records. Follow-ups have fewer Hindi and Hinglish examples. Each question was measured 2 × 2 times after a warm-up. Chat and load tests used the isolated PostgreSQL. Models and outbound network access were mocked or blocked.
- Percentiles use every measurement. **P99 with fewer than 100 measurements is close to the maximum, so read it as a rough guide.** Operating-system file caches weren't cleared for cold starts.

**Retrieval only, P50 / P95 / P99 in ms**

| Category (measurements per setup) | A: old | B: new code | C: new code + FAQ | C − A, P95 |
|---|---|---|---|---|
| FAQ (444) | 207 / 465 / 550 | 45 / 74 / 120 | **3.2 / 5.7 / 11** | −460 |
| Official pages (72) | 206 / 287 / 346 | 45 / 76 / 104 | **45 / 75 / 146** | −212 |
| Legacy (444) | 211 / 278 / 358 | 45 / 72 / 142 | **44 / 66 / 85** | −212 |
| Multi-part (36) | 270 / 573 / 629 | 48 / 101 / 175 | **48 / 110 / 134** | −463 |
| Follow-up (128) | 213 / 455 / 539 | 47 / 82 / 92 | **3.1 / 4.8 / 47** | −450 |
| Unanswerable (48) | 193 / 277 / 417 | 44 / 63 / 111 | **43 / 56 / 127** | −221 |
| Flights (180) | 190 / 237 / 311 | 45 / 69 / 175 | **2.9 / 3.8 / 7.9** | −233 |
| **All (1,352)** | 207 / 409 / 511 | 45 / 75 / 131 | **4.6 / 58 / 79** | **−351** |
| English (520) | 208 / 305 / 497 | 46 / 76 / 142 | **3.8 / 55 / 77** | −250 |
| Hindi (416) | 206 / 433 / 556 | 45 / 77 / 109 | **5.8 / 64 / 87** | −369 |
| Hinglish (416) | 208 / 421 / 500 | 44 / 68 / 122 | **5.0 / 57 / 75** | −365 |

- **Choosing the source** (spelling, splitting the question and FAQ matching) takes 2.7 ms at P50 and 5.1 ms at P95. **Building the evidence** takes 0.02 / 0.04 ms.
- **One optimisation was needed.** Before it, multi-part retrieval was **74 ms slower** than the old code at P95 (503 → 577 ms), which missed the target. Relevance was recalculated for hundreds of passages in every search. Remembering it per index fixed this without changing results, so no single-search redesign was needed. The earlier 204 → 99 ms result for other questions didn't include official records. The table above replaces it.

**Complete app response with an instant mocked model** (one warm request at a time, including database writes, but **not** real model or internet time)

| P50 / P95 / P99 in ms | A: old | C: final | SQL queries, average / most (A → C) |
|---|---|---|---|
| All (676) | 254 / 476 / 597 | **41 / 105 / 148** | 4.96 / 6 → 4.91 / 6 |
| FAQ (222) | 51 / 476 / 506 | **25 / 73 / 123** | 5.49 / 6 → 4.99 / 5 |
| Official (36) | 271 / 349 / 408 | **60 / 67 / 72** | 5.00 / 5 → 5.00 / 5 |
| Legacy (222) | 279 / 392 / 613 | **64 / 124 / 144** | 5.01 / 6 → 5.01 / 6 |
| **Multi-part (18)** | **49 / 59 / 59** | 66 / **193 / 193** | 5.89 / 6 → 5.22 / 6 |
| Follow-up (64) | 251 / 315 / 333 | **23 / 70 / 237** | 3.59 / 5 → 4.00 / 4 |
| Flights (90) | 237 / 495 / 535 | **15 / 21 / 26** | 4.33 / 5 → 5.00 / 5 |
| Unanswerable (24) | 219 / 507 / 532 | **47 / 89 / 92** | 5.00 / 6 → 5.00 / 6 |

**Multi-part app responses are 134 ms slower at P95 (18 measurements).** The old code often used one fixed statement and skipped retrieval, so it left some parts unanswered. The new code looks for every part. Its **retrieval** P95 is still well under the target. Flights add a telemetry write, but no model call.

**Cold start** (6 fresh processes per setup; median / maximum, in ms)

| Step | A: old | C: final |
|---|---|---|
| Import the app | 2,189 / 2,333 | 2,258 / 2,319 |
| Build the index (first start only) | 315 / 329 | 384 / 401 |
| Load the existing index into memory | 130 / 157 | 161 / 174 |
| Create the app (including migrations) | 447 / 492 | 470 / 585 |
| First request | 281 / 298 | **168 / 315** |
| Second request | 241 / 288 | **72 / 125** |

**Simultaneous requests:** one server process, as in production. Each new request starts when one finishes. There were 150 mixed requests per level, rotating between the three mocked providers.

| Users | A: P50 / P95 / P99 (ms) | A: requests/s | C: P50 / P95 / P99 (ms) | C: requests/s | C: CPU (% of one core) / memory | C: peak DB connections | Failures (A / C) |
|---|---|---|---|---|---|---|---|
| 1 | 245 / 500 / 615 | 4.3 | **56 / 84 / 124** | **20.6** | 93% / 325 MB | 2 | 0 / 0 |
| 5 | 1,097 / 1,928 / 2,434 | 4.4 | **288 / 834 / 1,141** | **14.4** | 95% / 329 MB | 5 | 0 / 0 |
| 10 | 2,139 / 3,309 / 3,887 | 4.4 | **498 / 702 / 830** | **19.9** | 104% / 333 MB | 9 | 0 / 0 |
| 25 | 6,083 / 8,416 / 9,202 | 4.0 | **1,104 / 1,595 / 2,309** | **21.3** | 102% / 336 MB | 15 | 0 / 0 |
| 50 | 13,310 / 16,783 / 17,032 | 3.6 | **2,557 / 2,716 / 2,745** | **19.4** | 103% / 340 MB | 15 | 0 / 0 |
| 10, with an index rebuild and swap started | 2,232 / 3,460 / 4,363 | 4.3 | **501 / 857 / 983** | **19.2** | 105% / 382 MB | 10 | 0 / 0 |

- The old code used 98–101% of one core and 297–337 MB, with 2–15 database connections. The new code uses roughly 28–45 MB more memory.
- **Limit:** retrieval runs on the server's only worker, so one full CPU core sets the ceiling and extra requests wait. Neither version changed that. Results for 5 users vary more because each level has only 150 requests. Connections peaked at 15, SQLAlchemy's default per-process limit. The index swap caused no failures. The load test sent requests directly to the app on this server. Production wasn't tested, and Railway's results will differ.

## 7. Estimated tokens

These are the app's own estimates (UTF-8 bytes ÷ 3) **per question, including questions with no model call**. They **aren't billed usage or savings**. "System" is the system prompt. "Complete" also includes the user message, history and evidence, but not the model's reply.

| Category | Evidence A → C | History A → C | System A → C | **Complete A → C** | Model calls A → C |
|---|---|---|---|---|---|
| **All** | 302 → 288 | 3 → 7 | 762 → 838 | **1,276 → 1,366 (+7%)** | 0.74 → 0.82 |
| FAQ | 294 → 220 | 0 → 0 | 869 → 989 | 1,467 → 1,541 (+5%) | 0.85 → 0.96 |
| Official | 199 → 135 | 0 → 0 | 1,026 → 1,026 | 1,427 → **1,362 (−5%)** | 1.00 → 1.00 |
| Legacy | 483 → 513 | 0 → 0 | 1,017 → 1,008 | 1,727 → 1,746 (+1%) | 0.99 → 0.98 |
| **Multi-part** | 248 → 702 | 0 → 0 | 912 → 1,026 | **1,582 → 2,105 (+33%)** | 0.89 → 1.00 |
| Follow-up | 263 → 196 | 35 → 76 | 545 → 993 | 937 → 1,553 (+66%) | 0.53 → 0.97 |
| Flights | 12 → 0 | 0 → 0 | 46 → 0 | 71 → **0** | 0.04 → **0** |
| Unanswerable | 75 → 84 | 0 → 0 | 172 → 172 | 314 → 317 (+1%) | 0.17 → 0.17 |

- **There is no overall saving.** Evidence is about 5% smaller overall. Complete requests are larger mainly because the bot now answers questions the old code refused. The old code made no model call for 47% of these follow-ups and 15% of FAQ questions. Estimated tokens **per model call** fell from about 1,717 to 1,672 (−3%).
- **New code by cited source:** tier 1 uses 190 evidence tokens and 1,226 in total (394 responses). Tier 2 uses 92 and 1,184 (38). Tier 3 uses 529 and 1,798 (220). 24 responses cited no source. Some responses cite only one of the sources they received.
- **Nothing was shortened to save tokens.** Each FAQ record and the route table stays whole, including its conditions, dates, exceptions, restrictions, steps and privacy rules. Multi-part questions and uncertain matches get **more** evidence. Existing token controls and optional caches didn't change, and disabled caches stayed off.

## 8. The mocked evaluation

| Mode | Old (pushed) code | Final code |
|---|---|---|
| Standard | 825/828 | **825/828**, 0 critical failures |
| Strict (`--strict-mock`) | 807/828 | **807/828**, 0 critical failures, the **same 21 misses** |

**The 3 standard misses** are one English e-gate question, tried once with each provider. A step-by-step trace showed:
1. **Retrieval and evidence are correct:** the e-gate steps in `airport_guide.md` come first.
2. **The mock model** returns only the list number, `1. [S1]`.
3. **Answer checking** correctly removes it, because it contains no answer.
4. The app retries with less relevant evidence, which the mock repeats. In strict mode, the first attempt works, with one call and the right source.

This is mocked-model behaviour. The expected answer wasn't changed for it, and **the question must be part of live testing**. It also shows an existing weakness: the retry can rank an unrelated FAQ above a more relevant section. It didn't cause a wrong answer with a realistic mock reply, so this general ranking wasn't changed.

**Expected sources changed for three cases only:** `no_aadhaar`, `switch_language` and `domestic_only` now also accept the FAQ. It newly covers those questions and replaces outdated statements. The other expectations from this review didn't change.

## 9. Caches, history and analytics

- The reviewed-FAQ cache key includes the approved corpus, the manifest, all indexed content and the source-priority policy version. The approved FAQ therefore makes older entries stale. Questions the FAQ answers skip the cache, and time-limited or replaced passages can't be cached. The cache isn't used when there is conversation history. **No cache was enabled.**
- Earlier assistant replies are still labelled as not evidence. Only the passenger's earlier questions provide context. Browser and automated tests cover history, model and language switching, redaction, expiry and clearing.
- Migration `0008_evidence_tiers` stores only source tiers (for example `1,2`), never question text. **No new migration was added in this review.**
- Sync schedules, content review and YouTube retention didn't change. YouTube, oEmbed and production sync stay off.

## 10. Final regression results

| Check | Previous | Final |
|---|---|---|
| Backend, offline | 1,035 | **1,093 passed**, 0 failed, 7 skipped (PostgreSQL only), 15 live tests deselected |
| PostgreSQL 16.2 (local socket only) | 320 | **346 passed**, 0 skipped |
| Upgrade and rollback drill with real 0004 and 0007 code | 16/16 | **16/16** |
| Mocked evaluation, standard / strict | 825 / 807 of 828 | **825 / 807 of 828** |
| Mocked browser tests, desktop and mobile | 27/27 | **27/27**, 0 outbound attempts |
| Ruff; frontend typecheck, lint and production build | Pass | **Pass** |

After the final full run, only private-sounding test wording and two code comments changed. The two affected test files were rerun (376 passed). Comparing the parsed code showed that the application itself was **identical** to the tested version. The backend run includes the corpus, approval, three-tier, FAQ, flight, cache, sync, YouTube retention, history, privacy and security tests. The holdout sets are run separately (§4).

## 11. Before production

1. **Retrieval accuracy is below target:** 65.2% overall and 66.7% on the FAQ (§14.2). Don't launch to customers unsupervised until new questions from outside the project meet the agreed target.
2. **Live tests of all three models** in English, Hindi and Hinglish, with owner-set spending limits. Include the **e-gate question**, credential questions, **unclear flight wording, which goes to the model** (§14.4), and new questions from outside the project. Agree a passing score first, and review any misleading answer.
3. **Content-owner sign-off of the original corpus** is still pending. It's separate from the FAQ approval.
4. **Check automatic deploys** on Railway and Vercel before merging, then follow `FINAL_DEPLOYMENT_READINESS.md`.
5. **Migration 0008:** older images **won't start** until the database version is stamped (runbook §8).
6. **Official records:** none have been reviewed for production. Publish a verified record if the trial is extended. The trial ends on **31 December 2026**.
7. **Not yet done:** the Docker image build, and checks of Railway and Vercel settings and limits.
8. **YouTube** stays off until its compliance questions are resolved.
9. **Known limits:** matching is lexical, not semantic. Hinglish, legacy, official-page, ambiguous and multi-part questions are the weakest areas. Questions are split into at most five parts, and the passenger is told if there are more. After launch, watch `knowledge_gap`, `evidence_tiers` and `model_free_answers`.

## 12. MacBook handoff

Hostinger root: `/home/claudeuser/Yash/digiyatra-latest/`. Use the **same relative path** on the MacBook. Transfer privately, never through Git. Set folders to `700` and files to `600`.

| Relative path (source and destination) | SHA-256 | Action |
|---|---|---|
| `knowledge/raw/INTERNATIONAL_PASSENGER_TRIAL_FAQ.md` | `100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab` | **Add** |
| `knowledge/approval_manifest.json` (approved) | `19527e6e30bab54b1239a15f0571ee97cf11aec9628a6149c359c197b2ff32b5` | **Replace**. Don't run `approve-source` again |
| `knowledge/evaluation/primary_faq_cases.json` | `8b25ffe1eedda059c69a735044635eed08a7ca8d7cc217de9abb162614304b87` | **Add**. Needed for the private FAQ tests |
| **`knowledge/deploy/phrases.json`** (private search phrases) | `318baa094a62d363292184b3acf34b89903a26c5f1ce782bf51a9e6ca04f48b1` | **Add. Required.** `reindex` keeps this file but **doesn't create it**. Without it the app still runs but finds fewer answers, so the packaging script stops |
| **`knowledge/deploy/eligibility.json`** (private review decisions) | `cc7b71bb093c652e0b032e70b80616f7b0d1ce85995f2f075133cc541cee999c` | **Add. Required.** `reindex` keeps this file but **doesn't create it**. Without it, outdated original claims could return. The packaging script stops without it, but **the app itself doesn't** |
| The other 37 `knowledge/raw/` files | Unchanged | Keep. Copy any that are missing |
| *Optional:* `knowledge/evaluation/holdout_a.json` | `a3f5dadd36307036d81dbea86751cee83a8101a4e55169ed617cf6808c0af42b` | Add all optional files only to rerun the holdout diagnostics |
| *Optional:* `knowledge/evaluation/holdout_b.json` | `69a6f3da796546fabe5e86030e5602dbb9d5e0aa4812d8547a74bcf8f00616e7` | Add |
| *Optional:* `knowledge/evaluation/holdout_c.json` | `dfb525668abd7fdb0aed9e56eb47ee5ea4c80fe3850ebdfc1795137ad4da6318` | Add |
| *Optional:* `knowledge/evaluation/HOLDOUT_FREEZE.json` | `2b8fd4554252b22e2950a2d45f51c68123af94665dd77cddcc97e0f244d07ed4` | Add |
| *Optional:* `knowledge/evaluation/HOLDOUT_FREEZE_C.json` | `9409fd89d3a41e55700b6c3545256c4a024e410ee9b7def68200175e74706cd5` | Add |
| *Optional:* `knowledge/evaluation/holdout_d.json` | `22c91afddc90a423036ccc28fc7f900f48946e4de48db36aee7c246edc1de1b0` | Add |
| *Optional:* `knowledge/evaluation/HOLDOUT_FREEZE_D.json` | `934d5996ac33df2c946e41c171a363c37ecc500f2ffa18cc68ef0fe803258c86` | Add |
| *Optional:* `.cache/holdout-d/tier2_fixtures.json` | `553d1427afde5731d221686cccdd5e327416a674214c4cf6c7d31063cf2aad83` | Add |
| *Optional:* `.cache/holdout/tier2_fixtures.json` | `4210a60e72381907f0da99c6c0caac93212b72b2f1cc16f49ba89f2d46f05f9d` | Add |

**Regenerate; don't transfer:** `knowledge/deploy/chunks.jsonl` and `corpus.json` (but **do transfer `phrases.json` and `eligibility.json`**), `knowledge/curated/`, `backend/data/lancedb/`, `.cache/railway-context*` and `frontend/.next/`. `chunks.jsonl` must hash to `c66686c9…`. The hash of `corpus.json` changes on every run because it contains a timestamp, so compare the `corpus_sha256` inside it. Only the holdout regression files on Hostinger are kept for reference. Sets A and B can't be rerun with the frozen command, because the scorer file changed after their freeze (§4).

```bash
# In the checkout of this branch, after the private transfer:
chmod 700 knowledge knowledge/raw knowledge/evaluation knowledge/deploy
chmod 600 knowledge/approval_manifest.json knowledge/raw/* knowledge/evaluation/*.json knowledge/deploy/phrases.json knowledge/deploy/eligibility.json
shasum -a 256 knowledge/raw/INTERNATIONAL_PASSENGER_TRIAL_FAQ.md knowledge/approval_manifest.json \
  knowledge/evaluation/*.json knowledge/deploy/phrases.json knowledge/deploy/eligibility.json
cd backend
EMBEDDING_PROVIDER=lexical .venv/bin/python -m app.cli reindex      # corpus + curated files + local index
shasum -a 256 ../knowledge/deploy/chunks.jsonl                      # must start c66686c9b72f
EMBEDDING_PROVIDER=lexical .venv/bin/python -m app.cli ensure-index # must say "no rebuild"
.venv/bin/python -m pytest
cd .. && scripts/make_railway_context.sh && scripts/make_railway_context.sh --job
cd frontend && npm ci && npm run typecheck && npm run lint && npm run build
```

Both inventories must show the release commit, `backend_worktree_clean: true`, **176 chunks** (`{"1": 57, "3": 119}`), `c66686c9…`, `phrases_sha256` `7956026c5d39…` (the phrase contents; the table above has the file hash), `eligibility_sha256` `a784dcb04baf…` (the decisions only; the table above has the file hash) and an empty `withheld_pending_approval`. **Stop if anything differs.** Never edit `knowledge/deploy` by hand.

## 13. Private deployment packages

Both packages are rebuilt after the documentation commit, so use the commit in their inventories. The checks cover the code, migrations 0001–0008, approval status, corpus hash and excluded private files. A production-mode start-up test uses the packaged API corpus. **No Docker image was built** on this shared server. The frontend is built from Git, so it has no private package.

## 14. Final accuracy review (code `a44615d`)

### 14.1 Why earlier answers failed, and what changed

Before any change, all 44 failures across sets A, B and C were grouped by cause. **None was caused by missing or unapproved knowledge:**

| Cause | Cases |
|---|---|
| Wording, paraphrases, Hindi and Hinglish | 13 |
| A guessed topic ranked above a better passage | 7 |
| Flight routing | 5 |
| Airport-count reply taking over the question; spelling; lost follow-up context; multi-part coverage; thresholds and scope | 3 each (15) |
| Extension wording, definition wording, FAQ ranking, and one disputed expectation | 1 each (4) |

| Change | Detail |
|---|---|
| **Search phrases** (`app/rag/phrases.py`) | 2,658 ways a passenger might ask, in three languages, for 158 passages. They were written offline with AI help and **haven't been reviewed by a person**. They are used **only to find** passages, with concept words and typo-tolerant letter patterns. They are never evidence, never shown and never sent to a model. They are stored apart from the corpus, checked against a checksum and tied to each passage's hash, so phrases for changed or withheld passages are ignored. Passages without phrases use their own text. They can't bypass approval, date, scope or replaced-claim checks |
| **Limits on phrases** | A precise topic rule keeps its order, and so does a strong word match. Elsewhere, a clear best phrase match is kept as evidence. In the lower tiers, it leads only over a weak word match. A FAQ record found only through phrases must also share a subject word with the question |
| **Weak FAQ matches** | If a trial isn't being asked about, a clearly better tier 2 or 3 passage can come before a partial FAQ match. The minimum word score no longer drops a good phrase match |
| **Multi-part questions** | Up to 5 parts, each with its own search. The passenger is told if there are more. A question after a flight question is no longer dropped |
| **Retries** | All earlier evidence stays, plus at most 2 new passages. After an unusable reply, only a passage at least 60% as relevant can go first. If the model says the evidence isn't enough and nothing new is found, it isn't asked again |
| **Wording and routing** | Fixes for airport-count and download questions, selfie and dependent questions, "this trip" follow-ups, withdrawing consent, trial extensions and Hindi spellings. "gaya" ("went") is no longer read as the city Gaya, and "carry on" is no longer always baggage |

No embedding service, reranker, translation, extra model call, database, setting or migration was added. Model IDs, token budgets and provider settings didn't change. The index schema, policy version and answer-rule version were raised, so older indexes are rebuilt and older cached answers aren't used.

**Early versions caused regressions.** At first, phrases reordered too many results: the standard mocked evaluation fell to 731/828, with critical failures. Other early mistakes sent flight questions to the credential reply, gave child follow-ups the adult rule, and allowed an extra model call on retry. All were fixed before the freeze. Expected answers in the evaluations didn't change. Two API tests that only check the model call now use another question, because their old one now gets a fixed reply. One of those tests had a mock answer that the new policy correctly blocks, so it now repeats its evidence instead. The test of the old three-part limit now checks the new behaviour.

### 14.2 Independent set D

- **Process:** the scoring rules were saved before phrase matching was connected or tuned. (The unconnected matcher file and some routing and credential fixes already existed, so the rules file's "before phrase matching was built" isn't strictly accurate.) Two separate authors wrote 193 questions and 10 fictional official statements. A third agent checked the expected results without running or seeing the app. They corrected 28 cases and removed 9, and no question wording changed. The questions, rules, scorer, harness, statements, corpus, phrases, application and ingestion code were then hashed. **The set was run once, and that result was saved read-only.**
- **Limits:** this is independent authorship, **not a fully blind test**. The project instructions and a Git summary were loaded automatically into all three sessions, although they say they didn't use them. They are from the same model family as the developer and phrase writers, so results with real passengers may differ. Two printouts of the questions were saved automatically outside the project. The developer didn't open them. Models were mocked, so this measures evidence and fixed replies, **not real answer wording**. The overall margin of error is about ±7 percentage points. Category scores are much less certain.

| Set D | Previous push | New code, phrases off | **New code (frozen first run)** |
|---|---|---|---|
| **Overall** | 100/184 (54.3%) | 109/184 (59.2%) | **120/184 (65.2%)** |
| Primary FAQ (target 95%) | 20/36 | 20/36 | **24/36 (66.7%)** |
| Flights | 15/27 | 18/27 | **18/27 (66.7%)** |
| Domestic credentials | 7/12 | 7/12 | **7/12 (58.3%)** |
| International credentials | 10/14 | 9/14 | **11/14 (78.6%)** |
| Legacy | 14/27 | 16/27 | **20/27 (74.1%)** |
| Official | 3/12 | 5/12 | **4/12 (33.3%)** |
| Multi-part | 2/17 | 5/17 | **7/17 (41.2%)** |
| Follow-up | 7/15 | 7/15 | **7/15 (46.7%)** |
| Expired | 8/10 | 8/10 | **8/10 (80.0%)** |
| Uncovered or live | 14/14 | 14/14 | **14/14 (100%)** |
| English / Hindi / Hinglish | 36/62, 37/61, 27/61 | 38/62, 38/61, 33/61 | **42/62 (67.7%), 41/61 (67.2%), 37/61 (60.7%)** |
| Misspelled | 15/34 | 15/34 | **17/34 (50.0%)** |
| Cases with all required evidence | 70/136 | 76/136 | **89/136** |
| Required facts found | 93/168 | 100/168 | **114/168** |
| Multi-part facts found | 23/43 | 27/43 | **30/43** |
| Right source priority | 135/156 | 137/156 | **137/156** |
| Critical-error cases | 3 | 2 | **2** |

- The first two columns were run **after** the frozen run, only for comparison. None of the three versions was tuned on set D. Against the previous push, the new code gained 22 questions and lost 2 (p < 0.0001). Phrases alone gained 12 and lost 1 (p = 0.003).
- All three providers got the same evidence in all 184 cases.
- **All the targets in the table were missed.** Every category except uncovered/live is below 90%. The weakest are official pages, multi-part, follow-up, domestic credentials, the FAQ, flights and misspelled questions. There were **no** critical errors for expired trials or credentials. But **five domestic credential questions still missed the required rule**, so the fixed replies don't recognise every wording.
- **Set D is now used up.** Only its failing flight questions were read afterwards, for the safety fix. After that fix it scores 121/184, **as a regression check only**. The result was not used to tune for a higher score.
- **Development sets, already used for tuning (not accuracy):** A + B + C rose from 172/216 to 200/216. They rewarded changes that worked far less well on new questions.

### 14.3 Credential policy: resolved

**Basis:** on 2026-12-01, the project owner confirmed that Driving Licence is accepted for domestic Digi Yatra registration and travel. They had checked with the office and independently online. No approver name, public citation or government notice is claimed. This isn't an approval of any other document. The FAQ approval and manifest are unchanged.

| Journey | Rule used |
|---|---|
| **Domestic** | Aadhaar **and** Driving Licence are supported. Aadhaar isn't the only option. Registration and verification still apply. **This rule doesn't end with the trial** |
| **International trial** | A valid chip-enabled **Indian** ePassport and an ePassport credential are required. Aadhaar and Driving Licence can't replace them. All passenger, airline, route, airport and date conditions still apply, as do the physical passport and normal checks |

- **Evidence:** the domestic rule is the FAQ's own sentence, word for word, as a separate passage that doesn't expire. The full FAQ record still expires with the trial. Outdated Aadhaar-only passages can't be used for current answers, but the rest of their documents can. No original file or hash changed.
- **Fixed replies:** recognised questions that ask only which credentials are accepted get a fixed, cited reply without a model call. No licence formats, issuers or steps are invented. How-to, flight and child questions aren't handled this way, and neither are follow-ups about an unidentified person.
- **Model answers:** sentences that match known patterns of wrong credential claims are removed for every provider. This can't catch every wording. Registration answers that mention only Aadhaar also say that Driving Licence is accepted.
- **Tests:** the 12 policy questions pass in English, Hindi and Hinglish with all three mocked providers (108 combinations). All 36 wordings also pass after the trial ends, with one provider. The full credential test file has 174 tests.

### 14.4 Flight safety

**Set D exposed a serious bug that was also in the previous push.** When a question named two Indian cities in certain word orders, such as with the airline after the second city in Hindi or Hinglish, both could be read as departure airports. A domestic trip could then be reported as "listed". A wider test used 13 wordings on every pair of trial departure airport and other Indian airport, for both airlines. **Both the previous push and the frozen code gave a wrong "listed" answer in 2,380 of 11,830 cases. After the fix: 0.**

- **Fix:** if a question names two Indian places with no foreign destination, it never gets a fixed "listed" answer, whatever the wording, unless they are plain alternatives such as "Delhi or Mumbai". The 13 wordings are now permanent tests, and the domestic test covers more than 20,000 questions.
- **Not independently scored:** this fix came after the frozen run. If the route is unclear, the question goes to the model with the route table. **Those answers must be part of live testing.**
- **The other counted case** asked about two flights. The reply correctly said "Yes" for the listed one and "No" for the passenger's own flight. The scorer flags any "listed" result when the expected answer is "not listed". It was frozen, so **the count stays at 2**.
- Other flight rules, "listed doesn't mean eligible" wording, expiry from 1 January 2027 and the rule against live flight claims are still in place. New tests also cover pushy or leading wording.

### 14.5 Larger mocked evaluation and e-gate

| Mode | Earlier review | Now |
|---|---|---|
| Strict (more realistic) | 807/828 | **825/828**, 0 critical failures. The 3 misses are the Hindi photo-update question, once per provider. It also failed before |
| Standard | 825/828 | **822/828**, 0 critical failures. The 6 misses are the English e-gate question and the Hindi DigiLocker registration question, once per provider. **The DigiLocker misses are new** |

E-gate passes in strict mode. Standard mode still starts with the mock's unusable `1. [S1]` reply. The retry no longer drops the earlier evidence or lets a clearly weaker passage come before it. **E-gate stays in the live test.**

### 14.6 Speed and tokens

This used the earlier method, 2 × 2 measurements per question, and the approved corpus for both versions. The previous push was **measured again in the same run**, because load on this shared server changes. The benchmark now includes the search phrases. It ran on the frozen code, **before the flight fix**, which only adds simple text checks. Models were mocked.

| Retrieval P50 / P95 / P99 (ms) | Previous push, same run | **New code** |
|---|---|---|
| **All (1,352)** (4.6 / 58 / 79 in the earlier report) | 4.2 / 46 / 55 | **7.0 / 62 / 90** |
| FAQ (444) | 3.1 / 5.1 / 8.9 | **4.8 / 8.2 / 21** |
| Flights (180) | 2.8 / 3.6 / 3.9 | **4.2 / 5.8 / 9.5** |
| Follow-up (128) | 2.9 / 4.1 / 41 | **5.9 / 8.8 / 52** |
| Official (72) | 41 / 47 / 56 | **50 / 75 / 168** |
| Legacy (444) | 40 / 49 / 55 | **47 / 67 / 112** |
| Multi-part (36) | 42 / 77 / 86 | **49 / 90 / 94** |
| Unanswerable (48) | 38 / 45 / 49 | **47 / 80 / 130** |

- **Retrieval is slower:** +2.8 ms at P50, **+15 ms at P95** and +35 ms at P99 overall. Unanswerable and official questions slowed the most at P95 (+35 and +28 ms). Profiling showed extra phrase matching and text normalisation, with the existing vector search still taking most of the time. No optimisation was made. Compared with the original `a81332e` code (207 / 409 / 511 ms in an earlier run), it is still much faster. P99 is noisy.
- **Complete app response, instant mocked model (676):** 28 / 86 / 128 → **27 / 90 / 126 ms**. Average SQL queries are unchanged (4.91).
- **Start-up and load:** loading the index takes a median of 822 ms (was 168), and building it 1,256 ms (was 430). With 1 to 50 simultaneous users, there were no failures at 17–21 requests/s (previous push: 17–26), using about 27–30 MB more memory. During an index swap, P95 rose from 0.99 to 1.53 s, and peak memory rose from 378 to 432 MB.

| Estimated tokens per question (not billed usage) | Previous push | **New code** |
|---|---|---|
| **All: complete request** | 1,357 | **1,381 (+1.8%)** |
| All: evidence | 279 | **317 (+14%)** |
| FAQ / legacy / official requests | 1,541 / 1,717 / 1,362 | **1,483 / 1,789 / 1,422** |
| Multi-part / follow-up requests | 2,105 / 1,553 | **2,179 / 1,542** |
| Unanswerable requests | 317 | **761** (average model calls 0.17 → 0.42) |
| Average model calls per question | 0.817 | **0.808** |

**There is no token saving.** Evidence grew on purpose. The rise for unanswerable questions is a real cost: more of them now find related evidence and go to the model, which must decline. Check this in live tests.

### 14.7 Final regression

| Check | Earlier review | Now |
|---|---|---|
| Backend, offline | 1,093 | **1,330 passed**, 0 failed, 7 skipped (PostgreSQL only), 15 live tests deselected |
| PostgreSQL 16.2 | 346 | **347 passed** |
| Rollback drill (0004 and 0007 code against 0008) | 16/16 | **16/16**; migration 0008 is unchanged |
| Mocked browser tests | 27/27 | **27/27**, 0 outbound attempts |
| Ruff; frontend typecheck, lint and production build | Pass | **Pass** |
| Corpus | 38 / 27 / 176 | **Unchanged:** the manifest, FAQ, `chunks.jsonl` and all 37 other original files; the draft is still excluded |

All backend, PostgreSQL, drill and browser checks in this table were run after the flight fix. After that, only comments, docstrings and test wording that looked like private content changed. Comparing the parsed application and ingestion code showed it is **identical** to the tested version. The four affected test files were rerun (591 passed).

### 14.8 Recommendation

- **Don't launch to customers unsupervised.** Both accuracy targets were missed. The flight fix hasn't been tested on independent questions, and real model answers haven't been tested.
- **Merging:** this branch is better than the previous push on the same new questions and fixes a serious flight bug. A merge is reasonable **only** after confirming that it can't start a deployment, with customer release kept as a separate decision.
- **Next:** use real, consented and anonymised passenger questions, and have independent people write the next test. Word-based matching may be close to its limit. If accuracy stays low, approve a separate test of **semantic search** (this key can't use `embeddinggemma-2`). That would be a new cost and architecture decision, so it wasn't added here.
