# Digi Yatra security remediation report

**Date:** 3 December 2026

**Application fix:** `4b841734a497861295701cbe3e1f4b069b28cae6`

## DY-SEC-01 — Curated-video trust check used URL shape

**Low · CWE-20 · Frontend source cards and restored history · Fixed and deployed**

The shared source renderer previously accepted any well-formed YouTube watch URL labelled as a curated video in a source object. Live cards are selected from the backend's curated catalogue. Browser history is separately writable and restores source objects into the same renderer. Source inspection confirmed that the browser checked shape only. This could cause the product to attribute a non-catalogue video to the Foundation if stored history were modified. There was no evidence of a remote write path or script execution. CVSS was omitted because the assessed condition concerns trust presentation in locally writable data.

The renderer now requires exact membership in the eight-video catalogue on both live and restored paths. Existing video card presentation and safe outbound attributes remain. Five local assertions verified catalogue parity, acceptance of the eight links, and handling of missing and non-video values. Desktop and mobile checks verified restored cards and outbound controls. The browser allowlist is an explicit mirror. Future catalogue changes must update both lists and repeat the parity check.

## DY-SEC-02 — Application database role has excessive privileges

**Medium · CWE-250 · Railway PostgreSQL runtime role · Open**

A read-only query verified the database privileges are higher than the backend requires for serving. Database access is private and TLS was active. If the application runtime or its database identity were otherwise compromised, these privileges would expand the set of data and administrative actions available. This is a confirmed blast-radius weakness. No independent remote compromise path was demonstrated, so a standalone CVSS attack vector was omitted.

Before launch, split serving, synchronization, and schema migration responsibilities into narrowly scoped database roles. Verify permissions and backup/restore in isolation, then update the production service credentials under a separately approved database change. No privileges or credentials were changed during this review.

## DY-SEC-03 — Default branch lacked reported branch protection

**Low · CWE-693 · GitHub release controls · Open**

Authenticated read-only inspection reported the default branch as unprotected and returned zero active rules for that branch. Account and organization controls outside those results remain unverified. If an account with write access is compromised, a restricted review and merge workflow can reduce the chance that unexpected code reaches the release branch. Production deploys used explicit project CLI commands. This is an operational control weakness without a standalone CVSS vector.

Enforce reviewed changes and required checks through branch protection or an equivalent ruleset. Confirm the result with repository administrators. No GitHub security setting was changed.

## Retest and change control

- 78 targeted backend tests passed. They covered authentication, privacy, curated video routing across providers, statistical presentation, publication boundaries and synchronization behaviour. Mocked and deterministic tests made no paid provider calls.
- Frontend lint, type checking and production build passed. Exact catalogue assertions and 10 local browser assertions passed. The first production browser run timed out waiting for restored text. A fresh run passed all 10 desktop and mobile assertions.
- The frontend-only change went to the existing Vercel project as `dpl_6RCik9bJsSnoMuPLu9xyV641ANpc`. The Railway API, sync job, PostgreSQL, knowledge and billing required no deployment changes.
- The checks used source evidence and benign fixtures. There was no exploit reproduction, intrusive validation, credential rotation, knowledge approval or production data restore.
- Roll back the frontend through the previous known-ready Vercel deployment if needed. The feature requires no database migration or cross-service rollback. Keep the backend's documented 0008 procedure for backend rollback.

The [assessment report](FINAL_SECURITY_ASSESSMENT.md) records production status, scope limitations and launch requirements. Private evidence is excluded from the repository.
