# Digi Yatra POC final internal security assessment

**Date:** 3 December 2026

**Assessed baseline:** `4be2276a4fde8bc9b1a7fd077275c83add651b67`

**Remediated application revision:** `4b841734a497861295701cbe3e1f4b069b28cae6`

## Executive summary

The POC is suitable for a supervised client demonstration with synthetic passenger inputs. The assessment identified one Medium and two Low control weaknesses. The curated-video trust check was corrected and deployed. The database privilege scope and the observed lack of default-branch protection remain open. No Critical or High finding was confirmed in the reviewed scope. Independent passenger-answer acceptance and Foundation content-owner sign-off remain launch requirements. This is an internal technical assessment with limited assurance and no formal CERT-In certification.

## Scope and methodology

The assessment covered the Next.js application and Vercel proxy, FastAPI and its three inference clients, Railway PostgreSQL, the scheduled knowledge job, the private corpus and versioned LanceDB index, and the structured statistics route. The previous [internal assessment](SECURITY_AUDIT_REPORT.md) supplies historical evidence and stays separate from this retest. The current work used source tracing, targeted automated checks with synthetic data and mocked inference, benign browser checks, read-only production inspection, and advisory and historical-secret scans. The local Git-ignored evidence holds the classified endpoint inventory, scanner receipts, and runtime observations.

The recorded test total is 103 passing assertions and test cases across the backend, catalogue and desktop/mobile browser checks. Dependency scans, build checks, and HTTP and configuration observations were tracked separately.

The review mapped the controls to application verification, API authorization and consumption, LLM disclosure and output handling, and audit evidence guidance. [OWASP ASVS 5.0](https://asvs.owasp.org/), [OWASP API Security Top 10](https://api-security.owasp.org/), [OWASP GenAI Security Project](https://genai.owasp.org/llm-top-10/), [CERT-In Comprehensive Cyber Security Audit Policy Guidelines](https://www.cert-in.org.in/PDF/Comprehensive_Cyber_Security_Audit_Policy_Guidelines.pdf).

## Evidence by control

| Area | Evidence and limits |
| --- | --- |
| API and access control | Eight backend routes inventoried. Health and rate-limited chat are public. Feedback and forgetting are bound to the browser context. Backend authorization gates session and analytics. Unauthenticated admin API returned 401 and the protected UI redirected to sign-in. The backend validates typed requests, provider selections, and body limits. The edge HMAC authenticates forwarded client identity for throttling. Platform trust and abuse resilience were reviewed in source without bypass or load testing. |
| Admin authentication | Local tests covered Argon2id storage, cookie handling, session expiry, password reset revocation, and unauthenticated denial. Read-only production inspection confirmed Argon2id hashes and valid production settings. Session and analytics controls were reviewed. Authenticated production admin login and analytics access were outside this pass. |
| Privacy | A visitor's question reaches FastAPI and recognized identifiers are redacted before inference. Eligible requests send redacted text, selected context, and bounded history to the chosen provider. Tests checked redaction, feedback without text, and application-log hygiene. Analytics persist event metadata and feedback, and browser-local history is capped and pruned after seven days on use. Backend conversational context is short lived. Local redaction is pattern-based and can miss names, arbitrary booking references, images transcribed as text, or unusual identifier formats. Browser deletion does not erase aggregate analytics or data already handled by external processors. Provider retention, platform access logs, organizational deletion and POC-specific privacy disclosures need launch review. |
| AI and RAG | The shared contract uses no model tools or model-authorized knowledge operations. Mocked and deterministic checks covered grounded responses, source citations, privacy and provider-independent statistical routing. The active publication contained 7 approved official documents and 134 verified observations. The running index had 183 chunks, including all 176 approved base chunks. Production identity checks covered private retrieval hashes and publication membership. Review/publication, scheduling and no request-time network ingestion were checked with fixtures. Trial expiry remained 31 December 2026. Live model attacks and newly constructed malicious corpus tests were outside this assessment. |
| Collection and document handling | Source and redirect allowlists, public address resolution and peer checks, robots rules, content bounds, conditional requests, retries, extraction limits and job leases were traced. Synthetic fixture tests verified due scheduling, durable partial outcomes and explicit publication. DNS lookup and connection are separate, and peer checking occurs after connection. Encoded download bounds and the PDF worker's OS isolation deserve additional assurance before an official launch. No server-side request-forgery reproduction or source probing was performed. |
| Browser and outbound links | Assistant Markdown uses a restricted element set and URL schemes, with raw HTML disabled and no remote image or iframe rendering path. CSP, HSTS and click-through attributes were checked. The CSP permits inline script and style. The Foundation-card renderer now requires the exact curated URLs. Browser fixtures verified a restored card, emphasis, ordered lists, expiry pruning and the absence of YouTube fetches. |
| Infrastructure and cost | The API process runs as a non-root user. PostgreSQL uses a private Railway host and TLS. The runtime principal has excessive privileges. The sync service configuration had no AI-provider or YouTube API key names. The weekly cron remains `30 21 * * 6` and refresh intervals remain 7 or 14 days. YouTube collection, oEmbed and automatic publication remain disabled. Rate limits, token caps, provider timeouts and retries bound individual work. The Railway budget is separate from provider billing. Distributed usage, aggregate vendor caps and cloud IAM were not validated. |
| Dependencies and release | The npm production audit and pip-audit on 44 pinned Python dependencies returned zero advisories. Bandit produced 12 Low review items and zero Medium or High. The Low matches were reviewed as invariants, a pattern literal, or the fixed-argument PDF subprocess. Gitleaks scanned 69 reachable commits and found five synthetic fixture matches, with no confirmed credential exposure. Private artifact paths were excluded from tracked history and key paths were ignored. The deployed OS image and full provenance chain remain unverified. |

## Findings and remaining validation

| Severity | Confirmed | Remediated | Open |
| --- | ---: | ---: | ---: |
| Critical | 0 | 0 | 0 |
| High | 0 | 0 | 0 |
| Medium | 1 | 0 | 1 |
| Low | 2 | 1 | 1 |
| Informational | 0 | 0 | 0 |

The [remediation report](SECURITY_REMEDIATION_REPORT.md) records finding IDs, evidence, impact and retests. Coverage excludes exploit reproduction, intrusion testing, production load testing, live model adversarial evaluation, verification of provider retention, a cloud IAM audit and a full deployed OS scan. Docker Scout was available but required separate authentication for the attempted public base-image scan. Source review of SQL, renderers, filesystem paths, network handling and parser boundaries does not establish exploit resistance.

## Backup, incident response and launch

The accepted PostgreSQL logical backup was rechecked by SHA-256 and by reading its archive catalogue in a network-isolated Docker container. Its prior isolated restore was recorded. That snapshot predates expanded-knowledge publication and has an earlier data recovery point. Take a fresh verified backup before database privilege or schema changes. Retain the documented [migration 0008 rollback procedure](FINAL_DEPLOYMENT_READINESS.md) and plan recovery around the currently published state. An older image's rollback status is not evidence that its image remains retrievable.

Before official passenger-facing launch, separate runtime, synchronization and migration database privileges. Require reviewed release changes and protected GitHub deployment access. Verify provider retention and configure separate spending alerts or caps where supported. Confirm PII-handling disclosures, backup/recovery objectives, evidence preservation, and independent passenger-answer acceptance. Assign an organizational incident owner and confirm applicable requirements for qualifying incident reporting within six hours and rolling 180-day log retention in India. Logs should be useful for incident investigation while protecting passenger information. [CERT-In Directions under section 70B](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf).

## Production release

| Component | Final observed status |
| --- | --- |
| Vercel frontend | Ready, `dpl_6RCik9bJsSnoMuPLu9xyV641ANpc` |
| Railway backend | Healthy, `855f9ffb-1df0-447d-b676-10b9923cebed`, unchanged by this assessment |
| Railway knowledge-sync | Existing successful deploy `d000c676-26b4-4642-8abf-3c0f634576f2` and current cron verified |
| PostgreSQL | Revision `0008_evidence_tiers`, 134 published observations, unchanged by this assessment |
| LanceDB | 183 document chunks, including 176 base chunks and 7 supplemental chunks |
| Spending | Railway current usage $2.40 at inspection, with $5 alert and $10 hard limit. Additional billed AI testing, $0 and ₹0 |
