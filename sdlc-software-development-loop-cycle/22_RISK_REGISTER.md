---
title: Risk Register
doc_version: 1.0.6
last_updated: 2026-12-23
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
| R-017 | ERP and Turso inbox disagree after a crash between "posted in ERP" and "marked posted in Turso" -> duplicate posting | L | M | **implemented and tested (step 4):** the device's id is stored in the promise's own `CREATED` history row in the same commit and looked up first; a busy-lock error makes the ERP re-run the request safely; Turso `status` / `posted_ref`; a verdict is written once | confirm on live Turso in build step 6 | ADR-0008, `posting.py`, `handlers/payment_promise.py` |
| R-018 | Turso, its plan limits, or the PythonAnywhere proxy block syncing | M | L | entries stay queued on the device and retry; plain-words errors; `tools/turso_check.py` | measure plan limits; runbook in build step 6 | `db.py` |
| R-019 | Turso client and step-4 commands verified mostly against a fake server | L | M | the owner's live check passed 2026-12-22 (connection, token, table creation, write and read-back); the fake rejects malformed requests; the step-4 upsert and a request of about 55 statements are proven only on SQLite and the fake; step 5 of `tools/turso_check.py` tries them live (owner to run) | the owner runs the check; then the live flow test in build step 6 | KI-021 |
| R-020 | The Turso token is shown on a screen or pasted into a chat by mistake (it happened once, 2026-12-22) | M | M | the check asks for it in a hidden prompt; no command line ever contains a secret; a leaked token can be replaced (new database while empty) | add a token-rotation routine before real business data is stored (build step 6) | SEC-012 |
| R-021 | One offline entry whose ERP step keeps failing is retried on every sync and fills the log; the device keeps showing it as "received" | L | L | it stays `pending` and visible; other entries are not affected; every failure is logged with the entry id | retry cap and an admin view (BL-021) | KI-020 |
| R-022 | The first real copy into Turso has not been run (the tool is proven on a stand-in only): the hosted Turso may check links between tables, limit request sizes or answer slower than expected | M | M | the tool rehearses its exact commands on test tables before copying and stops in plain words; groups are small (up to 100 rows / 200 KB); the link check is switched off per request; safe to re-run; refuses a used database | the owner runs `--dry-run`, then the real copy on a new empty database; a FAIL names the step and the fix is in the tool | KI-023 |
| R-023 | An entry typed on a device is late, or lost, because that device does not get a signal while the app is open, or its browser storage is cleared: iPhone/iPad Safari cannot send in the background; a page kept only as a Safari tab loses its stored data after about 7 days of not being opened; clearing site data or removing the installed app deletes unsent entries | M | M | the badge always shows `Offline (Queued: N)`; entries are sent when the app opens, when it becomes visible, when the browser comes online, after each save and on Sync Now; the app asks the browser to keep its storage; the step-6 checklist tells staff to install the app (Share > Add to Home Screen on iPhone/iPad), to open it once they have a signal and to look at the badge | staff open the app after coming back into signal; the owner sees waiting entries as `pending`/`posted` rows in Turso | KI-025, SEC-015 |
| R-024 | Going live on PythonAnywhere depends on facts nobody could check from outside: where the WSGI file and the live folder are, whether the live folder is a git clone of this project, and whether `requests` is installed in the live virtualenv. A failed add-on import is only written to the error log, so the add-on would silently be missing | M | M | `tools/pa_where.py` looks at all of it and prints the exact commands; the checklist ends each part with something to see (`/offline` shows the hub; the six-step check says PASS); the table "If something is wrong" names the error-log line; `tests/test_offline_sync_module.py` catches a broken import before release | the owner sends the `pa_where` screen; nothing is changed until it is read | KI-019, KI-027 |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | 15 risks registered from study | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added R-016..R-019 (Turso data exposure, two-store drift, outage, unverified live client) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Added R-020 (token shown or pasted by mistake) | AI agent (Arena) | CHG-0020 |
| 2026-12-22 | R-017 mitigated, R-019 updated after the live check, added R-021 | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added R-022 (first real copy into Turso not yet run) | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | Added R-023 (entries wait on devices that stay offline or lose their browser storage) | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Added R-024 (going live depends on facts that could not be checked from outside) | AI agent (Arena) | CHG-0024 |
