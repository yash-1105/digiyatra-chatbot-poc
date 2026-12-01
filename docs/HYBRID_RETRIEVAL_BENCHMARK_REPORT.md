# Hybrid retrieval benchmark and final architecture decision

2026-12-02. Release branch: `feature/priority-knowledge-retrieval`. Application code: **`3c5747c`**. **Nothing was merged, deployed or enabled.** This report contains no questions, passages, search phrases or secrets.

> **All scores here are development results.** Sets A to D have been inspected and used for tuning. The models were mocked, so these results measure evidence and fixed replies, **not real answer wording**. They aren't independent or customer-facing accuracy. The last independent score was **65.2%** (120/184, code `a44615d` before its flight fix). **The release code has no independent score.**

## 1. Decision

| Decision | Result |
|---|---|
| **Search** | **Lexical (words and search phrases) with adaptive evidence selection.** No embedding model, weights or extra dependencies |
| **Original knowledge** | **Curated, not removed** (§6) |
| **e5-small hybrid** | **Not adopted, by a narrow margin.** It showed a real gain on set D but failed one of the two checks set beforehand (§5) |
| e5-base / bge-m3 | e5-base costs more for no useful gain. bge-m3 wasn't downloaded: its memory alone would cost more than the $10 limit |

## 2. Where answers were lost

This was measured on set D before any change, for each required fact. The right passage was in the top 5 for **84%** of facts (top 10: 89%, top 20: 94%), but only **68%** reached the final evidence. These figures use the best rank in two lists (the FAQ, and everything else), so they flatter lexical search slightly.

| Where the 54 lost facts (of 168) were lost | Facts |
|---|---|
| In the top 5, but dropped: evidence assembly 14, source tier choice 10 | **24** |
| Ranked too low: 6th to 20th 9, below 20th 8 | 17 |
| Refused before gathering evidence 5; follow-up context 4; a fixed reply took over 2; credential rule not triggered 2 | 13 |

**Embeddings could directly fix only the 17 ranking losses.** The main limit was evidence selection: three passages, sometimes one more, or one per question part if that was higher.

## 3. Models tested

Files were pinned to a commit and checked against the hashes published by Hugging Face. The model card's rules were followed: `query:`/`passage:` prefixes in every language, at most 512 tokens, the average of the real tokens, and L2 normalisation. Everything stayed in a separate project-local environment, and the application's environment was unchanged.

| | e5-small (int8) | e5-base (int8) | bge-m3 |
|---|---|---|---|
| Licence / vector size | MIT / 384 | MIT / 768 | MIT / not tested |
| Files (model and tokenizer) | 123 MB | 284 MB | about 2.3 GB; its official ONNX files include no int8 version |
| Extra memory, encoder alone | **about 228 MB** | about 441 MB | not tested; at least $23 a month |
| One question, one thread, P50 / P95 | 5.2 / 7.5 ms | 18.6 / 34.5 ms | not tested |
| Four simultaneous callers, P95 | 8.4 ms | 28.5 ms | not tested |
| Set D required facts, right passage in the top 5: alone / best hybrid | 67.3% / 84.5% | 67.9% / 85.1% | not tested |

- **Memory:** loading the Hugging Face tokenizer takes about 295 MB, against about 57 MB for the model's own SentencePiece file. Token ids matched on all 576 real texts. In an additional 15 unusual inputs, only empty or blank ones differed, and the API rejects those. The switch, with ONNX's memory pool off, cut the total from about 500 MB to 228 MB. Vectors matched (lowest similarity 0.9999998).
- **int8** was as accurate as fp32 in the main hybrids. Its vectors vary slightly with batch size, so each text was embedded separately. **This int8 file targets AVX-512 VNNI CPUs.** Railway's CPUs are unknown and may be slower.
- Only one of 161 passages is longer than 512 tokens: the flight table, which uses exact matching. For the test, it was split and returned whole. Exact vector search was enough for a corpus this size.
- **Hinglish is e5-small's weakest language** (59% alone on set D, against 75% for lexical search). Converting the question to shared concept words raised that to 71%. Adding the previous question raised follow-ups from 33% to 67% (12 facts).
- Separate vectors for short headings lowered dense top-5 recall on sets A to C from 82% to 70%, so they weren't used.

## 4. Candidate ranking: every method over one shared list

Share of required facts with a passage that states them in the top 5 (168 facts in each group). Only sets A to C were used to choose how the methods were set up.

| Method | A–C | Set D | Set D MRR |
|---|---|---|---|
| A. Lexical with phrases (previous push) | 89.3% | 76.8% | 0.626 |
| B. Dense only (e5-small) | 82.1% | 67.3% | 0.548 |
| C. Hybrid, reciprocal rank fusion | 92.9% | 83.3% | 0.672 |
| C. Hybrid, summed scores | 95.2% | 82.7% | 0.718 |
| **D. Hybrid, summed scores and journey metadata** | 95.2% | **84.5%** | **0.721** |
| D without the search phrases | 92.3% | 80.4% | 0.671 |

**The 2,658 search phrases still help,** even with embeddings, so they stay.

## 5. Final comparison in the real pipeline

These results come from the benchmark version of the code. Every version used the curated knowledge and the same safety rules. "Previous" is the earlier selection with the new routing fixes. Costs are evidence tokens per question (the app's estimate).

| Version | A–C (216) | Set D (184) | Tokens, A–C / D |
|---|---|---|---|
| Previous (fixed limit of 3) | 200 | 138 | 371 / 320 |
| Improved lexical, fixed limit of 3 / 4 / 5 / 6 | 204 / 204 / 208 / 209 | 145 / – / 147 / – | A–C: 358 / 428 / 509 / 562 |
| **Lexical, adaptive** (benchmark version) | 207 | 145 | 363 / 385 |
| Hybrid, adaptive | 208 | **156** | 422 / 456 |
| Hybrid, fixed limit of 5 | 209 | 154 | 522 / 520 |

Limits of 4 and 6 were compared on A to C only. The adaptive settings were chosen from A to C and the wider evaluation, before any of these finalists was run on set D.

**Hybrid against lexical, both adaptive**
- **Set D:** 11 gained, 0 lost (p = 0.001). At a fixed limit of 5 and nearly equal tokens, it was 8 gained, 1 lost (p = 0.039). **This is a real gain on set D.**
- **A to C:** 2 gained, 1 lost. Lexical rules were tuned on these sets, so there is little room for a gain.
- **Correction:** earlier updates said that e5-small added "0 to 4 questions, none significant". In that run, the rule that lets a clearly better passage go first almost never took effect. The results above replace it.

**Adoption rule, set before these results were known:** e5-small had to (1) be significantly better on set D with production-like knowledge (no official records) **and** no worse on A to C, and (2) be no worse on the wider evaluation. Even then, the gain had to justify the cost.

| Check | Result |
|---|---|
| Production-like knowledge, set D (166 questions) | 7 gained, 0 lost (p = 0.016): **pass** |
| Production-like knowledge, A to C (192 questions) | 2 gained, 1 lost: **pass** (no worse) |
| Wider evaluation (828 requests), strict / standard | Lexical 828 / 822, hybrid 828 / **819**: **fail**, by one question tried with each provider |

It therefore failed the rule narrowly. The gain was also clear on only one group of sets, so it wasn't reproducible. It would add about 228 MB, about 20% more evidence tokens (production-like run), the model files and two main new dependencies. **If independent questions miss the target, re-test e5-small first.**

## 6. Original knowledge: what happens without it

All 26 documents and 119 passages were read in full. This comparison was run **before** the routing fixes and adaptive selection, and only the knowledge changed. "Outdated evidence" counts questions whose evidence or answer contains text withheld as outdated or contradictory.

| Knowledge | A–C (216) | D (184) | Outdated evidence, A–C / D | Wider evaluation, standard / strict |
|---|---|---|---|---|
| A. Full | 200 | 121 | 9 / 6 | 822 / 825 |
| **B. Curated (chosen)** | **200** | **121** | **0 / 0** | **822 / 825** |
| B, stricter: also without the 19 undecided passages | 197 | 113 | 0 / 0 | not run |
| C. No original knowledge | 162 | 91 | 0 / 0 | **582 / 582**, 18 critical failures |
| D. FAQ only | 143 | 83 | 0 / 0 | not run |

- **Full and curated also scored the same after the routing fixes:** 200 and 138.
- **Production-like (no official records):** curating cut outdated evidence from 13 + 8 questions to 0, and critical errors from 4 + 2 to 1 + 1, **without changing the score**. The two left are explained in §8.
- **Without the original knowledge,** legacy questions score 0/24 and 0/27. Registration, troubleshooting, children, app, face verification, privacy retention and support answers are lost.
- Configurations C and D didn't lower the FAQ, flight or uncovered-question scores by more than two questions.

| Review result | Passages |
|---|---|
| Valid | 89 |
| Needs a content-owner decision (**kept, with existing caveats, not approved**) | 19 |
| Superseded / conflicting / historical / irrelevant | 4 / 3 / 3 / 1 |
| **Action taken on 11 passages** | 4 excluded; 3 kept only for the past; 4 trimmed (only the exact claim is withheld) |

| Final count | Passages |
|---|---|
| **Physical corpus** (unchanged, `c66686c9b72f…`) | **176** (57 FAQ + 119 original) |
| **Eligible for current answers** (including the 4 trimmed passages; date rules still apply) | **169** (57 FAQ + 112 original) |

- **It fails safely:** each decision is tied to its passage's ID and content hash. Loading stops if a passage changed or is missing, if a decision is for the FAQ, if the action is unknown, if the exact text isn't found exactly once, or if the file's checksum is wrong. The packaging script stops if the file is missing. **If the file is missing at start-up, the app still runs but without these protections,** so check the hash (§11).
- This is a technical review under the project owner's instructions, **not content-owner sign-off**. The full private report is `knowledge/evaluation/legacy_review/LEGACY_REVIEW.md`.

## 7. Release configuration

| Setting | Value | Meaning |
|---|---|---|
| `EVIDENCE_SELECTION` | **`adaptive`** (default) | Set `fixed` to go back to the earlier selection, limited by `CONTEXT_TOP_K`. Restart the backend after a change |
| `EVIDENCE_MAX_PASSAGES` | `6` (default) | Upper limit; some questions can get one more. Token budgets still apply |
| `CONTEXT_TOP_K` | `3` (default) | Used only when the selection is `fixed` |
| `RAG_CONTEXT_OPTIMIZATION_ENABLED` | `false` (default) | **Keep it off.** It was off in every test. Check Railway's actual value |
| `EMBEDDING_PROVIDER` | `lexical` | Adaptive selection itself always uses local word matching |

**How adaptive selection works**
1. The deterministic rules for approval, dates, replaced claims, credentials, flights and fixed replies run first.
2. The first passage stays first unless another is clearly better, or comes from a higher tier and matches at least as well. FAQ passages can move up this way only for trial questions. A strong FAQ match always stays first.
3. Another passage is added only if it matches nearly as well as the best one, or adds important missing coverage.
4. **A part that the FAQ covers gets nothing extra.** Similarity never adds FAQ passages that its rules didn't find related, and FAQ passages chosen by its rules are never removed.
5. Precise topics, official accounts and questions about the past aren't given similar passages. Non-tiered answers of this kind use at most three passages.

It stores nothing between requests. Eight simultaneous callers get the same results as one. It makes no model calls for search or ranking.

## 8. Final development results (release code `3c5747c`)

| | A–C: previous → release | Set D: previous → release |
|---|---|---|
| **Overall** | 200 → **204/216 (94.4%)** | 138 → **148/184 (80.4%)** |
| Primary FAQ | 53 → 55/60 | 26 → 28/36 |
| Official pages (test statements) | 9 → 8/9 | 4 → 6/12 |
| Legacy | 21 → 23/24 | 21 → 23/27 |
| Multi-part / follow-up | 15 → 16/18, 17 → 17/18 | 7 → 8/17, 10 → 11/15 |
| Flights / expired / uncovered | 36/36, 12/12, 15/15 | 25/27, 9/10, 14/14 |
| Domestic / international credentials | – | 9 → 10/12, 13 → 14/14 |
| English / Hindi / Hinglish | 80/84, 56/60, 68/72 | 49/62, 47/61, 52/61 |
| Misspelled | 27 → 28/31 | 20 → 25/34 |
| Required facts found | 152 → 155/168 | 126 → 134/168 |
| Evidence tokens per question | 371 → 419 | 320 → 410 |

- **Compared with the previous selection:** 6 gained and 2 lost on A to C, and 11 gained and 1 lost on set D. Together they score 352/400, the same as the benchmark version, but **that version broke safety rules** (§9). The release code was not tuned for a higher score.
- **Combined across A to D:** FAQ 83/96, official 14/21, legacy 46/51, multi-part 24/35 and follow-up 28/33.
- **Critical flags:** 2, both from before this work, and no new ones. In d1-046, the reply is correct: it says "No" for the passenger's own flight. In a-047, the expected answer is disputed. **Wrong "listed" answers in 11,830 domestic-route cases: 0.** The 12 final flight, arrival, unknown-place and trial-expiry checks pass. They include every FAQ question on 1 January 2027.
- **Outdated or forbidden evidence:** 0.
- **Wider mocked evaluation (release knowledge):** strict **825/828**, standard **816/828** (before: 825 and 822), with no critical failures. Strict mode misses Hindi photo updates, which also failed before. Nine of the 12 standard-mode failures are e-gate, in all three languages. There, the mock first replies only "1.", and the retry uses a different source. E-gate passes in strict mode. **It must be in the live-model tests.**

## 9. Problems found and fixed during this work

| Problem | Where it was found |
|---|---|
| **The old 24-airport list could override a verified airport count.** Search rebuilt the list from other parts of the same answer. A verified list without a total, and mixed questions, had similar gaps | The benchmark; confirmed in the unchanged application |
| The first version of the airport fix could make an unrelated question look relevant. If both parts of the old answer were replaced, the count could also lose its first position | Per-question comparison; code review |
| **The shared test corpus had no search phrases or review decisions,** so many earlier "all tests pass" results didn't cover the real release configuration. Evaluations and package start-up did load the phrases. With the real configuration, 17 tests failed. Some needed only updated expectations, but others were **problems already in the earlier version** | Fixture review |
| Written phrases replaced an FAQ's own heading, so its exact question could lose its place | Release-configuration tests |
| Strong FAQ matches could give way to other sources. An off-topic question could be answered, and a visa-fee question got a FAQ record | Release-configuration tests |
| Similar wording could choose a bare video link, or the account-deletion topic for a video request with no subject | Release-configuration tests |
| The first adaptive version added FAQ passages to unanswerable questions, added passages to covered questions, and removed a required fact. **Its benchmark score didn't show this** | Full test suite (46 failures) |
| The benchmark's ranker stored scores on an object shared by all requests, so simultaneous questions could have mixed evidence. **It never reached the application** | Code review |
| Any route turned off the credential reply; follow-ups lost their credential; one fixed sentence had no source | Set D (development) |

## 10. Cost and resources

**Final performance check** of the frozen release code. It compares the previous push (`a44615d`) and the release in the same run, with the approved corpus, search phrases and, for the release, review decisions. Each version had 676 retrieval and 676 chat measurements. Models were mocked and outbound network access was blocked. This server is shared, so P99 is noisy, especially for small groups.

| Retrieval P50 / P95 / P99 (ms) | Previous push | **Release** |
|---|---|---|
| **All (676)** | 6.1 / 46.4 / 52.4 | **6.3 / 48.2 / 57.4** |
| FAQ (222) | 4.4 / 7.2 / 9.3 | 4.4 / 7.0 / 11.2 |
| Legacy (222) | 40.9 / 47.0 / 51.4 | 40.4 / 49.8 / 65.6 |
| Flights (90) / follow-up (64) | 3.9 / 5.4 / 5.8; 5.2 / 7.5 / 42.9 | 4.0 / 5.0 / 5.2; 5.6 / 7.5 / 48.6 |
| Official (36) / multi-part (18) / unanswerable (24), P95 | 51.7 / 96.3 / 53.1 | 49.1 / 76.4 / 51.7 |

| Other measurements | Previous push | **Release** |
|---|---|---|
| Complete app response, instant mocked model, P50 / P95 / P99 (ms) | 29 / 111 / 167 | 28 / **127 / 211** |
| Estimated tokens: evidence / complete request | 305 / 1,369 | **298 / 1,366** |
| Average model calls / SQL queries per question | 0.808 / 4.91 | 0.811 / 4.91 |
| Unanswerable questions (24): complete request / model calls | 746 / 0.42 | **975 / 0.50** |
| Median time to load / build the index | 0.82 / 1.20 s | 0.98 / 1.33 s |
| Memory: search index and 40 questions / whole test process (two runs each) | 145–146 / 309–310 MB | 150–151 / 314–315 MB |

- **There is no material slowdown in retrieval:** +1.8 ms at P95. Complete responses were 16 ms slower at P95 and 44 ms slower at P99. The retrieval results don't explain this, and it wasn't investigated further. Watch response times after deployment. The load test was not repeated.
- **Memory grows by about 5 MB, or roughly $0.05 a month.** No embedding package, model file or reference is in the requirements, lock file, Dockerfile or application code. The requirements, lock file and Dockerfile haven't changed since the previous push.
- **Tokens in this benchmark didn't change** (−0.2%). Its question mix differs from sets A to D, where evidence grew by 13% to 28%, so expect some growth with harder questions. Unanswerable questions cost more because more of them reach the model, which must decline them.


**Railway prices, checked on 2026-12-01** (Railway's pricing and plans pages): memory $10 per GB-month, CPU $20 per vCPU-month, egress $0.05 per GB, volumes $0.15 per GB-month. Charges follow measured use. At a **hard limit, Railway takes all workloads offline** (minimum hard limit: $10).

| Estimated extra cost per month | Selected (lexical) | e5-small (not adopted) |
|---|---|---|
| Memory per always-running API worker | **about $0.05** (about 5 MB) | **about $2.30** (228 MB, encoder alone) |
| Each extra worker | no model copy | another $2.30: each process loads its own copy |
| CPU | a few ms more per question; negligible at low traffic | about 5 ms per question, plus start-up; negligible at low traffic |
| Start-up | no model to load | about 0.9 s to load the model |
| Docker image | no model files or extra packages | about 123 MB of model files, plus packages |

- The model memory figure is for the encoder alone. The benchmark didn't run e5-small inside the full API process under load, so total peak memory there is unknown. **Nothing has been measured on Railway.** Before release, check current usage and how much is left under the hard limit.
- The API process used about 360 MB at peak in the earlier load test (code `a44615d`), or about $3.60 a month at this price if it were constant. That is memory only: it excludes PostgreSQL, CPU, the Vercel frontend, the sync job, model-provider charges and the subscription. **The selected design adds no service, database, worker or paid API.**

## 11. Private files, rollback and release steps

- **New required file:** `knowledge/deploy/eligibility.json`. Its file SHA-256 is `cc7b71bb093c652e0b032e70b80616f7b0d1ce85995f2f075133cc541cee999c`. Package inventories show `eligibility_sha256` `a784dcb04bafe55d…`. This second value covers only the decisions in a fixed JSON format and is stored inside the file, so it can't be the file's own hash.
- **`phrases.json`** works the same way: the file hash is `318baa09…` and `phrases_sha256` is `7956026c…`. Both were recalculated and match in the local file and packages. **This was never a packaging error.**
- `PRIORITY_KNOWLEDGE_RETRIEVAL_REPORT.md` §12 has the full list. **No model weights or caches need to be transferred.**
- **Database:** no new migration. 0008 and its tested rollback steps are unchanged.
- **Rollback:** for adaptive selection alone, set `EVIDENCE_SELECTION=fixed` and restart. This keeps every safety fix and the curated knowledge. To go back to an older backend, follow `FINAL_DEPLOYMENT_READINESS.md` §8, including the migration stamp. Older code ignores `eligibility.json`, so **outdated claims could return**.
- **Airport fix:** `9d0f000` sits directly on `0fd9b32`. Its follow-up, `5943b08`, keeps the count in the right position. **Release them together.** Don't publish an airport count before both are live.

## 12. Independent acceptance: pending

The human evaluation pack is in `knowledge/evaluation/independent_template/` (private). It asks people for at least 180 questions, balanced across three languages, with no AI-written questions. Separate people set the expected answers before testing.

Report these separately: candidate recall, final evidence, fixed replies, mocked models and live models. Targets: **at least 90% overall, at least 95% on the FAQ, and zero critical errors, false flight confirmations or expired-trial availability claims.** The first run counts. Don't tune on it and then call it independent.

The embedding experiment code is not on the release branch.
