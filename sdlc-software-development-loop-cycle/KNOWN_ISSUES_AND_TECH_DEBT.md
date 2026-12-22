---
title: Known Issues and Tech Debt
doc_version: 1.0.7
last_updated: 2026-12-22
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
| KI-017 | MED | Offline-sync add-on is only partly built (step 3 of 6: connection layer, no routes or pages) and its Turso client has **never run against a live Turso database** (tested against a fake server written from the published protocol; named `:param` statements are likewise unproven live, the add-on itself uses positional `?`) | `blueprints/offline_sync/`, ADR-0007 | owner runs `python tools/turso_check.py` on PythonAnywhere; build steps 4-6 |
| KI-018 | LOW | The five packages added to `requirements-lock.txt` for `requests` were verified on Python 3.11 only (offline-sync tests and the full suite pass with them; the file header says Python 3.13; the owner's PythonAnywhere console `python3` is 3.10.12, where `flask` 3.1.3 and `requests` 2.34.2 installed fine and a static scan finds nothing newer than Python 3.7 in the add-on files the check loads, but the lock file itself was not tested on 3.10) | `requirements-lock.txt` | re-verify on the 3.13 runtime next time the lock is regenerated |
| KI-019 | LOW | `DEPLOY_PA.md` assumes the app lives in `~/ams` with its virtualenv in `~/ams/venv`; on the owner's PythonAnywhere account `~/ams/venv/bin/activate` does not exist (the real folder, virtualenv and WSGI file are not known yet) | `DEPLOY_PA.md`, build step 6 | ask the owner for the Web-tab paths before writing the PythonAnywhere checklist |

## Resolved (keep IDs; append resolution note)

| ID | Issue | Resolved |
|----|-------|----------|
| KI-013 | Payment Promises board surfaced HTML login/server responses as JSON parse errors and stayed at Loading | 2026-12-14 — API now returns JSON 401 for unauthenticated calls; frontend safely handles non-JSON responses and replaces stale Loading indicators; CHG-0009 |
| KI-014 | Client Ledger cancellation falsely blocked returned booked quantity because it checked gross active sale allocations | 2026-12-16 — plan now nets booked returns while preserving active sale links; cancellation/revert use exact lot IDs and selection totals; real Mirza snapshot regression added; CHG-0010 |
| KI-015 | Editing account payment transactions reset past transaction timestamps to `00:00:00` (and rewrote today's to `pk_now()`), falsely flipping `accounting_changed` and drifting timestamps from creation time | 2026-12-16 — added `resolve_edited_posted_datetime` across `payments_crud`, `driver_payments`, `grn_payments`, `transactions.edit_account_transaction`, and Client Ledger `Payment` edits; upgraded Accounts payment `/data` endpoints and shared forms to `%Y-%m-%dT%H:%M` / `datetime-local`; regression tests in `tests/test_account_payment_edit_time.py`; CHG-0011 |
| KI-016 | `app/services/entry_seq.py` `before_insert` listener queried `MAX(COALESCE(entry_seq, 0))` before batched SQLAlchemy inserts flushed, stamping duplicate `entry_seq` values on multi-row commits | 2026-12-16 — added per-flush `session.info['_entry_seq_high']` high-water cache (also handling explicit `entry_seq` values and clearing on `before_flush`, `after_flush_postexec`, `after_commit`, `after_rollback`, `after_soft_rollback`); verified by `test_entry_seq_batched_commit_assigns_unique_series` across 7 models; CHG-0013 |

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
