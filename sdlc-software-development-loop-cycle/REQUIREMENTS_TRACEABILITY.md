---
title: Requirements Traceability Matrix
doc_version: 1.0.10
last_updated: 2026-12-24
owner: UNVERIFIED
status: living
update_triggers: requirement/feature/test change
---

# Requirements Traceability

Requirement → feature → code → test. FR/NFR from [05_SRS](05_SRS_FUNCTIONAL_AND_NFR.md),
features from [04_FEATURE_CATALOG](04_FEATURE_CATALOG.md).

| Req | Feature | Primary code | Test(s) | Status |
|-----|---------|--------------|---------|--------|
| FR-001..006 | F-001..005 | `app/blueprints/auth.py`, `hooks.py`, `permissions.py` | implicit via e2e tools; `SEC` probes one-off | Partial coverage |
| FR-010 | F-020 | `_direct_sales_add_direct_sale.py`, `sales_core.py` | `test_sales_date_filter`, `test_transaction_chronology` | Covered |
| FR-011 | F-020 | `_direct_sales_hold*.py`, `drafts.py` | — | Gap |
| FR-012 | F-021/F-023 | `bookings.py`, `booking_cancel.py`, `booking_cancel_plan.py` | `test_booking_rate_maintenance`, `test_booking_cancellation` | Covered |
| FR-013 | F-022 | `sales_core.py::_allocate…`, `booking_fifo.py` | `test_booking_fifo` | Partial (not wired) |
| FR-014 | F-024 | `payments.py`, `payments_crud.py` | — | Gap |
| FR-015 | F-025/F-023 | `returns.py`, `booking_cancel_plan.py` | `test_decision_ledger_returns`, `test_booking_cancellation` | Covered for aggregate cancellation; exact per-allocation return links remain planned |
| FR-016 | F-028 | `_bills_void_transaction.py`, `void_rebuild.py` | `test_transaction_chronology` | Partial |
| FR-017 | F-029 | `waive.py` | — | Gap |
| FR-018/019 | F-026/030 | `_bills_download_invoice.py`, `_bills_verify.py` | `test_urdu_receipt_print` | Partial |
| FR-020..022 | F-040..041 | `grn_*.py` | `test_cement_conversion` (adjacent) | Gap (GRN e2e) |
| FR-023/024 | F-043/044 | `inventory/stock.py`, `stock_adjustments.py` | — | Gap |
| FR-025 | F-045 | `cement_conversion.py` | `test_cement_conversion` | Covered |
| FR-026 | F-046 | `_dispatch_*.py` | — | Gap |
| FR-030 | F-050 | `_client_client_ledger.py` | `test_client_ledger_row_order`, `_booking_due`, `_pending_amounts` | Covered |
| FR-031 | F-050 | `_client_ledger_qr.py` | — | Gap |
| FR-032/033 | F-052/053 | `_client_financial_ledger.py`, `decision_ledger.py` | `test_decision_ledger_categories/returns/time_filter` | Covered |
| FR-034..035 | F-056/055 | `supplier_ledger_shift.py`, `delivery_person.py` | `test_delivery_person_totals` | Partial |
| FR-036..038 | F-060..068 | `blueprints/accounts/*`, `cash_flow_svc.py`, `cash_day_recon.py` | `test_cash_flow_master_data` | Partial |
| FR-039 | F-070 | `profit_loss.py` | — | Gap |
| FR-040 | F-027 | `misc/pending.py` | — | Gap |
| FR-050 | F-090 | `blueprints/tasker/*` | `test_tasker` (+siren js) | Covered |
| FR-051 | F-091 | `payment_promises.py` | `test_payment_promises` | Covered |
| FR-052 | F-092 | `client_followup/*` | `test_client_followup` | Covered |
| FR-053 | F-093 | `tracking_db.py` | `test_tracking_db` | Covered |
| FR-060 | F-100/101 | `import_export/*` | `test_full_db_import_dialog` | Partial |
| FR-061 | F-102 | `_pages_full_db.py`, `full_db_sync/` | `test_full_db_import_progress`, `test_full_db_snapshot_import` | **Red (fixture)** |
| FR-062 | F-142 | `auto_migrate.py` | boot-time in every test | Covered |
| FR-063 | F-113/114 | `daily_backup.py` | — | Gap |
| FR-064 | F-116 | `_wipe_system_report.py` | audit probes (one-off) | Gap (regression) |
| FR-065 | F-117 | `full_wipe.py` | — | Gap |
| FR-066 | F-112 | `notifications.py` | — | Gap |
| FR-067..068 | F-111/115 | `logs.py`, `sidebar_nav.py` | — | Gap |
| FR-069 | F-119 | `activity_capture.py` | — | Gap |
| FR-070 | F-104 | `legacy_migration.py` | — | Gap |
| NFR-001..010 | F-140..146 | hooks/services as cited in 05 | suite smoke | Partial |
| FR-072 | F-134 | server: `routes/sync_api.py`, `inbox.py`, `posting.py`; device: `static/offline-queue.js`, `static/sw.js`, `routes/pages.py` | `test_offline_sync_api`, `test_offline_sync_inbox`, `test_offline_sync_pwa`, `test_offline_sync_browser`, `tests/js/offline_queue_engine.js` | Covered on the fake Turso and in a real browser (live run: step 6, KI-021) |
| FR-073 | F-134 | `blueprints/offline_sync/{config,db,local_db}.py` | `test_offline_sync_config`, `test_offline_sync_db`, `test_offline_sync_module` | Covered; live check passed 2026-12-22 |
| FR-074 | F-134 | `blueprints/offline_sync/schema.py`, `tools/turso_check.py` | `test_offline_sync_schema`, `test_offline_sync_check_tool` | Covered; live check passed 2026-12-22 |
| FR-075 | F-134 | `routes/sync_api.py`, `inbox.py` | `test_offline_sync_api`, `test_offline_sync_inbox`, `test_offline_sync_module`, `test_offline_sync_check_tool` | Covered (live Turso: run `tools/turso_check.py`, step 5; KI-021) |
| FR-076 | F-134 | `posting.py`, `handlers/payment_promise.py` | `test_offline_sync_posting`, `test_offline_sync_payment_promise`, `test_offline_sync_api` | Covered |
| NFR-011 | F-134 | `config.py`, `db.py`, `tools/turso_check.py` (token never printed or logged; https enforced) | `test_offline_sync_config`, `test_offline_sync_db`, `test_offline_sync_check_tool` | Covered |
| NFR-012 | F-134 | `posting.py`, `handlers/payment_promise.py`, `routes/sync_api.py` | `test_offline_sync_posting`, `test_offline_sync_payment_promise`, `test_offline_sync_api` | Covered |
| FR-077 | F-135 | `tools/turso_import.py`, `blueprints/offline_sync/db.py` (`batch(setup=)`) | `test_offline_sync_import_tool`, `test_offline_sync_db` | Covered (first real run 2026-12-24: KI-023 - floats read as 15 digits; CHG-0026 the rows are the proof, CHG-0027 floats travel as text; fresh copy into a NEW database pending) |
| FR-078 | F-134 | `routes/pages.py`, `static/{offline-queue,offline-kinds,offline-pages,pwa-boot}.js`, `static/sw.js`, `static/manifest.json`, `templates/offline_sync/*`, `templates/layout.html` | `test_offline_sync_pwa`, `test_offline_sync_js_contract`, `test_offline_sync_browser`, `tests/js/offline_{queue_engine,kinds,sw}.js` | Covered (99 deliberate breakages caught); not yet run on PythonAnywhere or a real iPhone |
| FR-079 | F-136 | `tools/pa_where.py`, `tools/turso_peek.py` | `test_offline_sync_where_tool`, `test_offline_sync_peek_tool` | Covered on fake accounts and the fake Turso; pa_where ran on the owner's account 2026-12-24 (home gap fixed in CHG-0026); peek not yet run on real Turso (KI-027) |
| FR-080 | F-137 | `app/__init__.py` (switch), `blueprints/offline_sync/turso_dialect.py`, `blueprints/offline_sync/db.py` (`Stream`) | `test_offline_sync_turso_dialect` (13 tests, incl. a full app boot) | Covered on the fake Turso; live trial on a copy is M2 (KI-028) |
| NFR-013 | F-135 | `tools/turso_import.py` (read-only source, no deletes unless the owner passes `--reset` - which drops only this file's tables and views -, every row read back and compared, nothing printed) | `test_offline_sync_import_tool` | Covered (35 deliberate breakages caught) |
| NFR-014 | F-134 | `static/offline-queue.js`, `static/sw.js`, `static/offline-kinds.js` | `tests/js/offline_queue_engine.js`, `tests/js/offline_sw.js`, `test_offline_sync_browser` | Covered |

**Coverage summary (`INFERRED` from matrix):** strong on ledgers/tracking/booking/chronology;
gaps in accounts UI, notifications, wipes, backups, GRN e2e, security-hook regression tests.
No coverage % measured (no tooling).

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Initial matrix (59 FR rows) | AI agent (Arena) | CHG-0001 |
| 2026-12-16 | Linked FR-012/015 to cancellation and snapshot regression coverage | AI agent (Arena) | CHG-0010 |
| 2026-12-22 | Added FR-072..FR-074 and NFR-011 rows (offline-sync add-on) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | FR-072 partial, FR-073/074 live-verified, added FR-075, FR-076, NFR-012 rows | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added FR-077 and NFR-013 rows (copy an SQLite backup into Turso) | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | FR-072 covered; added FR-078 and NFR-014 rows (device side of the offline add-on) | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Added FR-079 row (go-live helpers) | AI agent (Arena) | CHG-0024 |
| 2026-12-24 | Added FR-080 row (APP_DB_BACKEND switch, the ORM over Turso) | AI agent (Arena) | CHG-0029 |
