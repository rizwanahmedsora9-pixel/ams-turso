---
title: Risk Register
doc_version: 1.0.2
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: new/changed risk
---

# 22 · Risk Register

Likelihood/Impact: L/M/H. Owner `UNVERIFIED` (assume repo maintainer).

| ID | Risk | L | I | Mitigation (existing) | Residual / action | Evidence |
|----|------|---|---|----------------------|-------------------|----------|
| R-001 | Single-host data loss (PA disk) — backups are email attachments only | M | H | daily backup, keep 3, restore drill | `UNVERIFIED` offsite copy; add second destination | `daily_backup.py`, `DEPLOY_PA.md` |
| R-002 | SQLite lock contention →500s on writes | M | M | busy-retry, 15 s timeout, single worker rule | monitor error log | `db_busy.py`, `PATCH-DB-LOCKED-FIX.md` |
| R-003 | Default admin creds unchanged in prod | M | H | login throttle | force rotate (BL-004) | SEC-001 |
| R-004 | Booking FIFO mismatch: display rate ≠ saved allocation | H | M | plan doc warns; tests for aggregates | ship BL-001 or fix display | plan doc §2 |
| R-005 | No CI — regressions ship unnoticed | H | M | manual suite + audit probes | BL-003 | 15 §1 |
| R-006 | 2 red tests normalize "suite not green" | H | L | fixture documented | BL-002 | 14 §2 |
| R-007 | Money stored in float columns alongside minor ints — rounding drift | M | M | `*_minor` ints pattern, Decimal in services | audit remaining float-only paths | `models/*` |
| R-008 | Free-tier outage / PA limits block counter sales | M | H | local test install path (`LOCAL_RUN.md`) | document manual fallback runbook | `DEPLOY_PA.md` |
| R-009 | God-modules (`profit_loss.py` 3850 l) break under parallel edits | H | M | services layer exists | incremental extraction (BL-…/18) | wc -l |
| R-010 | Public QR token leak ⇒ ledger visibility | L | M | signed tokens, hash+salt at rest | token rotation story `UNVERIFIED` | `_client_ledger_qr.py` |
| R-011 | Wipe routes abused by privileged account | L | H | admin-only, preview, registry guards | audit_log review | `full_wipe.py` |
| R-012 | Stale vendored JS (Bootstrap 5.3.0) with unpatched CVEs | M | L | static, no runtime exposure beyond XSS surface | periodic vendor refresh | `static/vendor/` |
| R-013 | P&L reads *current* booking rates ⇒ historical reports change when rates edit | H | M | BR-006 rate-lock planned (unenforced) | enforce (BL-001) | plan doc §3.4 |
| R-014 | Two doc systems (`SDLC/` vs this folder) drift | M | M | both living-ruled | decide retirement (L-012) | README §relationship |
| R-015 | Single developer bus-factor | M | H | extensive root docs + this system | onboarding (17) | repo shape |
| R-016 | Business text (party names, amounts, notes) sits at a third party (Turso) while entries wait; a leaked token gives read/write on the inbox | L | M | token only in env / WSGI file, never logged or printed (tested), https enforced, `created_by` set by the server | decide cleanup of `posted` rows and a token-rotation routine (build steps 4/6) | ADR-0007, `config.py`, SEC-011 |
| R-017 | ERP and Turso inbox disagree after a crash between "posted in ERP" and "marked posted in Turso" -> duplicate posting | M | M | planned: phone tag stored in the promise's own event row in the same commit, plus Turso `status` / `posted_ref` | implement and test in build step 4 | ADR-0007 |
| R-018 | Turso, its plan limits, or the PythonAnywhere proxy block syncing | M | L | entries stay queued on the phone and retry; plain-words errors; `tools/turso_check.py` | measure plan limits; runbook in build step 6 | `db.py` |
| R-019 | Turso client verified only against a fake server (no live run yet) | M | M | fake rejects malformed requests; client follows the published HTTP v2 protocol | owner runs `tools/turso_check.py` on PythonAnywhere before step 4 | KI-017 |
| R-020 | The Turso token is shown on a screen or pasted into a chat by mistake (it happened once, 2026-12-22) | M | M | the check asks for it in a hidden prompt; no command line ever contains a secret; a leaked token can be replaced (new database while empty) | add a token-rotation routine before real business data is stored (build step 6) | SEC-012 |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | 15 risks registered from study | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added R-016..R-019 (Turso data exposure, two-store drift, outage, unverified live client) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Added R-020 (token shown or pasted by mistake) | AI agent (Arena) | CHG-0020 |
