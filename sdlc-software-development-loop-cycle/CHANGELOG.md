---
title: Changelog (append-only, newest first)
doc_version: 1.0.14
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: every change to the app
---

# Changelog

Newest at top. Append-only — never rewrite or delete entries.

## CHG-0020 — 2026-12-22 — fix/feat

- **Summary:** Offline-entry add-on, build step 3 follow-up. A first real attempt to run `tools/turso_check.py` showed that the `export ... / read -rs -p "..."` command lines were too easy to get wrong: a token was pasted into the text of the prompt, so it was printed on the screen and left the console (SEC-012, R-020; a leaked token must be replaced: runbook section 10). Now the check **asks** for the database address and the token in hidden prompts (nothing shows, nothing enters the console history, nothing is saved; the address prompt is hidden too so a token pasted there never shows), says what it understood (the address, the token's length), re-asks up to 3 times on the usual slips (empty, spaces, address and token swapped, fill-in marks `<...>` left in, a web link pasted, only the database name), handles Ctrl+C and Ctrl+D, refuses to run where typing cannot be hidden, and says so when old settings are already in the console. Started from a script (no console) it never prompts. `config.normalize_url` explains the same slips in plain words for the environment variable too; failure texts point to the Turso website instead of its command-line tool; the virtualenv hint no longer hard-codes `~/ams`.
- **Files touched:** `tools/turso_check.py`, `blueprints/offline_sync/{config,db}.py`, `tests/test_offline_sync_{config,db,check_tool}.py`
- **Verification:** 227 offline-sync tests pass (36 new: config 43, db 88, schema 43, module 8, check tool 45), including a run of the real script in a real pseudo-terminal that types the answers and proves the token never appears on the screen; ten deliberate breakages of the code were each caught by a test; `test_payment_promises.py` and `test_tracking_db.py` still pass; the add-on files need nothing newer than Python 3.7 (the owner's PythonAnywhere console is Python 3.10.12). The full suite was not re-run (no core ERP file changed). Live Turso is still unverified (KI-017).
- **Docs updated:** `{05_SRS_FUNCTIONAL_AND_NFR,12_CONFIG_ENV_AND_SECRETS_MAP,13_SECURITY_AND_PRIVACY,14_TEST_STRATEGY_AND_QA,15_DEVOPS_CICD_DEPLOYMENT,22_RISK_REGISTER}.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md` (KI-018 extended, KI-019), `adr/0007-offline-sync-turso-inbox-addon.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`, `SDLC/{07_TESTING_QA,09_OPERATIONS_RUNBOOK,10_CHANGELOG}.md`
- **Author:** AI agent (Arena)

## CHG-0019 — 2026-12-22 — feat

- **Summary:** Offline-entry add-on, build **step 3 of 6** (connection layer only; nothing user-visible yet). New auto-loaded package `blueprints/offline_sync/` (ADR-0007): `config.py` reads `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` (forgives `libsql://`, quotes and stray spaces; refuses plain http except to localhost and a token pasted into the address; never prints the token); `db.py` is a thread-free `requests` client for Turso's HTTP API (`execute`, `execute_each`, all-or-nothing `batch`, safe `close`, one client per Flask request closed by a teardown hook, plain-words errors); `local_db.py` is a SQLite-file stand-in used only by tests; `schema.py` holds the locked 14-column `sync_inbox` table (a Turso-side table, **not** an ERP table, so backups and wipes are untouched). New `tools/turso_check.py` is a 5-step PASS/FAIL connectivity check for the PythonAnywhere console (touches only its own `_selfcheck` row; in local test-file mode it says so and never claims that Turso passed). `requests` added to `requirements.txt` and pinned with its four dependencies in `requirements-lock.txt`. The add-on has no routes, pages or static files yet and is dormant without Turso settings. 191 new tests (config 35, client 88, schema 43, ERP loading 8, check tool 17) run with no Turso account, against a protocol-faithful fake server; Full suite on Python 3.11: 512 passed, 9 skipped, 2 failed (both the known missing-fixture KI-001; the ERP tests are unaffected by the add-on). **Live Turso has not been exercised yet** (the owner runs the check on PythonAnywhere before step 4).
- **Files touched:** `blueprints/offline_sync/{__init__,config,db,local_db,schema}.py`, `tools/turso_check.py`, `tests/offline_sync_fake_turso.py`, `tests/test_offline_sync_{config,db,schema,module,check_tool}.py`, `requirements.txt`, `requirements-lock.txt`
- **Docs updated:** `{01_PRD,04_FEATURE_CATALOG,05_SRS_FUNCTIONAL_AND_NFR,06_SYSTEM_ARCHITECTURE,08_DATA_MODEL_AND_DB,11_TECH_STACK_AND_DEPENDENCIES,12_CONFIG_ENV_AND_SECRETS_MAP,13_SECURITY_AND_PRIVACY,14_TEST_STRATEGY_AND_QA,15_DEVOPS_CICD_DEPLOYMENT,17_DEVELOPER_ONBOARDING,21_ROADMAP_AND_BACKLOG,22_RISK_REGISTER,23_GLOSSARY}.md`, `REQUIREMENTS_TRACEABILITY.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `DECISIONS.md` + `adr/0007-offline-sync-turso-inbox-addon.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`, `SDLC/{03_ARCHITECTURE_DESIGN,04_DATABASE_DESIGN,07_TESTING_QA,09_OPERATIONS_RUNBOOK,10_CHANGELOG}.md`
- **Author:** AI agent (Arena)

## CHG-0018 — 2026-12-20 — docs/tooling

- **Summary:** Storage program Phase-5 preview package completed — with **zero deletions**. New SELECT-only `tools/cleanup_preview.py` re-measures the exact CLN-001…CLN-006 cleanup predicates (heartbeat telemetry rows, generic `http.*` rows, aged page-view/non-view rows, ended sessions, derived-mirror update rows) against any database; measured on the 2026-12-16 production snapshot: 16,480 + 2,709 + 1,942 = **21,131 rows ≈ 3.6 MB immediately recoverable**, while CLN-003/004/005 are honest no-ops at snapshot time (nothing old enough yet; rolling retention now enforces those windows). `SDLC/DATABASE_CLEANUP_HISTORY.md` records the measured counts, frozen predicates, and the execution runbook (backup → live re-preview → per-CLN delete → `VACUUM` → verify). Execution still awaits explicit per-CLN owner approval.
- **Files touched:** `tools/cleanup_preview.py`, `SDLC/DATABASE_CLEANUP_HISTORY.md`
- **Docs updated:** `SDLC/{CHANGELOG,TEST_RESULTS}.md`, `SDLC/10_CHANGELOG.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0017 — 2026-12-20 — feat

- **Summary:** Storage program Phase 6 — database storage monitoring for the 500 MB lifetime budget. New `app/services/storage_monitor.py`: read-only size probe over both DB files, threshold classification (300 MB warning · 350 MB archive review · 400 MB high · 425 MB critical), month-over-month growth and top-5 tables (via `dbstat`, best-effort), and a once-a-day **file** snapshot (`storage_health_snapshot.json` next to the DB — zero DB rows per check, per the program's monitoring rule). The `/admin/` dashboard gained a storage badge (size / 500 MB, ~30-day growth) plus automatic warning/CRITICAL banners at the thresholds; `tools/maintenance.py storage-status` prints the same report as JSON. Monitoring only ever *recommends* the approval-gated cleanup previews — it never deletes anything. 4 new tests (`tests/test_storage_monitor.py`).
- **Files touched:** `app/services/storage_monitor.py`, `blueprints/admin.py`, `templates/admin_dashboard.html`, `tools/maintenance.py`, `tests/test_storage_monitor.py`
- **Docs updated:** `SDLC/{TEST_RESULTS,CHANGELOG,STORAGE_OPTIMIZATION_PLAN,09_OPERATIONS_RUNBOOK}.md`, `SDLC/10_CHANGELOG.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0016 — 2026-12-20 — perf/fix

- **Summary:** Database Storage Optimization & Logging Elimination — PHASE 3 implementation: ten storage issues fixed, one commit each in plan rank order (`dfdd5ae` S-001 technical-POST heartbeat/theme/due-ack exclusion; `46d7abc` S-002 `http.*` rows gated on request-level audit coverage with the safety net kept; `f8624ee` S-003 one authoritative record per login/logout; `7d69dc5` S-006 approval-gated `purge-logs` scheduling; `bac56e8` S-004 derived-mirror + temp-invoice relink suppression; `ef8b2fd` S-008 duplicate index drop (migration 0019); `094399c` S-012 session sweep + 90-day ended-session retention; `febf37d` S-010 asset page-views skipped; `b311df8` S-009 request correlation id; `b74476b` S-016 backup-history cap). Three latent bugs discovered and fixed along the way: `tools/maintenance.py` crashed at startup (`NameError: os`), `presence.close_presence`/`_mirror_to_login_session` were silent permanent no-ops (`text()` + `?` tuples), and `record_accounting_audit` hit `UnboundLocalError` on the Flask-2+ import path. Policy test suite grown to 13 (`tests/test_logging_storage_policy.py`); `tools/logs_selfcheck.py` 25/25 after every commit. No business logic, accounting, or financial audit changed; zero production rows deleted (Phase 5 previews CLN-001…006 remain owner-approval-gated).
- **Files touched:** `app/hooks.py`, `app/services/activity_capture.py`, `app/services/presence.py`, `app/services/daily_backup.py`, `utils/sessions.py`, `utils/audit.py`, `utils/accounting_audit.py`, `blueprints/{payment_promises,tasker/_common,client_followup/_common}.py`, `tools/maintenance.py`, `app/migrations/0019_drop_duplicate_activity_event_indexes.sql`, `DEPLOY_PA.md`, `tests/test_logging_storage_policy.py`
- **Docs updated:** `SDLC/{TEST_RESULTS,CHANGELOG,DEVELOPMENT_LOG,KNOWN_ISSUES,STORAGE_OPTIMIZATION_PLAN,DATABASE_CLEANUP_HISTORY,09_OPERATIONS_RUNBOOK}.md`, `SDLC/10_CHANGELOG.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0015 — 2026-12-18 — docs/perf

- **Summary:** Database Storage Optimization & Logging Elimination — PHASE 1 investigation (docs only, no code change). Recursive study of every logging write path (16 write families W-01…W-16 traced trigger → route → service → table) plus read-only measurement of the 2026-12-16 production snapshot (`old data bases/AMS_FULL_20261216-080313.amsdb`, 25.1 MB): 86% of row bytes is `activity_event` + `audit_log`; 83.6% of `audit_log` (16,480 rows/36 days) is `http.post.system.activity_heartbeat` telemetry emitted by the generic mutating-request hook; ~200–230 MB/yr unbounded log growth projected against the 500 MB lifetime budget. Produced the full issue register (S-001…S-016), classification policy (A–F + ten permanent logging rules), ranked optimization plan, approval-gated cleanup previews (CLN-001…CLN-006, nothing deleted), and test baselines (pytest 310 passed / 2 pre-existing missing-fixture failures / 4 skipped; `tools/logs_selfcheck.py` 25/25). Financial audit tables verified healthy and excluded from every proposal.
- **Files touched:** `SDLC/DATABASE_STORAGE_AUDIT.md`, `SDLC/LOGGING_POLICY.md`, `SDLC/STORAGE_OPTIMIZATION_PLAN.md`, `SDLC/DATABASE_CLEANUP_HISTORY.md`, `SDLC/TEST_RESULTS.md`, `SDLC/CHANGELOG.md`, `SDLC/DEVELOPMENT_LOG.md`, `SDLC/KNOWN_ISSUES.md`
- **Docs updated:** `SDLC/10_CHANGELOG.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0014 — 2026-12-18 — feat

- **Summary:** Export All Tables (CSV ZIP) added to the Import/Export Center: a new card opens `/import_export/export_all_tables`, a page listing every table of both databases (main + tracking) with live column/row counts, per-table checkboxes plus **Select all** and a text filter, and a POST that builds one in-memory `.zip` — one UTF-8-BOM `.csv` per selected table (tracking tables under `tracking/`) plus a `_manifest.csv` index — streamed back as a download. Read-only (SELECT/COUNT only), stdlib-only (`csv` + `zipfile`, no pandas/Excel stack), admin-gated by the blueprint guard, submitted table names validated against SQLAlchemy metadata before any SQL runs, both endpoints mapped to `can_import_export` in `ENDPOINT_PERMISSION_MAP`. Workflow pinned by 4 new tests.
- **Files touched:** `blueprints/import_export/_pages_export_all_tables.py`, `blueprints/import_export/pages.py`, `templates/export_all_tables.html`, `templates/import_export_new.html`, `app/services/constants.py`, `tests/test_export_all_tables_csv.py`
- **Docs updated:** `SDLC/{05_API_ROUTES,06_UX_UI_FLOWS,10_CHANGELOG}.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0013 — 2026-12-16 — fix

- **Summary:** Completed Option A app-wide chronology audit & fixes. Resolved `KI-016` in `app/services/entry_seq.py` by tracking per-table high-water marks in `session.info['_entry_seq_high']` during a single flush (handling explicit `entry_seq` and clearing on `before_flush`/`after_flush_postexec`/`after_commit`/`after_rollback`/`after_soft_rollback`). Standardized all remaining `#`-numbered entry lists (`/bookings`, `/pending_bills`, `/direct_sales`, `/grn` including `sort=supplier`, `/edit_grn/<id>`, `/export_grn`, and `/material_returns`) to `entry_seq.is_(None).asc(), entry_seq.desc(), id.desc()`, matching `/payments`. Fixed `client_movement_rows()` in `app/services/ledgers.py` from `DESC` to `ASC, id ASC` so printed/PDF/QR material history matches `/client_ledger/<id>`. Fixed mismatched `colspan` values (`templates/pending_bills.html:183` 8→9, `templates/material_returns.html:146` 8→9, `templates/grn_wizard.html:1265` 12→13) and added missing empty-state row to `templates/bookings.html` (`colspan="10"`). Added deterministic tie-breakers on `/accounts/transfers`, `/accounts/receipts`, `/accounts/expenditures`, `/accounts/api/kpi/*`, `/tracking`, `/inventory/daily_transactions` (plus `pk_now()` fallback), `_client_financial_ledger.py`, and `ledgers.py`. Kept ledgers/running-balance reports and `/accounts/payments/*` chronological oldest-first. Verified: `test_transaction_chronology.py` (14 passed), `test_client_ledger_row_order.py` (8 passed), `test_account_payment_edit_time.py` (5 passed), `test_entries_register.py` + `test_sales_date_filter.py` + `test_edit_manual_bill_field.py` (14 passed, 1 skipped), `test_full_db_snapshot_import.py` (7 passed, 1 pre-existing missing-fixture `KI-001`).
- **Files touched:** `app/services/entry_seq.py`, `app/blueprints/sales/bookings.py`, `app/blueprints/sales/_bills_pending_bills.py`, `app/blueprints/sales/_direct_sales_direct_sales_page.py`, `app/blueprints/sales/returns.py`, `app/blueprints/ops/grn.py`, `app/blueprints/misc/pending.py`, `app/services/ledgers.py`, `app/blueprints/ledgers/_client_financial_ledger.py`, `app/blueprints/ops/_dispatch_tracking.py`, `blueprints/inventory/daily.py`, `blueprints/accounts/transactions.py`, `blueprints/accounts/payments.py`, `blueprints/accounts/kpis.py`, `templates/pending_bills.html`, `templates/material_returns.html`, `templates/grn_wizard.html`, `templates/bookings.html`, `tests/test_transaction_chronology.py`
- **Docs updated:** `SDLC/{06_UX_UI_FLOWS,07_TESTING_QA,10_CHANGELOG}.md`, `07_TECHNICAL_DESIGN.md`, `10_UI_UX_DESIGN_SYSTEM.md`, `14_TEST_STRATEGY_AND_QA.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0012 — 2026-12-16 — fix

- **Summary:** Fixed `/payments` Customer and Supplier payment tables showing `#` (`entry_seq`) out of series (e.g. `2, 4, 1, 5, 13`). `app/blueprints/sales/payments.py` previously ordered by `date_posted.asc(), entry_seq.asc(), id.asc()`, which sorted by posting date first (even though Customer Payments does not display a Date column). Changed both `customer_pagination` and `supplier_pagination` to `entry_seq.is_(None).asc(), entry_seq.desc(), id.desc()` so rows appear strictly in series with newest on top and any legacy `NULL` rows at the bottom. Also fixed broken markup in `templates/payments.html` by removing the stray duplicate `<td class="ps-4">` immediately before the `#` cell and correcting empty-state `colspan` values (`7`→`8` for Customer Payments, `6`→`7` for Supplier Payments). Other transaction list screens remain on `date_posted.asc()`. Logged the newly observed pre-existing batched-insert duplicate `entry_seq` bug in `app/services/entry_seq.py` as `KI-016`.
- **Files touched:** `app/blueprints/sales/payments.py`, `templates/payments.html`, `tests/test_transaction_chronology.py`
- **Docs updated:** `SDLC/06_UX_UI_FLOWS.md`, `SDLC/07_TESTING_QA.md`, `SDLC/10_CHANGELOG.md`, `10_UI_UX_DESIGN_SYSTEM.md`, `14_TEST_STRATEGY_AND_QA.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0011 — 2026-12-16 — fix

- **Summary:** Fixed account payment edit timestamp drift (past dates resetting to `00:00:00`, today's date jumping to `pk_now()`, and `datetime-local` round-trips dropping seconds). Added `resolve_edited_posted_datetime()` in `app/services/time_money.py` (plus `%Y-%m-%dT%H:%M:%S` format support) so editing with a bare `YYYY-MM-DD` preserves the original clock time and editing with an unchanged `YYYY-MM-DDTHH:MM` preserves the exact original timestamp including seconds/microseconds without falsely triggering `accounting_changed` or day-lock errors. Wired it into `save_client_payment`, `save_supplier_payment`, `save_driver_payment`, `save_grn_payment`, `edit_account_transaction`, and Client Ledger `Payment` edits. Switched `/accounts/payments/clients/<id>/data` and `/accounts/payments/suppliers/<id>/data` to return `%Y-%m-%dT%H:%M`, and switched `_client_payment_form.html` / `_supplier_payment_form.html` date fields to `<input type="datetime-local">` ("Transaction Date & Time"). Verified with `tests/test_account_payment_edit_time.py` (5 passed), `tests/test_transaction_chronology.py` (11 passed), `tests/test_entries_register.py` + `tests/test_sales_date_filter.py` (13 passed); `test_edit_manual_bill_field.py` + `test_cash_flow_master_data.py` passed through all 63 tests before the 180s combined command timeout (1 skipped).
- **Files touched:** `app/services/time_money.py`, `app/services/payments_crud.py`, `app/services/driver_payments.py`, `app/services/grn_payments.py`, `blueprints/accounts/payments.py`, `blueprints/accounts/transactions.py`, `app/blueprints/sales/_bills_edit_ledger_transaction.py`, `templates/accounts/_client_payment_form.html`, `templates/accounts/_supplier_payment_form.html`, `tests/test_account_payment_edit_time.py`
- **Docs updated:** `SDLC/10_CHANGELOG.md`, `SDLC/05_API_ROUTES.md`, `SDLC/06_UX_UI_FLOWS.md`, `SDLC/07_TESTING_QA.md`, `07_TECHNICAL_DESIGN.md`, `09_API_AND_INTERFACE_SPEC.md`, `10_UI_UX_DESIGN_SYSTEM.md`, `14_TEST_STRATEGY_AND_QA.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0010 — 2026-12-16 — fix

- **Summary:** Fixed Client Ledger booking cancellation falsely blocked by gross active sale allocations after a booked return. The shared plan now retains known lot placement, nets booked returns, avoids double-counting linked/legacy dispatches and floating-point remainders; the route preserves active sale links, checks effective consumption, reports only selected totals, and records exact lot IDs for revert (including `cancelled_qty` restoration). Verified on a temporary copy of the supplied Mirza snapshot: 13.5 steel units / Rs 3,078 cancelled without deleting sale history. Focused: 38 passed; full: 298 passed, 4 skipped, 2 pre-existing missing-fixture failures.
- **Files touched:** `app/services/booking_cancel_plan.py`, `app/blueprints/ledgers/booking_cancel.py`, `app/services/finance_clients.py`, `tests/test_booking_cancellation.py`
- **Docs updated:** `SDLC/10_CHANGELOG.md`, `SDLC/02_SRS.md`, `SDLC/04_DATABASE_DESIGN.md`, `SDLC/05_API_ROUTES.md`, `SDLC/06_UX_UI_FLOWS.md`, `SDLC/07_TESTING_QA.md`, `02_BRD_AND_BUSINESS_RULES.md`, `04_FEATURE_CATALOG.md`, `05_SRS_FUNCTIONAL_AND_NFR.md`, `07_TECHNICAL_DESIGN.md`, `08_DATA_MODEL_AND_DB.md`, `09_API_AND_INTERFACE_SPEC.md`, `10_UI_UX_DESIGN_SYSTEM.md`, `14_TEST_STRATEGY_AND_QA.md`, `REQUIREMENTS_TRACEABILITY.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `DECISIONS.md`, `adr/0006-booking-cancellation-returned-allocation.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0009 — 2026-12-14 — fix

- **Summary:** Fixed the Payment Promises board's HTML-as-JSON failure mode. Tracker API endpoints now return JSON 401 responses for expired/absent sessions instead of redirecting fetch() to an HTML login page. The board client explicitly requests JSON, handles malformed/non-JSON replies with readable retry or sign-in guidance, disables cache for polls, and replaces both stale Loading states when refresh fails. Bumped the script query version to invalidate cached browser JS. Regression test covers anonymous board/search/alarm/mutation calls and preserves the HTML page's login redirect.
- **Files touched:** `blueprints/payment_promises.py`, `static/payment_promises.js`, `templates/payment_promises.html`, `tests/test_payment_promises.py`
- **Docs updated:** `SDLC/10_CHANGELOG.md`, `09_API_AND_INTERFACE_SPEC.md`, `10_UI_UX_DESIGN_SYSTEM.md`, `14_TEST_STRATEGY_AND_QA.md`, `KNOWN_ISSUES_AND_TECH_DEBT.md`, `CHANGELOG.md`, `SDLC_LOOP_LOG.md`
- **Author:** AI agent (Arena)

## CHG-0008 — 2026-12-12 — fix

- **Summary:** Edit sheet **Manual Bill No is never locked again** — the owner reported *"manual book no field seems uneditible when we try to edit after first save"*. Two stacked causes: (1) the "This transaction has a Bill No" checkbox was a **gate** — whenever a sale had been saved without a manual bill (normal: auto invoice), `initializeLazyEditSaleModal` set the input to `readOnly` + cleared it, so the field went dead exactly when the server demands a bill for credit-style edits; (2) the modal rendered `value="{{ sale.manual_bill_no }}"` and this Jinja renders a null column as the literal text **`None`** — the old lock's init-clear used to wipe that text, masking the bug. Fix: `bindEditHasBillToggle` makes the field **always editable** with the checkbox as derived state (typing ticks it, unticking empties the field, re-typing works — the old lock trapped operators after an untick); the template renders `value="{{ sale.manual_bill_no or '' }}"` (same one-liner applied to `_booking_edit_modal.html` and `payments.html`); `applyEditSaleDraft` re-syncs the toggle after a draft restore (programmatic `.value` writes don't fire `input`). The edit handler never read `has_bill`, so no server change was needed. New tests: markup contract (no `readonly`/`disabled`/`None` for sales with and without a bill) + a jsdom run driving the real rendered page and modal (type → tick, untick → clear, re-type, draft sync).
- **Files touched:** `templates/direct_sales.html`, `templates/_direct_sale_edit_modal.html`, `templates/_booking_edit_modal.html`, `templates/payments.html`, `tests/test_edit_manual_bill_field.py` (new), `tests/js/edit_manual_bill_toggle.js` (new)
- **Docs updated:** SDLC/10_CHANGELOG, SDLC/06_UX_UI_FLOWS, SDLC/07_TESTING_QA, CHANGELOG, SDLC_LOOP_LOG, 10_UI_UX_DESIGN_SYSTEM, 14_TEST_STRATEGY_AND_QA
- **Author:** AI agent (Arena)

## CHG-0007 — 2026-12-12 — fix

- **Summary:** Editing a sale no longer blocks with a **false** `Rate is required for the non-booked qty (…)` on booked rows that the sale being edited already consumed (production report from rizwanahmed.pythonanywhere.com: dialog listing "Manual Bill No is required" + rate demands for rows 1 and 3). Root cause: `/api/client_booking_status/<client_code>` counted the edited sale's own delivery/allocations, so re-opening a sale that used the client's whole booking showed balance 0, the row badge flipped to NON-BOOKED, and `validateSaleFormBeforeSubmit` demanded a rate for fulfilment the server still treats as rate-0 — while the edit handler (`_direct_sales_edit_direct_sale.py`) explicitly excludes the edited sale's own entries when recomputing balances (client/server divergence). Fix: the API gains an optional `?exclude_sale_id=` that applies the **same** exclusion predicate to delivered totals, booked returns and per-lot `BookingAllocation` remainders; the edit modal form carries `data-exclude-sale-id="{{ sale.id }}"` and `updateBookingStatus` passes it automatically (the add form never does). The "Manual Bill No is required for this sale type" line in the same dialog is correct — it matches the server's edit policy (Credit Customer / Mixed Transaction / Open Khata require a manual bill on save) and the operator simply fills it in. New test `tests/test_booking_status_exclude_sale.py` reproduces the full-consumption case (balance 0 without the param, restored with it), asserts the markup contract (edit modal carries the attribute, add form does not) and that a no-op edit keeps the booking allocation.
- **Files touched:** `app/blueprints/api.py`, `templates/direct_sales.html`, `templates/_direct_sale_edit_modal.html`, `tests/test_booking_status_exclude_sale.py` (new)
- **Docs updated:** SDLC/10_CHANGELOG, SDLC/07_TESTING_QA, CHANGELOG, SDLC_LOOP_LOG, 09_API_AND_INTERFACE_SPEC, 14_TEST_STRATEGY_AND_QA
- **Author:** AI agent (Arena)

## CHG-0006 — 2026-12-12 — test

- **Summary:** New end-to-end test `tests/test_direct_sale_booked_due_flow.py` guards the exact cycle the operator asked to be verified: open the Sale page, pick a client that has an open booking, save a **Booked + Due (Mixed Transaction)** sale containing his booking item (rate blank → auto-split against the booking balance) plus due items (chargeable @ rate) with a partial payment, then open the edit modal and edit the same bill (booking qty 10 → 25, due qty 200 → 300, paid 2000 → 1500). Every step asserts the redirect **and** the flash contract (success vs `danger`), then the persisted rows: sale bound to the client, booking line at rate 0, BookingAllocation created on save **and surviving the edit at the new qty** (the edit handler excludes the edited sale's own entries when recomputing booking balances), ledger entries rewritten with no stale rows (`Booking Delivery` / `Credit Customer` categories), invoice/amount/paid recomputed, and `Material.total` rebuilt from entries (due 5000→4800→4700, booked 500→490→475). Result: **all checks pass — no errors in create → save → edit**. Stock must be seeded with GRN + IN entries because `_rebuild_material_totals` recomputes totals from active IN/OUT Entry rows.
- **Files touched:** `tests/test_direct_sale_booked_due_flow.py` (new)
- **Docs updated:** SDLC/10_CHANGELOG, SDLC/07_TESTING_QA, CHANGELOG, SDLC_LOOP_LOG, 14_TEST_STRATEGY_AND_QA
- **Author:** AI agent (Arena)

## CHG-0005 — 2026-12-11 — feat

- **Summary:** Notifications (`/notifications`) → filter bar → **Search** is now a searchable, list-style client combobox, matching the combobox already used on Tracking and Client Ledger. Typing a word live-filters the active-client suggestion list (client code + name per row), a chevron button opens the full list, and clicking a row fills the box with the chosen client name; ArrowDown/Enter/Escape/Tab keyboard picking is picked up from the shared `layout.html` combobox JS via `data-combo-list` / `data-combo-display`. The input keeps `name="q"` inside the existing GET filter form, so a picked client and a free-text bill-number or reason term both still filter through the unchanged server-side search (`_build_notification_rows`). No route, model or service change.
- **Files touched:** `templates/notifications.html`, `tests/test_notifications_client_search.py` (new), `tests/js/notifications_client_combobox.js` (new)
- **Docs updated:** CHANGELOG, SDLC_LOOP_LOG, 10_UI_UX_DESIGN_SYSTEM, 14_TEST_STRATEGY_AND_QA, SDLC/10_CHANGELOG
- **Author:** AI agent (Arena)

## CHG-0004 — 2026-12-11 — feat

- **Summary:** Client Ledger → Material Analysis → **Print report** now prints the **approved Urdu bill sheet** the shop uses for a sale (letterhead in Nastaleeq, QR block, navy rules, four-cell time/date strip, pale party panels, navy table header over zebra rows, summary box with the solid navy total bar, signature rule, notes band) instead of a plain English A4 report. Same route `GET /ledger/<id>/material-analysis/print`; new `?lang=ur` (default) / `?lang=en` (the English A4 sheet, kept for internal use) and `?format=html` (force the browser print page). The sheet carries its own table columns (material / category / qty / amount / rent, or category / items / qty / payment / rent / share) through a new per-document column map in `urdu_receipt`; the bill's own columns, wording and geometry are unchanged (byte-identical HTML verified before/after). Figures come from the same `build_client_material_analysis` aggregation as the tab. `build_client_material_analysis` now carries the catalogue's saved `name_ur` so a material with an Urdu spelling prints with it. New service `urdu_material_analysis.py`.
- **Files touched:** `app/services/urdu_material_analysis.py` (new), `app/services/urdu_receipt.py`, `app/blueprints/ledgers/_client_material_analysis_print.py`, `app/blueprints/ledgers/_client_financial_ledger.py`, `templates/client_ledger.html`, `tests/test_client_material_analysis_print.py`
- **Docs updated:** CHANGELOG, SDLC_LOOP_LOG, 04_FEATURE_CATALOG, 07_TECHNICAL_DESIGN, 09_API_AND_INTERFACE_SPEC, 10_UI_UX_DESIGN_SYSTEM, 14_TEST_STRATEGY_AND_QA, SDLC/10_CHANGELOG
- **Author:** AI agent (Arena)

## CHG-0003 — 2026-12-11 — fix

- **Summary:** Client Ledger → Material Analysis → **Print report** now opens a proper printable sheet (`/ledger/<id>/material-analysis/print?report=category|material`, new template `client_material_analysis_print.html`, new module `_client_material_analysis_print.py`) instead of calling `window.print()` on the dark-themed ledger page. Root cause of the unreadable printout: Bootstrap's `.table-dark` paints each cell from `--bs-table-bg` (#212529) while the page print block forces text to black, and `print-color-adjust: exact` made the printer honour it. Also fixed in-page print CSS for the tab: `.table-dark` cells flattened to paper (variables + cell boxes), header/total rows kept distinguishable, `break-inside: avoid` no longer applied to `table`/`thead`/`tbody`/`.card` (it clipped long reports), column headers repeat per page, report heading never orphaned. The analysis pane is now server-rendered as the active pane for `?tab=analysis`, so a JS-off view (and Ctrl+P) shows/prints the requested tab. New permission mapping `print_client_material_analysis → can_view_client_ledger`.
- **Files touched:** `app/blueprints/ledgers/_client_material_analysis_print.py` (new), `templates/client_material_analysis_print.html` (new), `templates/client_ledger.html`, `app/services/constants.py`, `tests/test_client_material_analysis_print.py` (new)
- **Docs updated:** CHANGELOG, SDLC_LOOP_LOG, 04_FEATURE_CATALOG, 09_API_AND_INTERFACE_SPEC, 10_UI_UX_DESIGN_SYSTEM, 14_TEST_STRATEGY_AND_QA, SDLC/10_CHANGELOG
- **Author:** AI agent (Arena)

## CHG-0002 — 2026-12-10 — docs

- **Summary:** Verification gates executed: check_docs.sh PASS (32 docs, 6 ADRs, 6 templates); route/env/dep cross-checks green (666 routes, 46 env vars, deps); accuracy spot-check 10/10; secret scan clean (only SEC-001 default-credential discussion); Mermaid ERD 32 relationship lines syntax-validated.
- **Files touched:** all docs in this folder; `scripts/check_docs.sh`
- **Docs updated:** 00_PROGRESS_LEDGER (verification results), CHANGELOG, SDLC_LOOP_LOG
- **Author:** AI agent (Arena)

## CHG-0001 — 2026-12-10 — docs

- **Summary:** Initial reverse-engineered documentation baseline: rule installed, skeleton created.
- **Files touched:** `AGENTS.md`, `CLAUDE.md`, `sdlc-software-development-loop-cycle/**`
- **Docs updated:** all (skeleton)
- **Author:** AI agent (Arena)

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Changelog created | AI agent (Arena) | CHG-0001 |
| 2026-12-11 | Material Analysis print sheet (bug fix) | AI agent (Arena) | CHG-0003 |
| 2026-12-11 | Material Analysis printed as the Urdu bill sheet | AI agent (Arena) | CHG-0004 |
| 2026-12-16 | Recorded return-aware booking cancellation fix (CHG-0010) | AI agent (Arena) | CHG-0010 |
