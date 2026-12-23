---
title: Known Issues and Tech Debt
doc_version: 1.0.11
last_updated: 2026-12-23
owner: UNVERIFIED
status: living
update_triggers: bug/debt found or resolved
---

# Known Issues & Tech Debt

Append-only. When resolved, move the row to §Resolved (keep the ID; never delete).

## Open

| ID | Sev | Issue | Evidence | Suggested fix |
|----|-----|-------|----------|---------------|
| KI-001 | MED | 2 tests fail: missing fixture `OLD DATABASES …/AMS_FULL_20261116-044312.amsdb` (the provided 2026-12-16 snapshot is a different fixture) | suite runs 2026-12-10 and 2026-12-16 | restore fixture or re-point tests (BL-002) |
| KI-002 | MED | Booking FIFO exact-rate display not wired; status API picks latest rate w/o deterministic tie-break | `BOOKING_FIFO…PLAN.md` §2 | ship plan phases |
| KI-003 | LOW | `app/services/wipe.py:364` TODO — further ledger consistency fixes | code comment | extend wipe rebuild registry |
| KI-004 | MED | God-modules: `profit_loss.py` 3850 l, `cash.py` blueprint 1969 l, `_client_financial_ledger.py` 1480 l, `constants.py` 635 l | `wc -l` | incremental extraction (refactor safely, P3) |
| KI-005 | MED | `user.password_plain` column retained; purged only opportunistically | `models/core.py:57`, `schema.py:878` | backfill purge + drop |
| KI-006 | LOW | `tests/run_all.py` + `tests/README.md` referenced by `LOCAL_RUN.md` but absent | file listing | restore or fix docs |
| KI-007 | LOW | `tools/urlmap.py` hardcodes `/home/user/AMS` sys.path | `tools/_urlmap.py:2` | make path-relative |
| KI-008 | LOW | 7 skipped tests — reasons not documented in suite output | run log | annotate skip markers |
| KI-009 | MED | No CI; suite must be run by hand | no `.github/` | BL-003 |
| KI-010 | LOW | `module_template` example pack ships enabled=False but still in tree (confusing) | `module_template.py` | move to `docs/examples/` |
| KI-011 | MED | Root has 40+ working docs (FIXES/PLAN/AUDIT) with no index; discovery burden | repo listing | index in 21_ROADMAP or root README |
| KI-012 | LOW | Google OAuth columns unused | `models/core.py:119–124` | confirm intent (Open Q2) |
| KI-018 | LOW | The five packages added to `requirements-lock.txt` for `requests` were verified on Python 3.11 only (offline-sync tests and the full suite pass with them; the file header says Python 3.13; the owner's PythonAnywhere console `python3` is 3.10.12, where `flask` 3.1.3 and `requests` 2.34.2 installed fine and a static scan (vermin) finds nothing newer than Python 3.7 in the whole add-on and in `tools/turso_check.py`, `turso_import.py`, `turso_peek.py` and `pa_where.py`; none of them has run on 3.10 itself, but the lock file itself was not tested on 3.10) | `requirements-lock.txt` | re-verify on the 3.13 runtime next time the lock is regenerated |
| KI-019 | LOW | `DEPLOY_PA.md` assumes the app lives in `~/ams` with its virtualenv in `~/ams/venv`; on the owner's PythonAnywhere account `~/ams/venv/bin/activate` does not exist (the real folder, virtualenv and WSGI file are not known yet; `tools/pa_where.py` finds them and the go-live checklist in `SDLC/09` is written around it, so the owner's first run settles this) | `DEPLOY_PA.md`, build step 6 | the owner runs `python3 tools/pa_where.py` (checklist part A) and sends the screen; then rewrite `DEPLOY_PA.md` with the real paths (a core file: needs the owner's OK) |
| KI-020 | LOW | An offline entry whose ERP step keeps failing (for example bad data the checks did not foresee) stays `pending` and is retried on **every** sync, writing an error line each time; there is no retry cap and no admin view | `posting.py`, logger `offline_sync` | BL-021 |
| KI-021 | MED | The step-4 Turso commands (the `ON CONFLICT ... DO UPDATE ... WHERE` upsert, per-statement errors in one request, a request of about 55 statements) have run only against SQLite and the in-process fake server, not against live Turso. Step 5 of `tools/turso_check.py` now tries exactly these commands on the database it is given; this issue closes when the owner reports `PASS` with 6 of 6 steps | `inbox.py`, `tools/turso_check.py`, `tests/test_offline_sync_*` | the owner runs the check on PythonAnywhere once build step 4 is merged and pulled; if Turso refuses one of the commands, fix it before the device side (built in step 5, not yet switched on) goes live |
| KI-022 | LOW | The add-on's repeat protection (look up the device's id, then add the promise) is not atomic: two syncs of the same user arriving at the same instant on a host with more than one worker could both add the same promise. The free plan runs one worker (one request at a time), so it cannot happen there; the device is meant to send one sync at a time (build step 5) | `handlers/payment_promise.py`, `posting.py` | keep one worker (as `DEPLOY_PA.md` already requires); add a unique guard before the app ever runs with several workers |
| KI-023 | MED | `tools/turso_import.py` has run only against the in-process fake Turso (including a copy of the real 24 MB backup: PASS, every row identical). Unknown until the first real run: whether the hosted Turso accepts `PRAGMA foreign_keys = OFF` before a transaction inside one request and accepts a request of up to about 200 KB with 100 inserts, how fast it answers from PythonAnywhere (about 530 requests for the rows, plus the checks), and how much of the free plan's 100 CPU-seconds a day the run uses (about 7-10 s measured locally, client and fake server together) | `tools/turso_import.py`, `tests/test_offline_sync_import_tool.py`, R-022 | the owner runs `--dry-run`, then the real copy into a NEW empty database; a FAIL names the step; the fix is in the tool (copy tables in dependency order, smaller groups) |
| KI-024 | HIGH | Business-data backups (`old data bases/*.amsdb`) are committed to a PUBLIC repository, so anyone can download the business data; older exports of the same kind seem to sit in other public repositories of the same account (not inspected). The owner decided on 2026-12-22 to keep the repositories public. `.gitignore` has no rule for `*.amsdb` | `git ls-files "old data bases"`, SEC-014 | make the repositories private, or remove the files from the history (a force-push, needs the owner's OK); add `*.amsdb` to `.gitignore` (a core file, needs the owner's OK); never add more real data |
| KI-025 | MED | **Device limits that no code can remove.** iPhone/iPad Safari has no background sync, so waiting entries leave the device only while the app (or a Safari tab) is open: on opening, when it becomes visible again, on the browser's `online` event, after each save and on Sync Now. A page kept only as a Safari tab loses its stored entries and page copies after about 7 days unused (an app added to the Home Screen has its own storage and is exempt; the system can still clear it when the device is nearly full). iOS 26 lets a person turn off "Open as Web App", which makes the icon open a normal tab. Clearing a site's data or deleting the installed app deletes unsent entries. Android and computer Chrome/Edge could use background sync but the add-on does not rely on it. The step-5 code is proven in a real desktop browser only: **not yet run on a real iPhone, iPad or Android device or on PythonAnywhere** | `static/offline-queue.js`, `static/pwa-boot.js`, R-023, SEC-015 | the step-6 checklist: sign in once with a signal, open `/offline` so the worker installs, install the app, try one entry in airplane mode; staff open the app after they regain signal; the owner reports what each device does |
| KI-026 | LOW | The status badge (a small pill) is fixed to the bottom-right corner of every ERP page for signed-in users and can cover a button or the corner of a table there (seen on `/clients` at iPhone width). The pill itself cannot be dismissed (only its small messages have a close button); it is hidden when printing | `static/pwa-boot.js` (`#ams-sync-badge`) | after the owner has seen it on real screens, move it or let it fold away (a change to the add-on script only, not a core file) |
| KI-027 | MED | The go-live checklist and its two helpers, `tools/pa_where.py` and `tools/turso_peek.py`, have never run on the owner's PythonAnywhere account or against real Turso. Unknown until the first run: that the WSGI file is `/var/www/*wsgi*.py` and names the live folder in a way the tool can read (a folder built by a formula is reported as "not seen", never guessed); where the account's virtualenvs live (it looks in `~/.virtualenvs/*`, `~/*/venv`, `~/*/.venv` and inside the live folder); whether the live folder is a git clone of this project; that the hosted Turso answers the four read-only questions of the peek tool (the tables, the columns, the counts per state, the newest entries); and every on-screen text the checklist quotes, on a real device | `tools/pa_where.py`, `tools/turso_peek.py`, `SDLC/09_OPERATIONS_RUNBOOK.md` | the owner follows the checklist and sends the screens (the address and token are never on them); a wrong guess is fixed in the tool in a new change |

## Resolved (keep IDs; append resolution note)

| ID | Issue | Resolved |
|----|-------|----------|
| KI-013 | Payment Promises board surfaced HTML login/server responses as JSON parse errors and stayed at Loading | 2026-12-14 — API now returns JSON 401 for unauthenticated calls; frontend safely handles non-JSON responses and replaces stale Loading indicators; CHG-0009 |
| KI-014 | Client Ledger cancellation falsely blocked returned booked quantity because it checked gross active sale allocations | 2026-12-16 — plan now nets booked returns while preserving active sale links; cancellation/revert use exact lot IDs and selection totals; real Mirza snapshot regression added; CHG-0010 |
| KI-015 | Editing account payment transactions reset past transaction timestamps to `00:00:00` (and rewrote today's to `pk_now()`), falsely flipping `accounting_changed` and drifting timestamps from creation time | 2026-12-16 — added `resolve_edited_posted_datetime` across `payments_crud`, `driver_payments`, `grn_payments`, `transactions.edit_account_transaction`, and Client Ledger `Payment` edits; upgraded Accounts payment `/data` endpoints and shared forms to `%Y-%m-%dT%H:%M` / `datetime-local`; regression tests in `tests/test_account_payment_edit_time.py`; CHG-0011 |
| KI-016 | `app/services/entry_seq.py` `before_insert` listener queried `MAX(COALESCE(entry_seq, 0))` before batched SQLAlchemy inserts flushed, stamping duplicate `entry_seq` values on multi-row commits | 2026-12-16 — added per-flush `session.info['_entry_seq_high']` high-water cache (also handling explicit `entry_seq` values and clearing on `before_flush`, `after_flush_postexec`, `after_commit`, `after_rollback`, `after_soft_rollback`); verified by `test_entry_seq_batched_commit_assigns_unique_series` across 7 models; CHG-0013 |
| KI-017 | Offline-sync add-on's Turso client had never run against a live Turso database (tested against a fake server only) | 2026-12-22 - the owner ran `tools/turso_check.py` on PythonAnywhere: PASS 5/5 (the check had five steps then: connection, token, table created, test row written and read back identical, token never shown); CHG-0021. What is still not proven live is KI-021 (a sixth step that tries the sync commands was added in CHG-0021) |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | 12 issues recorded from study + suite run | AI agent (Arena) | CHG-0001 |
| 2026-12-14 | KI-013 resolved: Payment Promises handles API auth/non-JSON failures without parse errors or stuck loading cards | AI agent (Arena) | CHG-0009 |
| 2026-12-16 | KI-014 resolved: false active-allocation cancellation block | AI agent (Arena) | CHG-0010 |
| 2026-12-16 | KI-015 resolved: account payment edit timestamp drift / `00:00` reset | AI agent (Arena) | CHG-0011 |
| 2026-12-16 | KI-016 logged: `app/services/entry_seq.py` stamps duplicate `entry_seq` on batched multi-row inserts in one commit | AI agent (Arena) | CHG-0012 |
| 2026-12-16 | KI-016 resolved: per-flush `session.info` high-water cache prevents duplicate `entry_seq` in batched inserts | AI agent (Arena) | CHG-0013 |
| 2026-12-22 | KI-017 and KI-018 logged (offline add-on partial and not yet run live; lock pins verified on 3.11 only) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | KI-018 extended (PythonAnywhere console is Python 3.10.12); KI-019 logged (deploy notes paths do not match the owner's account) | AI agent (Arena) | CHG-0020 |
| 2026-12-22 | KI-017 resolved (live check PASS); KI-020, KI-021 and KI-022 logged | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | KI-023 (first real copy into Turso not run) and KI-024 (backups in public repositories; owner chose to keep them public) logged | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | KI-025 (device limits: iOS has no background sync, storage rules, not yet run on real devices) and KI-026 (the badge can cover a corner of a page) logged; KI-021 wording | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | KI-027 (go-live checklist and helpers not yet run live) logged; KI-018 and KI-019 extended | AI agent (Arena) | CHG-0024 |
