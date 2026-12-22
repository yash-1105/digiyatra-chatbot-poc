# Privacy and Guardrails Report

Date: 2026-12-22 · Branch: `feature/privacy-guardrails` · Status: implemented and tested locally, **not deployed**

## 1. Summary

| Management requirement | Result |
|---|---|
| Passenger personal data must not be collected, retained, logged or sent to AI providers | A message in which personal data is detected is rejected. It reaches no provider, database, cache, conversation memory, analytics event or application log. Detection is not complete (section 6). |
| A personal data screener before chatbot processing | Added in the browser (before sending) and in the backend (authoritative, before any other processing). |
| Stronger privacy and security guardrails | Input, retrieved text, provider requests, answers, logs and AI spending are covered, identically for all three providers. |

**Measured accuracy (current version, VAPT remediation, `docs/VAPT_REPORT.md`).** On a fresh, sealed set of 720 synthetic messages in English, Hindi and Hinglish, scored once and never used for tuning, the screener detected 491 of 510 messages with personal data (**96.3%**). It wrongly rejected 6 of 210 ordinary messages (**2.9%**). It caught **99.2%** of plainly typed identifiers and **94.0%** of deliberately disguised ones. Four of the six rejected ordinary messages give only the last four digits of a card or Aadhaar number, which the current policy blocks on purpose (section 5).

*Earlier measurement (commit ff6020a):* on 400 unseen synthetic messages, 163 of 200 (81.5%) were detected, with 5 of 200 (2.5%) false positives; 91% of plain and 63% of disguised identifiers were caught.

**Automated detection cannot guarantee that every form of personal information is found.** The notices asking passengers not to share personal details remain necessary.

**Decisions needed before launch**

1. Set and confirm data retention with each AI provider, starting with Sarvam (section 9).
2. Approve the analytics retention period. Deletion is implemented, with a proposed 13 months, and stays off until approved (section 8).
3. Decide whether a masked "last four digits" mention should still be rejected (section 5).
4. Approve deployment. The backend must go first (section 10).

## 2. Weaknesses found

| # | Weakness before this work | Effect |
|---|---|---|
| 1 | Detected data was replaced and the rest of the message was still processed and sent to the AI provider | A missed or partly matched identifier left the server |
| 2 | Only seven types were covered. PAN, driving licence, payment card, bank account, UPI, date of birth, address, names, biometric data and API keys were not | These were sent and could be stored in the browser |
| 3 | Spelled-out digits and identifiers split over several messages were not detected | Easy to miss by accident |
| 4 | Answers were not screened for personal data | A leaked identifier would have been shown and stored |
| 5 | Browser and backend used different patterns | Inconsistent results |
| 6 | Sarvam received an identifier derived from the visitor's conversation (`x-session-affinity`) | Messages of one visitor could be linked by the provider |
| 7 | Uvicorn's own log lines bypassed the redaction filter and included the client address and query string | Addresses in server logs |
| 8 | Database error messages could include stored values, and validation errors repeated unknown field names | Client text in logs or responses |
| 9 | The rate limiter kept IP addresses in memory, and a debug log line printed the full address | Unneeded personal data |
| 10 | Links with an upper-case scheme or starting with `www.` passed the link filter | Unapproved links could appear in answers |
| 11 | Retrieved text could imitate the markers that separate evidence from instructions | Indirect prompt injection |
| 12 | No overall limit on AI calls, only limits per visitor and provider | Distributed abuse could run up cost |

The old redactor detected 15% and 21% of the personal-data messages in the two blind test sets (section 5).

## 3. What changed

**Screening**
- `backend/app/security/privacy.py` is the backend screener. `frontend/src/lib/privacy/screen.ts` is the browser version.
- Both read the same rules (`privacy_rules.json` and `rules.json`, byte-identical copies). A test fails if the files or the decisions differ.
- Text is normalised first: Unicode forms, invisible characters, Indian digits, look-alike letters, spelled-out digits in English, Hindi and Hinglish, and characters separated by spaces or punctuation.
- Dates, times, money, statistics, flight numbers, public helplines and official addresses are recognised so that they are not mistaken for identifiers.
- The current message is also checked together with the last eight passenger messages, to catch split identifiers.
- No new dependency was added.

**When personal data is detected**
- The browser does not send the message. A notice in English or Hindi asks the passenger to remove the information. The text stays in the input box for editing and is not stored.
- The backend answers a direct request with HTTP 422 and `personal_data_detected`. The notice never repeats the detected text.
- Only the type of data is logged, for example `privacy blocked surface=message categories=aadhaar`.
- If the message completes an identifier started earlier, the server forgets that conversation and the browser replaces the earlier pieces.

**History and answers**
- History sent by the browser is treated as untrusted. Unusable turns are dropped, and supplied assistant turns are ignored.
- History saved by an older version is screened when it is loaded.
- A question is stored in the browser only after the backend has accepted and answered it.
- Answers are screened before they are returned, remembered, displayed or stored. Contacts published in the approved documents are allowed.

**Data minimisation**
- No visitor, session or conversation identifier is sent to any provider.
- The rate limiter keeps salted hashes that change with every restart, and forgets idle visitors.
- Uvicorn log lines contain neither address nor query string. Its error lines and tracebacks are redacted.
- Database errors hide values. Validation errors name only known fields.
- Administrator login, sessions and login throttling are unchanged.

**Guardrails**
- Requests to defeat airport security or identity checks, or to travel on someone else's documents, are refused without calling a model.
- More patterns cover prompt extraction, jailbreaks and requests for other passengers' conversations.
- A retrieved passage that contains instructions to the assistant is not used, and evidence markers inside retrieved text are removed.
- Sentences in which the assistant asks for an identifier are removed from answers.
- The link filter covers every form that the chat would turn into a link.
- `AI_CALLS_PER_HOUR` (default 1000, `0` = off) limits provider calls for all visitors together, per backend process.

The system prompt, models, provider settings, source priority, citations, statistics, video recommendations and dashboard are unchanged.

## 4. Data flow

```mermaid
flowchart TD
    P[Passenger types a message] --> B{Browser screener}
    B -- personal data --> N[Localised notice<br/>text stays in the input box only]
    B -- clean --> X[Next.js proxy<br/>no chat storage]
    X --> L[FastAPI: size and rate limits<br/>salted address hash in memory]
    L --> S{Backend screener<br/>message + history + earlier turns}
    S -- personal data --> R[HTTP 422, no copy kept<br/>log: type of data only]
    S -- clean --> G{Guardrails}
    G -- unsafe --> F[Refusal, no AI call]
    G -- allowed --> K[(LanceDB / PostgreSQL<br/>approved knowledge)]
    K --> Q{Request check}
    Q --> A[Sarvam, Anthropic or Novita<br/>question, short context, evidence<br/>no identifiers]
    A --> O{Answer screener, links,<br/>grounding, citations}
    O -- unsafe --> E[Safe fallback answer]
    O -- clean --> C[Answer]
    C --> M[Server memory<br/>up to 1 hour, not on disk]
    C --> D[(PostgreSQL analytics<br/>topic, status, time, tokens)]
    C --> H[Browser history<br/>this device, 7 days]
```

### What each place holds

| Place | Passenger-related content | Kept for |
|---|---|---|
| Browser local storage | Accepted questions and answers | 7 days, or until cleared |
| Browser cookie | Random value that protects the conversation from other visitors | 24 hours |
| Next.js server | None stored by the application | – |
| FastAPI memory | Accepted recent turns; salted address hashes | Up to 1 hour of inactivity; the rate-limit window |
| PostgreSQL | Conversation key (hash), topic, allow-listed keywords, status, times, provider, tokens, Yes/No feedback. No question text | No limit set (section 8) |
| FAQ cache | Approved answers only, never passenger questions | Until the knowledge changes |
| LanceDB | Approved knowledge only | Until rebuilt |
| Application logs | Status, counts, timings, types of detected data | Set by the hosting platform |
| Hosting platform logs | Vercel and Railway may record IP addresses outside the application | Set by the platform |
| AI providers | Accepted question, short context, evidence | Section 9 |
| Database backups | Same as PostgreSQL | Set by the hosting platform |

`LOG_CHAT_CONTENT` must stay `false` in production. If enabled for local debugging, it logs accepted messages only.

## 5. Categories and test results

**Supported categories:** Indian and international phone numbers, email, Aadhaar and Virtual ID, passport, PAN, driving licence, PNR and booking references, boarding pass and ticket identifiers, one-time codes, passwords and PINs, bank accounts and IFSC, payment cards, UPI, date of birth, address, personal names in an identifying context, raw biometric data, API keys and tokens, and other long identification numbers.

### Accuracy

Two test sets were written separately, without access to the screener or its rules. Each was scored once before any tuning on it. The second is the headline result because it tested the screener after the first round of improvements.

| First run | Messages | Personal data detected | Ordinary messages wrongly rejected |
|---|---|---|---|
| Set 1 | 370 | 174 / 210 (82.9%) | 2 / 160 (1.3%) |
| **Set 2** | 400 | **163 / 200 (81.5%, 95% interval 75.5–86.3%)** | **5 / 200 (2.5%, 95% interval 1.1–5.7%)** |

Set 2 in detail:

| Group | Detected | | Category (10 messages each) | Detected |
|---|---|---|---|---|
| Plain | 120 / 132 | | Phone, Aadhaar, driving licence | 10 |
| Disguised | 43 / 68 | | Email, PAN, password, bank, card, biometric, API key | 9 |
| English | 78 / 102 | | Passport, OTP, boarding pass, address | 8 |
| Hindi | 41 / 43 | | Booking reference, UPI, name | 7 |
| Hinglish | 44 / 55 | | Date of birth | 6 |
| | | | Split over messages (20) | 11 |

Both sets were then used for improvements. The final version detects 207/210 and 184/200 with no false positives on either, but these are **development results, not independent accuracy**. A new measurement needs a new set. The sets were written by an AI model, so real passenger wording may differ.

Also checked on the final version:
- 1,917 texts from the project's existing question sets: 3 rejected, all containing a synthetic Aadhaar number.
- Browser and backend agree on all 2,888 texts compared.

### Accuracy after the VAPT remediation (set 3)

The 37 misses from set 2 were studied by type of mistake, not by copying their text. A separate 600-message development set was written to tune against, and a fresh 720-message set (set 3) was written and sealed (SHA-256 recorded) before tuning started. Set 3 was opened once, on 2026-12-22, for the result below. It is used up, so a new measurement needs a new set.

| Set 3, first run (720) | Detected | 95% interval | Target | Commit ff6020a on the same set |
|---|---|---|---|---|
| All messages with personal data (510) | **491 (96.3%)** | 94.3–97.6% | ≥ 95% | 453 (88.8%) |
| Plainly formatted identifiers (240) | **238 (99.2%)** | 97.0–99.8% | ≥ 98% | 230 (95.8%) |
| Disguised identifiers (150) | **141 (94.0%)** | 89.0–96.8% | ≥ 90% | 126 (84.0%) |
| In context, no identifier format (80) | 72 (90.0%) | 81.5–94.8% | – | 62 (77.5%) |
| Split over several messages (40) | 40 (100%) | 91.2–100% | – | 35 (87.5%) |
| Ordinary messages wrongly rejected (210) | **6 (2.9%)** | 1.3–6.1% | < 3% | 6 (2.9%) |

By language: English 97.4%, Hindi 94.5%, Hinglish 96.1% detected. False positives: English 4.2%, Hinglish 3.2%, Hindi 0%. The priority identifiers (phone, Aadhaar and Virtual ID, passport, PAN, driving licence, OTP, PNR, email, bank account, IFSC, card and UPI) were detected 99.1% of the time when typed plainly and 94.4% when disguised. Median screening time is 0.48 ms per message (p95 0.93 ms).

All four numeric targets were met on this run. The false-positive result is only just below 3%, and its interval reaches 6.1%. Four of the six false positives are a masked "last four digits" mention. The current policy rejects these deliberately: the earlier test set expects them to be blocked, so that expectation was not changed. Without them, 2 of 206 ordinary messages (1.0%) were rejected. Whether a masked last-4 mention should be allowed is an owner decision. The 19 misses fall into four groups:
- 9 disguised identifiers: 2 IFSC, 2 passport, and one each of phone, driving licence, PAN, voter ID and card.
- 4 names given without identifying wording.
- 4 contextual details: PIN, boarding pass, address and date of birth.
- 2 plainly written PNRs.

**Zero leakage when detected.** This was tested in the API and the browser for all three providers: a detected message returns HTTP 422 without repeating the value. No provider request is made. Nothing is written to the database, cache, conversation memory or browser history. The log records category names only. A crash inside the screener rejects the request (HTTP 500) with the same guarantees (`tests/unit/test_vapt_regressions.py`).

**What changed.** The screener is still deterministic rules (no model). It adds a list of common Indian given and family names, with public-figure and place exclusions, used only near identifying wording or in name form. It also handles mixed spoken and written digits, `#at#`/`#dot#` emails, labelled DL parts, IFSC, OTP wording in Hindi and Hinglish, digit runs continued over messages, and PIN versus postal-code wording. Answer screening no longer joins numbers across long answers. Two inherited patterns could take seconds on hostile text (ReDoS). They were bounded, and a timing test covers them.

**Checksums.** Luhn (cards) and Verhoeff (Aadhaar) are used to *classify* a number, not to accept it. On the development set, requiring a valid Verhoeff check would have missed 4 of 24 plainly typed Aadhaar values (17%), and a mistyped number is still personal data. A fail-closed screener therefore rejects identifier-shaped values whatever their checksum.

**Regression checks.** These are not accuracy results, because the sets were used before. Sets 1 and 2 now detect 207/210 and 193/200 with no false positives. Across 1,488 ordinary questions from the project's question sets, 4 were rejected (0.27%), and 3 of those contain a synthetic Aadhaar number. Browser and backend decide identically on 3,059 texts.

### Alternatives considered

| On set 2 | Detected | False positives | Time per message | Installed size |
|---|---|---|---|---|
| Previous redactor | 21% | 1.5% | – | – |
| Microsoft Presidio with its Indian recognisers and small English model | 47% | 25% | 6.4 ms | about 300 MB |
| Presidio without person names | 25% | 3% | 6.4 ms | about 300 MB |
| **New screener, first run** | **81.5%** | **2.5%** | **0.15 ms** | **32 KB of rules** |

Presidio was not adopted. The first three rows checked only the last message, so the 20 split identifiers count against them. Presidio was used without custom rules, so a tuned setup could do better. It was not measured again during the VAPT: the rule screener now meets the targets, with 0.5 ms per message and no model to install, so Presidio would add about 300 MB and roughly ten times the latency without a measured gain.

### Application tests

| Check | Result |
|---|---|
| Backend suite | 1,547 pass, 7 fail |
| Privacy tests on local PostgreSQL | Pass, plus 47 existing analytics and admin login tests |
| 17 sensitive messages × 3 providers × 2 languages | No trace in any provider request, database table, conversation memory, log or response |
| Browser tests, desktop and mobile | 33 of 37 pass, including all privacy checks |
| Offline evaluation of 828 answers with mocked providers, compared with `main` | Same result in every case, except that the 9 personal-data questions are now rejected as intended |
| Lint, type check and production build | Pass |

- **The 7 failing backend tests also fail on `main`.** They concern video recommendations and official-source records.
- **The 4 failing browser checks concern video and channel links.** They match the video failures in the backend tests on `main`. The browser script itself was not run on `main`.
- **No live AI calls were made.** All providers were mocked, and only synthetic data was used.

## 6. Limitations

**Personal data that can be missed**
- Values described in words, for example a date of birth written out in full or letters of an identifier spelled in Hindi.
- Reversed identifiers, or instructions on how to reassemble one.
- Names without context, unusual name formats and first names alone.
- Partial identifiers. The first piece of a split identifier can be accepted before the second arrives. Direct callers who send no history are checked only against turns the server answered.
- Free-text descriptions that identify a person without any identifier.
- Languages other than English, Hindi and Hinglish.

**Ordinary messages that can be rejected**
- A bare number of four or more digits, because it may be a one-time code.
- Company phone numbers, if the message does not say that they are a helpline.
- Capitalised words after "passenger" or "my friend" that are not names.

**Guardrails:** pattern matching stops common attacks, not every wording. Grounding, citation checks and answer screening remain the second line of defence.

**Old browsers** that lack a required regular-expression feature skip the browser check. The backend check still applies, but the message then travels to the server before it is rejected.

## 7. Latency and resources

| Measure | Result |
|---|---|
| Typical message, backend | 0.15 ms (95th percentile 0.33 ms) |
| Hostile 1,000-character message | At most 13 ms |
| Hostile 8,000-character answer | At most 45 ms |
| Full request with the largest history | 56 ms |
| Memory | About 2 MB |
| Browser | 0.15 ms per message; rules add about 10 KB compressed |

Several early patterns needed seconds on hostile input. They were corrected, and a test guards against this. Response times in the offline evaluation did not increase.

## 8. Remaining risks and stored data

**Existing data.** Local files and databases were scanned without displaying matches. No passenger data was identified. The matches reviewed were synthetic test values, published contacts, placeholder administrator addresses, hashes and dates. The local development database contains no conversation, analytics or administrator rows. **Nothing was deleted.**

Production was not accessed. Recommended after approval:

1. Count matches by category in production tables and exported logs, without displaying values.
2. Review with the data owner, then delete or shorten retention in the primary data and backups.
3. Check platform log retention on Vercel and Railway.

| Risk | Recommendation |
|---|---|
| Undetected personal data reaches a provider | Agree zero or minimal retention with each provider (section 9) |
| Analytics rows have no retention limit | Implemented: `ANALYTICS_RETENTION_MONTHS` (proposed 13), off until the owner approves (`ANALYTICS_RETENTION_ENABLED=true`). Preview with `python -m app.cli analytics-retention --dry-run`. It deletes conversations, events, feedback, usage rows, gap counters and ended admin sessions older than the period, in the API's hourly sweep. |
| Platform logs may contain IP addresses | Set the shortest practical retention |
| Shared devices keep 7 days of history | Keep the notice and the clear button |
| The AI call limit is per process | Also set spending limits with each provider |
| Scraped sources can contain contacts of individuals | Reviewers must check this before publishing a record |

## 9. External provider data retention

Taken from public pages in December 2026. This is not legal advice. **Confirm each point in writing before launch.**

| Provider | Published position | Required action |
|---|---|---|
| **Sarvam AI** (default) | The pages disagree: one says 30 days after last access by default, another says data is kept indefinitely until an owner sets a period. Zero retention is supported for model APIs and applies from the time it is set. Statements on training and data location also differ. | **Set zero retention** in Settings → Workspace → Data policy. Get training opt-out and data location in writing. |
| **Anthropic** | API inputs and outputs are deleted within 30 days, with exceptions for legal and policy enforcement (flagged content up to 2 years). Not used for training without permission. Zero retention needs an agreement. | Request a zero-retention agreement that covers the model in use. Confirm the processing location. |
| **Novita AI** | The trust page says content is not kept longer than needed to produce the answer, metadata is kept for 6 months, and there is no training by default. The full legal terms could not be read. | Get retention, training and location terms in writing. Until then, consider not offering this provider to passengers. |

Sources: Anthropic privacy centre and API data-retention documentation; Sarvam privacy policy, data-retention documentation and trust centre; `trust.novita.ai/faq`.

## 10. Deployment notes

Nothing was deployed. When approved:

1. Deploy the **backend first**, then the frontend. The existing frontend shows a rejection as a failed message until it is updated. The new frontend also works with the old backend, but without the authoritative check.
2. No database migration is needed. The `pii_detected` column stays and is always false for new rows.
3. Set `AI_CALLS_PER_HOUR` to suit expected traffic.
4. API change: `pii_redacted` and `redacted_message` were removed from the chat response, and HTTP 422 `personal_data_detected` was added.
5. To change a rule, edit both rule files identically, then run `tests/unit/test_privacy.py`.
6. Since the VAPT, **production refuses to start without `PROXY_SHARED_SECRET`** (the current Vercel and Railway setup already has it), and `scripts/start.sh` runs uvicorn with `--no-proxy-headers`. See `docs/VAPT_REPORT.md` (VAPT-01).
