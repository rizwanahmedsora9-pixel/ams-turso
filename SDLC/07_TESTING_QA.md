# 07 · Testing & QA

> Last updated: 2026-12-23 · Doc version: 1.0.10

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> New behaviour → new/updated test in `tests/` AND a line here if the suite
> inventory changes.

## 1. Suite inventory (measured 2026-12-12)

* **pytest**: 28 files, **294 tests** collected (`pytest.ini`: `testpaths=tests`).
* **Node JS checks** (run directly with `node`): `tests/test_payment_promises_siren.js`,
  `tests/js/client_followup_save_tab.js`, `tests/js/full_db_import_dialog.js`
  (jsdom-dependent ones skip gracefully when jsdom is absent).

| Test file | Area |
|---|---|
| `test_booking_fifo.py`, `test_booking_rate_maintenance.py` | FIFO allocation, booking rates |
| `test_booking_cancellation.py` | return-aware cancellation/revert, selected totals, active-sale guard, legacy dispatch and precision; includes the provided 2026-12-16 snapshot copied to a temp DB |
| `test_booking_status_exclude_sale.py` | edit-time booking status excludes the edited sale (`?exclude_sale_id=`), no-op edit keeps allocation |
| `test_edit_manual_bill_field.py` | edit sheet Manual Bill No never locked (`readonly`/`None`-value contract + jsdom typing/untick/draft-sync behaviour) |
| `test_cash_flow_master_data.py` | cash-flow masters |
| `test_cement_conversion.py` | conversions + full-wipe classification |
| `test_client_followup.py` (+js) | Follow Up lifecycle, gate, tab isolation, alarms |
| `test_client_ledger_*.py` (3) | ledger amounts, order, booking dues |
| `test_client_record_visibility.py` | record visibility rules |
| `test_decision_ledger_*.py` (3) | categories, returns, time filters |
| `test_delivery_person_totals.py` | driver totals |
| `test_direct_sale_booked_due_flow.py` | sale page → client-with-booking → booked+due (Mixed Transaction) create → save → edit cycle |
| `test_entries_register.py` | entries register incl. promises |
| `test_full_db_import_dialog.py`, `test_full_db_import_progress.py`, `test_full_db_snapshot_import.py` | `.amsdb` snapshot flows |
| `test_payment_promises.py` (+js) | promise lifecycle + isolation |
| `test_sales_date_filter.py` | sales date filtering |
| `test_tasker.py` | Tasker lifecycle, deadlines, alarms, FK isolation |
| `test_tracking_db.py` | **tracking DB contract**: separation, migration+archive, backup/restore roundtrip, daily backup, snapshot roundtrip, wipes, XLSX list |
| `test_transaction_chronology.py` | chronology |
| `test_urdu_receipt_print.py` | Urdu receipt rendering |
| `test_offline_sync_config.py` | offline-sync add-on: Turso settings (address forms, token rules, modes, timeouts, token never shown, usual copy/paste slips explained) - 43 tests |
| `test_offline_sync_db.py` | add-on Turso client: value types, all-or-nothing batch, wire format, error messages, per-request close; a local SQLite stand-in and an in-process fake Turso server must give identical results; `batch(setup=)` (statements before the transaction) - 101 tests |
| `test_offline_sync_schema.py` | the locked 14-column `sync_inbox` table: constraints, defaults, index, idempotent create, over https - 43 tests |
| `test_offline_sync_module.py` | the real ERP loads the add-on through the module loader; import needs no network, no `requests` and none of the ERP; the two routes are mounted; dormant (503 "not set up") without settings - 10 tests |
| `test_offline_sync_check_tool.py` | `tools/turso_check.py` PASS/FAIL paths, the hidden questions (also run in a real pseudo-terminal: the token never shows), no token in output, no test row left behind; **step 5** (the commands `POST /api/sync` uses, tried on marked test rows: repeat, newer, older, locked, 25 at once) and a test per broken rule that the check notices it - 58 tests |
| `test_offline_sync_inbox.py` | every check of an entry from a device, and the `sync_inbox` rules on both database clients: repeat send, newer / older / same-time edit, locked once added, other user, kind change, self-healing table, one failing entry, round trips, the waiting list, the verdicts - 65 tests |
| `test_offline_sync_posting.py` | the post step with stand-in handlers: added, refused, crashed (stays pending), busy database (re-raised), nonsense answer, unknown kind, deleted on the device, other users' entries, batch limit, Turso failing - 36 tests |
| `test_offline_sync_payment_promise.py` | the pilot handler on the real ERP: a real promise with its history row, the ERP's limits in plain words (the amount limit Rs 9,999,999,999,999.99 included), admin only, late arrival accepted and shown overdue, never twice, audit coverage - 42 tests |
| `test_offline_sync_api.py` | `POST /api/sync` and `GET /api/sync/hello` end to end over real HTTP to the fake Turso: login, CSRF, read-only, bad requests, 503 paths, replay, busy-lock re-run, crash and Turso-failure recovery, no secret in any answer - 40 tests |
| `test_offline_sync_import_tool.py` | `tools/turso_import.py` against the in-process fake Turso (a server that checks links between tables on its own and one that does not): every kind of value arrives exactly, row numbers, AUTOINCREMENT counters, WITHOUT ROWID, names that need quoting, indexes/views/triggers after the rows, groups by count and size, resume after a lost answer or a stopped copy, refusal of a used database, a copy that differs by one value is caught and named, the row-by-row read-back, the token never shown, the file never changed, a real command line - 89 tests |
| `test_offline_sync_peek_tool.py` | `tools/turso_peek.py` against the in-process fake Turso: counts per state and entries newest first, the state filter, the limit (1 to 200), Pakistan time, the typed text only with `--show-text`, neither the address nor the token on the screen, a missing table, other columns, a refused command (exit 1), hidden prompts, and only SELECT / PRAGMA sent |
| `test_offline_sync_where_tool.py` | `tools/pa_where.py` on small fake PythonAnywhere accounts (a real git clone with a remote, virtualenvs, WSGI files in several shapes): finds the live folder, reports each Turso setting without its value, git facts, the add-on version and layout hook, an older add-on or another GitHub project, virtualenvs, the exact commands (paths with spaces quoted); changes nothing (every file and git's own index compared before and after); no token or address in any output, even one hidden in a commit message or a folder name; needs only the standard library |
| `test_offline_sync_pwa.py` | the device pages: addresses, headers and caching, the fixed file list (nothing else readable), dormant behaviour (404 and the retire script), the layout includes only for a signed-in user, the build fingerprint, hidden-element rules; also runs the browser scripts' node checks (`tests/js/offline_queue_engine.js` 50, `offline_kinds.js` 14, `offline_sw.js` 18) - 25 tests |
| `test_offline_sync_js_contract.py` | the browser's form rules and the real payment-promise handler get the same ~4,200 generated entries and must give the same verdict (amounts, names, notes, odd spaces and characters); generator `tests/js/offline_contract_cases.js` - 7 tests |
| `test_offline_sync_browser.py` | one end-to-end test in real headless Chromium through `offline_sync_toggle_proxy.py` (cuts the connection / loses one answer): install, offline typing, reload, reconnect, exactly-once delivery, device cleaned, refused promise kept; skipped unless `AMS_TEST_CHROME` and `puppeteer-core` exist (`AMS_TEST_NODE_MODULES`) - 1 test |
| `offline_sync_toggle_proxy.py` | helper (not a test file): a small proxy between the browser and the ERP that can be switched off, or made to lose the next answer |
| `offline_sync_fake_turso.py` | helper (not a test file): in-process fake Turso HTTP server written from the published protocol, strict about malformed requests |

## 2. How to run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-lock.txt -r requirements-dev.txt
.venv/bin/python -m pytest tests/ -q            # full suite (~15–20 min)
.venv/bin/python -m pytest tests/test_tracking_db.py -q   # roundtrip contract
node tests/test_payment_promises_siren.js       # siren JS check
```

## 3. Conventions

* **Isolated `desk` fixture pattern**: each test builds its own app with
  `APP_DB_PATH`/`INSTANCE_PATH` in `tmp_path`, `TESTING=True`, workers off;
  logs in as a seeded admin (and clerk where needed).
* **Isolation tests are first-class**: several suites snapshot table counts
  before/after flows and assert nothing outside the module changed (the
  owner's hard requirement for tracking modules).
* **Roundtrip tests gate merges** (owner rule 2026-12-10): backup→wipe→restore
  and snapshot export→import must pass before merging data-path changes.

## 4. Known failures / gaps

* **2 pre-existing failures** need the missing fixture file
  `OLD DATABASES WHICH WE NEED TO MIGRATE SAFELY IN NEW SCHEMA/AMS_FULL_20261116-044312.amsdb`
  (`test_production_snapshot_upload`, `test_json_upload_keeps_session_and_returns_report`);
  they fail on the base commit as well. Fix = add the fixture or skip when absent.
* jsdom-dependent browser checks skip on machines without jsdom.
* 2026-12-16 full suite: 298 passed, 4 skipped, 2 failed only for the missing
  2026-11-16 import fixture above; focused cancellation/ledger neighbors: 38 passed.
* No load/performance suite yet (see roadmap).

## 5. QA gates for a change

- [ ] affected suites pass locally (`pytest tests/…`)
- [ ] data-path changes: `test_tracking_db.py` roundtrips pass
- [ ] schema changes: wipe classification + `04_DATABASE_DESIGN.md` updated
- [ ] UI changes: template listed in `06_UX_UI_FLOWS.md` if new

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created; 278 pytest tests / 23 files counted · arena/cad15de0-amsv6 · (initial)
2026-12-11 · Notifications search box is now a searchable list-style client combobox (shared layout.html combobox: type-to-suggest active clients by code/name, chevron list, click/↑↓/Enter pick; free bill/reason text still filters server-side via q); 4 tests added · arena/a6bbdcdb-amsv6 — CHG-0005 · 06_UX_UI_FLOWS.md, 07_TESTING_QA.md
2026-12-12 · New end-to-end test tests/test_direct_sale_booked_due_flow.py guards the Sale page -> client-with-booking -> booked+due (Mixed Transaction) sale create -> save -> edit cycle (flash contract, booking-allocation survival, entry rewrite, stock rebuild); suite now collects 291 tests in 26 files · arena/e88219e6-amsv6 · 07_TESTING_QA.md
2026-12-12 · Fix: edit sale sheet no longer blocks saving with a false 'Rate is required for the non-booked qty' on booked rows the sale itself already consumed — /api/client_booking_status gains ?exclude_sale_id= mirroring the edit handler's own-entry/own-allocation exclusion and the edit modal passes data-exclude-sale-id; new test tests/test_booking_status_exclude_sale.py (suite 292 tests / 27 files) · arena/e88219e6-amsv6 · 07_TESTING_QA.md
2026-12-12 · Fix: Edit sheet Manual Bill No field is never locked again — the has-bill checkbox became derived state (typing ticks it, unticking clears the field) instead of a readOnly gate, the modal renders value with or '' so a null bill no longer shows the literal text None, and draft restore re-syncs the toggle; same None-render fix in the booking edit modal and payments forms; 2 new tests (markup contract + jsdom runtime) (suite 294 tests / 28 files) · arena/e88219e6-amsv6 · 06_UX_UI_FLOWS.md, 07_TESTING_QA.md
- 2026-12-16 · Added cancellation regression suite and supplied snapshot copy test · arena/b378969f-amsv6 — CHG-0010 · 07_TESTING_QA.md
- 2026-12-16 · Added `tests/test_account_payment_edit_time.py` (5 tests covering client, supplier, driver, GRN, manual account tx, and client-ledger payment edit timestamp preservation) · arena/7a7f08c8-amsv6 — CHG-0011 · 07_TESTING_QA.md
- 2026-12-16 · Updated `tests/test_transaction_chronology.py` with `test_payments_page_orders_by_entry_seq_desc` (Customer and Supplier `/payments` ordered by `entry_seq DESC` across pages, clean `#` cell markup); fixture flushes per row so `entry_seq` increments 1..16 (11 passed) · arena/7a7f08c8-amsv6 — CHG-0012 · 07_TESTING_QA.md
- 2026-12-16 · Expanded `tests/test_transaction_chronology.py` (14 passed) to test batched-commit `entry_seq` uniqueness (`KI-016`), all 6 `#`-list screens ordered `entry_seq DESC` (NULLs last), `/grn` vs `/edit_grn`, `colspan`s, `/accounts/payments/*` staying `date_posted ASC`, and `client_movement_rows()` matching `/client_ledger`, `/tracking`, `/inventory/daily_transactions` · arena/7a7f08c8-amsv6 — CHG-0013 · 07_TESTING_QA.md
- 2026-12-22 · Offline-entry add-on step 3 of 6: Turso connection layer, sync_inbox definition (external Turso table, not an ERP table), tools/turso_check.py, requests dependency; no ERP table, route or page added · CHG-0019 / ADR-0007 / arena/f2b27980-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 3 follow-up: tools/turso_check.py asks for the Turso address and token in hidden prompts instead of export/read command lines (a token pasted into the wrong place was shown outside the console); plainer settings messages; test inventory 191 -> 227; runbook section 10 rewritten with a token-leak procedure; no ERP table, route or page added · CHG-0020 / ADR-0007 / arena/5136e26e-ams-turso · 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on, stage 1 of the owner's choice to make Turso the ERP's main database: tools/turso_import.py copies an SQLite backup into a NEW, EMPTY Turso database (hidden prompts for the address and token; reads the file read-only; rehearses its commands on test tables; copies tables, rows, indexes, views, triggers and id counters; then proves the copy by reading every row back and comparing it value by value); TursoClient.batch() gained an optional setup list; the ERP itself is unchanged and still uses its own SQLite file (ADR-0007 stands) · CHG-0022 / BL-022 / arena/5136e26e-ams-turso
- 2026-12-22 · Offline-entry add-on step 5 of 6: the device side (560 offline-sync tests; real-browser test, contract test, node checks, 99 deliberate breakages of the new code were each caught by a test (8 were first missed and each got a new test)) · CHG-0023 / arena/5136e26e-ams-turso · 07_TESTING_QA.md
- 2026-12-23 · Offline-entry add-on step 6 of 6: two read-only go-live helpers and their tests (peek 40, where 77); 677 offline-sync tests; every deliberate breakage of the two tools was caught by a test (some were first missed and each got a new test) · CHG-0024 / arena/5136e26e-ams-turso
