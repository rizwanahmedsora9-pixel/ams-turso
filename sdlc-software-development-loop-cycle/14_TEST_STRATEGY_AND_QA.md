---
title: Test Strategy and QA
doc_version: 1.0.16
last_updated: 2026-12-23
owner: UNVERIFIED
status: living
update_triggers: test/coverage/CI change
---

# 14 · Test Strategy & QA

## 1. How to run

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest            # full suite
.venv/bin/python -m pytest tests/test_tasker.py -q   # one file
```

- `pytest.ini`: `testpaths=tests`, `pythonpath=.`, Deprecation/LegacyAPIWarning filtered.
- Offline-sync add-on only (about 45 s, needs no network and no Turso account): `.venv/bin/python -m pytest tests/test_offline_sync_*.py -q`.
- Fixtures use **throwaway temp DBs** (`TESTING=True` app factory); `instance/` untouched
  (`LOCAL_RUN.md`). Optional `tests/run_all.py` referenced in docs — **not present in this
  checkout** (`UNVERIFIED`: removed vs never imported).

## 2. Latest run (2026-12-10, this session)

| Metric | Value |
|--------|-------|
| Result | **269 passed, 2 failed, 7 skipped** (836 s) |
| Failures | `test_full_db_import_progress.py::test_json_upload_keeps_session_and_returns_report`, `test_full_db_snapshot_import.py::test_production_snapshot_upload` — both `FileNotFoundError` for fixture `OLD DATABASES …/AMS_FULL_20261116-044312.amsdb` (repo has only the 2026-12-09 snapshot) |
| Skips | 7 (likely optional deps / fixtures — see suite output) |

Focused cancellation run (2026-12-16): `tests/test_booking_cancellation.py` plus FIFO, booking-rate,
client-ledger and decision-ledger neighbors — **38 passed**. The snapshot test copies
`old data bases/AMS_FULL_20261216-080313.amsdb` to a throwaway DB before posting.
Full suite (same day): **298 passed, 4 skipped, 2 failed**; both failures are the pre-existing
missing `AMS_FULL_20261116-044312.amsdb` fixture in full-DB import tests, unrelated to cancellation.

Full suite (2026-12-22, offline-sync step 3, Python 3.11): **512 passed, 9 skipped, 2 failed** (1,274 s). The 2 failures are the same two missing-fixture tests listed above (KI-001; the fixture was never in this repository); all 191 offline-sync tests are among the passed and none of the 9 skips is theirs.

After CHG-0020 (hidden prompts for the check tool, plainer settings messages) the 227 offline-sync tests were run on their own and pass, together with `test_payment_promises.py` and `test_tracking_db.py`; the full suite was not re-run because no core ERP file changed (only the add-on package, `tools/turso_check.py` and their tests).

Full suite (2026-12-22, offline-sync step 4, Python 3.11): **744 passed, 9 skipped, 2 failed (998 s)**. The failures are only the two missing-fixture tests of KI-001; all 422 offline-sync tests are among the passed. Besides the suite, 36 deliberate breakages of the step-4 code and 11 of step 5 of the check tool (a rule removed or reversed, one at a time) were each caught by at least one test; the scripts are not part of the repository.

## 3. Test inventory (pyramid: mostly integration-style unit tests)

| Layer | Files | Covers |
|-------|-------|--------|
| Business logic | `test_booking_fifo`, `test_booking_rate_maintenance`, `test_cement_conversion`, `test_decision_ledger_*` (3), `test_sales_date_filter`, `test_transaction_chronology`, `test_account_payment_edit_time`, `test_delivery_person_totals`, `test_entries_register` | FIFO, costs, chronology, payment edit timestamp preservation (no drift / no `00:00` reset across client, supplier, driver, GRN, manual account tx, and client-ledger payment edits), ledgers |
| Ledgers | `test_client_ledger_booking_due`, `…_pending_amounts`, `…_row_order`, `test_client_record_visibility`, `test_client_material_analysis_print`, `test_booking_cancellation` | ordering, dues, visibility, Material Analysis print; return-aware cancellation (split lots, selected totals, revert, active-sale guard, voids, legacy dispatch and precision), including the provided 2026-12-16 snapshot copied to a temp DB |
| Tracking modules | `test_tasker`, `test_payment_promises`, `test_client_followup`, `test_tracking_db` | CRUD, alarms, **registry pin**; Payment Promises anonymous API responses stay JSON 401 while the board HTML redirects |
| Offline-sync add-on | `test_offline_sync_config` (43), `test_offline_sync_db` (101), `test_offline_sync_schema` (43), `test_offline_sync_module` (10), `test_offline_sync_check_tool` (58), `test_offline_sync_import_tool` (89), `test_offline_sync_inbox` (65), `test_offline_sync_posting` (36), `test_offline_sync_payment_promise` (42), `test_offline_sync_api` (40), `test_offline_sync_peek_tool` (40), `test_offline_sync_where_tool` (77), **step 5:** `test_offline_sync_pwa` (25), `test_offline_sync_js_contract` (7), `test_offline_sync_browser` (1) + helpers `offline_sync_fake_turso.py`, `offline_sync_toggle_proxy.py` + the browser scripts' own checks `tests/js/offline_{queue_engine,kinds,sw}.js` (run by `test_offline_sync_pwa`) | Turso settings and token rules; client value types, all-or-nothing batch, wire format, error messages, per-request close (local stand-in and an in-process fake Turso server must give identical results); the locked `sync_inbox` table; the real ERP loads the add-on through the module loader (a failed import is otherwise only logged), dormant, no network at import, no ERP import at load; `tools/turso_check.py` PASS/FAIL paths and its step 5 (the sync commands, each broken rule noticed); **step 4:** every check of an entry, the upsert rules on both clients (repeat, newer, older, same time, locked, other user, kind change, self-healing table, one failing entry), the post step with stand-in handlers (crash, busy, nonsense answer, unknown kind, deleted on the device), the payment-promise handler on the real ERP (limits, admin only, late arrival, never twice, audit), and `/api/sync` end to end over real HTTP to the fake Turso (login, CSRF, read-only, 503 paths, replay, busy re-run, no secret in any answer). **Step 5 (device side):** see TC-012. **Step 6 (going live):** see TC-013. Live Turso is covered only by the owner's check run on PythonAnywhere: the 5-step run covered connection, table, write and read-back; the sync commands are covered by step 5 of the check, which the owner has not run yet (KI-021) |
| Import/export | `test_full_db_import_dialog`, `…_progress`, `…_snapshot_import`, JS `tests/js/*` | full-DB round trip (2 red) |
| Notifications | `test_notifications_client_search`, JS `tests/js/notifications_client_combobox.js` | search box is the shared list-style client combobox (markup contract, active clients only, server-side `q` filter for name/code/bill/reason, anonymous redirect, jsdom typing → narrow / click → fill / clear → restore / ArrowDown+Enter pick) |
| Sale flow (e2e) | `test_direct_sale_booked_due_flow` | Sale page → client with an open booking → **Booked + Due (Mixed Transaction)** create (booking item auto-split + due items + partial payment) → edit-modal → edit: flash contract (success vs `danger`), BookingAllocation survives the edit at the new qty, ledger entries rewritten with no stale rows, amount/paid recomputed, `Material.total` rebuilt from entries |
| Sale flow (edit view) | `test_booking_status_exclude_sale` | full-consumption booking: API balance 0 without `exclude_sale_id`, restored (balance + lot remaining + FIFO rate) with it; edit modal carries `data-exclude-sale-id`, add form does not; no-op edit keeps the booking allocation at rate 0 |
| Edit sheet contract | `test_edit_manual_bill_field` (+ `tests/js/edit_manual_bill_toggle.js`) | Manual Bill No never locked: no `readonly`/`disabled`/`None` in markup for sales with and without a bill; jsdom runtime: type → tick, untick → clear, re-type works, draft restore re-syncs the toggle |
| Misc | `test_cash_flow_master_data`, `test_payment_promises_siren.js`, `test_urdu_receipt_print` | master data, siren, Urdu PDF |

JS tests: plain Node-style files under `tests/js/` + `test_payment_promises_siren.js`
(run mechanism `UNVERIFIED` — no npm scripts; likely invoked by e2e tooling or manually).

## 4. Coverage gaps (`INFERRED` from inventory)

- No coverage measurement configured (no `coverage` config) — `UNVERIFIED` %.
- Untested-by-name: accounts module, cash flow UI routes, GRN wizard end-to-end (e2e
  scripts in `tools/e2e_*.py` exist as manual probes), notifications, wipe flows,
  backups, security hooks (audit probes were one-off evidence, not regression tests).
- No CI to run tests automatically — suite must be run manually (`15_DEVOPS`).

## 5. Manual QA / release checklist (from repo practice)

1. Fresh-DB boot → login with default admin → change password.
2. Business scenario chain + integrity sweep + fault injection + security probes
   (v6 evidence: 86/86, 20/20, 7/7, 8/8 — `RELEASE_METADATA.json`).
3. `sha256sum -c MANIFEST_SHA256.txt` on the release zip (`BUILD_INFO.txt`).
4. `python tools/restore_drill.py <backup>` after backup changes.
5. UAT checklist (shop): counter sale prints receipt; QR scans; day-close balances match
   cash count; `UNVERIFIED:` formal sign-off record.

## 6. Test case catalog (representative, with IDs)

| TC | Test | Result 2026-12-10 |
|----|------|--------------------|
| TC-001 | tracking registry matches models | pass |
| TC-002 | client ledger row order | pass |
| TC-003 | booking FIFO allocation | pass |
| TC-004 | decision ledger time filter | pass |
| TC-005 | full-DB snapshot import (prod fixture) | **fail (missing fixture)** |
| TC-006 | Urdu receipt print | pass |
| TC-007 | sales date filter | pass |
| TC-008 | transaction chronology | pass |
| TC-009 | offline-sync add-on, steps 3-4 (422 tests, incl. the check tool run in a real pseudo-terminal: the token never shows) | pass 2026-12-22 (fake Turso); owner's live run of the check (the 5-step version): PASS 5/5 on 2026-12-22 |
| TC-010 | `/api/sync` end to end on the real ERP (promise created with its history row, replay adds nothing, busy-lock re-run adds nothing, late promise accepted and overdue, no secret in answers) | pass 2026-12-22 (fake Turso); the same Turso commands are tried live by step 5 of `tools/turso_check.py` (owner to run), the whole flow in build step 6 |
| TC-011 | `tools/turso_import.py`: a COPY of the real 24 MB backup (100 tables, 48,849 rows, 472 indexes) copied into the in-process fake Turso, once against a server that checks links between tables on its own and once against one that does not; every table compared again independently with its row numbers; plus 89 tests (kinds of values, resume after a lost answer or a stopped copy, refusal of a used database, a copy that differs by one value is caught and named, the token never shown, a real command line) and 35 deliberate breakages | pass 2026-12-22 (PASS in 38 s, 864 requests, 0 differences, 0 broken links); the first real copy is the owner's (KI-023) |
| TC-012 | The device side of the offline add-on: (a) the queue engine with a fake server and a fake clock (50 checks: nothing sent while offline, a lost answer never duplicates, five offline sessions in a row, 60 entries in batches of 25, edits while an entry is on its way, 401/403/413/503, a refused form token retried once, an answer that is not JSON, retry waiting times 30 s to 5 min, tabs, log-out, other users' entries); (b) the service worker (18); (c) the form rules (14); (d) page, header and template checks (25); (e) a contract test that sends about 4,200 generated entries through BOTH the browser rules and the real server handler and requires the same verdict (7); (f) one test in a real headless Chromium through a proxy that cuts the connection or loses one answer (sign in, install the worker, cut the connection, type promises, reload, reconnect: each arrives exactly once and the device copy is cleaned; hidden elements really hidden; iPhone-size screenshots) | pass 2026-12-22 on the fake Turso; 99 deliberate breakages of the new code were each caught by a test (8 were first missed and each got a new test); not run on a real iPhone/iPad or on PythonAnywhere (KI-025, step 6) |
| TC-013 | The going-live helpers and checklist (offline add-on step 6): (a) `tools/pa_where.py` on small fake PythonAnywhere accounts built in a temporary folder (a real git clone with a remote, virtualenvs with package folders, WSGI files in several shapes, including one that is not valid Python, one that cannot be read and one that loads a `.env` file): the live folder is found; each Turso setting is reported as set / not set / empty / formula and never shown; a password hidden in a git address, a token in a commit message or in a folder name never reaches the screen; nothing under the account changes (every file and git's own index compared before and after); no pull is advised for a folder that is no clone or pulls from another project; version 0.10 counts as newer than 0.3; paths with spaces are quoted; a broken `.git` folder is "could not be read", not "no clone"; (b) `tools/turso_peek.py` against the in-process fake Turso: counts and entries, state filter, limit, Pakistan time, neither address nor token on the screen, the typed text only on request, a missing table, a refused command, hidden prompts, only SELECT / PRAGMA sent; (c) the go-live run on PythonAnywhere, parts A to F of the runbook checklist | (a) and (b) pass 2026-12-23 (40 + 77 tests); deliberate breakages of the new code: 33 for the peek tool and 86 for the where tool, every one caught (some first missed, each got a new test); (c) NOT run yet: the owner's run, KI-027 |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Test strategy + full suite run recorded (269/2/7) | AI agent (Arena) | CHG-0001 |
| 2026-12-11 | Material Analysis print tests added to inventory | AI agent (Arena) | CHG-0003 |
| 2026-12-11 | Urdu bill sheet + layout-bounds tests added | AI agent (Arena) | CHG-0004 |
| 2026-12-11 | Notifications combobox tests added (py + jsdom) | AI agent (Arena) | CHG-0005 |
| 2026-12-12 | Booked+due sale create→save→edit e2e test added; suite collects 291 tests / 26 files | AI agent (Arena) | CHG-0006 |
| 2026-12-12 | Edit-view booking-status exclusion test added (full-consumption no-op edit); suite collects 292 tests / 27 files | AI agent (Arena) | CHG-0007 |
| 2026-12-12 | Manual-bill lock tests added (markup contract + jsdom runtime); suite collects 294 tests / 28 files | AI agent (Arena) | CHG-0008 |
| 2026-12-14 | Payment Promises tests assert unauthenticated API routes return JSON 401, not login-page HTML | AI agent (Arena) | CHG-0009 |
| 2026-12-16 | Added return-aware cancellation tests and the supplied snapshot regression | AI agent (Arena) | CHG-0010 |
| 2026-12-16 | Added `test_account_payment_edit_time.py` (5 tests: helper edge cases, client/supplier `/data` + `datetime-local` + date-only + day-lock, driver/GRN/account tx/client-ledger payment edits) | AI agent (Arena) | CHG-0011 |
| 2026-12-16 | Replaced `/payments?party=all` cases in `test_transaction_chronology.py` with `test_payments_page_orders_by_entry_seq_desc` (Customer/Supplier ordered DESC across pages + `#` cell markup check; 11 passed) | AI agent (Arena) | CHG-0012 |
| 2026-12-16 | Expanded `test_transaction_chronology.py` (14 passed): batched `entry_seq` uniqueness (`KI-016`), all 6 `#`-list screens DESC + NULLs last, `/grn` vs `/edit_grn`, `colspan` checks, `client_movement_rows()` matching screen/tracking/daily; neighbor suites green (`client_ledger_row_order` 8, `account_payment_edit_time` 5, `entries_register`+`sales_date_filter`+`edit_manual_bill_field` 14 passed / 1 skipped, `full_db_snapshot_import` 7 passed / 1 pre-existing KI-001) | AI agent (Arena) | CHG-0013 |
| 2026-12-22 | Added 191 offline-sync tests (5 files + fake Turso helper) and TC-009; full suite 512 passed / 9 skipped / 2 known KI-001 failures | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Offline-sync tests 191 -> 227 (check tool 17 -> 45, config 35 -> 43); real pseudo-terminal test; ten deliberate breakages caught | AI agent (Arena) | CHG-0020 |
| 2026-12-22 | Offline-sync tests 227 -> 422 (inbox, posting, payment promise, API, check tool step 5); TC-009 live check recorded; TC-010 added | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Offline-sync tests 422 -> 524 (import tool 89, db client 13 new); TC-011 added | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | Offline-sync tests 524 -> 560 (device side: pwa 25, js contract 7, real browser 1, 3 handler cases, node checks 82); TC-012 added | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Offline-sync tests up by 117 (peek tool 40, where tool 77); TC-013 added | AI agent (Arena) | CHG-0024 |
