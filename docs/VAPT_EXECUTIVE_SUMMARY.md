# VAPT Executive Summary: Digi Yatra AI Chatbot (POC)

Date: 2026-12-22 · Scope: the code on branch `feature/privacy-guardrails`, tested on an isolated local copy with synthetic data · Technical report: [`VAPT_REPORT.md`](VAPT_REPORT.md) · Status of each finding: [`SECURITY_REMEDIATION_TRACKER.md`](SECURITY_REMEDIATION_TRACKER.md)

This is an internal security assessment. It is **not a CERT-In audit or certification**.

## Bottom line

- **No Critical or High security issue remains open.** One High issue was found and fixed. Visitors could disguise their network address to get around the chatbot's usage limits and the protection against password guessing on the admin login. This mattered most for the planned move to self-hosting on Hostinger.
- **Personal-data screening now meets every accuracy target set by management** on a fresh test set that was not used for tuning:

  | Target | Result |
  |---|---|
  | Overall detection ≥ 95% | 96.3% |
  | Plainly typed identifiers ≥ 98% | 99.2% |
  | Disguised identifiers ≥ 90% | 94.0% |
  | Ordinary questions wrongly blocked < 3% | 2.9% |

  The previous version reached 81.5% overall and 63% on disguised identifiers in an earlier test, and 88.8% on this new set. When personal data is detected, the message goes nowhere: not to an AI provider, not into storage, logs or caches. These are engineering results on AI-written test messages, not a guarantee: about 1 in 27 messages with personal data is still missed. The "please don't share personal details" notices remain necessary.
- **Recommendation:**
  - **Go**, with conditions, for a supervised, limited pilot on Hostinger once the self-hosting settings in the technical report (section 8) are in place.
  - **Not yet** for an open public launch. The open owner and organisational items are listed below.

## Findings

| Severity | Found | Fixed | Still open |
|---|---|---|---|
| Critical | 0 | 0 | 0 |
| High | 1 | 1 | 0 |
| Medium | 4 | 4 | 0 in the application. The existing production database still uses an over-privileged account. |
| Low | 6 | 4 | 2: browser script policy, and repository protection |
| Informational | 8 | 2 | 6: accepted, or decisions listed below |

**What was fixed:**
- **Usage-limit bypass (High).** Usage limits and login protection now trust only addresses vouched for by the site's own proxy.
- **Password guessing.** Guessing against one admin account is now limited, however many addresses it comes from.
- **Database privileges.** A least-privilege database design is ready for self-hosting and tested: the chatbot can no longer change the database structure or admin accounts.
- **Slow-text weakness.** A weakness that let crafted text slow the privacy check down was removed before it was ever deployed.
- **Smaller issues.** An admin-page redirect, an error-handling flaw, and outdated developer tools.
- **Analytics retention.** Automatic deletion of old analytics is built. The proposed period is 13 months, and it stays off until approved.

**AI-specific testing** covered all three AI providers with simulated hostile behaviour:
- attempts to override the chatbot's instructions;
- attempts to extract its hidden instructions or keys;
- harmful links;
- invented airports or policies;
- requests for private documents;
- leaks between users;
- excessive use.

All were contained by the application's own controls. These tests used **simulated** AI responses. **Testing against the real, billed AI models has not been done** and needs approval and a budget cap.

## Decisions and actions needed

| # | Owner | Action | Needed before |
|---|---|---|---|
| 1 | Organisation | Obtain written terms from Sarvam, Anthropic and Novita on how long they keep questions, training use and data location, and turn on zero retention where offered. **Do not assume zero retention is enabled.** | Public launch |
| 2 | Owner | Protect the main code branch: require review and checks before changes (the repository is public). | Public launch |
| 3 | Owner and DBA | Move the existing production database to the new limited accounts, under an approved change with a fresh backup. | Public launch |
| 4 | Owner | Approve the 13-month analytics retention period, or choose another. | Enabling it |
| 5 | Owner | Decide whether messages quoting only the last four digits of a card or Aadhaar number should still be blocked. Today they are blocked, which accounts for most wrongly blocked questions. | Any time |
| 6 | Owner | Decide whether to tighten the browser script policy. This requires every page to be generated per visit, at some performance cost. | Public launch |
| 7 | Owner | Approve a budget-capped test against the real AI models. | Public launch |
| 8 | Operations | Self-hosting controls (technical report, section 8): proxy settings, limited database accounts, non-root services, firewall, 180-day security logs, time synchronisation, and an incident owner able to report to CERT-In within 6 hours. | Pilot |
| 9 | Content owner | Pending sign-off of the original source documents (from earlier reports). | Public launch |

The branch is committed and pushed for review only. **Nothing was deployed**, and no live system, billing setting or production database was changed.
