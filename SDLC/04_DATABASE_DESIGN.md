# 04 · Database Design

> Last updated: 2026-12-22 · Doc version: 1.0.3

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> **New table → add it here AND classify it in `app/services/full_wipe.py`
> (BUSINESS / PRESERVED / TRACKING) in the same change.**

## 1. Engine and files

* SQLite via SQLAlchemy 3; journal mode WAL (or DELETE on network/PA hosts).
* Two physical databases (SQLAlchemy binds):

| Bind | File (default) | Contents |
|---|---|---|
| `None` (default) | `instance/ahmed_cement_v44_fresh.db` | all business + system tables |
| `tracking` | `instance/ams_tracking.db` | the 3 conversation-tracking modules only |

Schema version: **v44** (`schema_version` table + `AMS_SCHEMA_VERSION` env).
Timestamps: naive **Asia/Karachi** (`pk_model_now`).

## 2. Main database — 87 tables by domain

| Domain | Tables |
|---|---|
| Identity/config | `user`, `user_login_session`, `settings`, `terms_and_conditions`, `sidebar_category`, `sidebar_item`, `system_lock`, `root_recovery_code` |
| Masters | `client`, `client_category`, `supplier`, `material`, `material_category`, `service`, `delivery_person`, `account`, `account_category` |
| Sales/booking | `booking`, `booking_item`, `booking_allocation`, `booking_allocation_repair_archive`, `direct_sale`, `direct_sale_item`, `direct_sale_draft`, `invoice`, `pending_bill`, `payment`, `waive_off`, `material_return`, `material_return_item`, `bill_counter`, `sale_delivery_persons` |
| Stock/purchasing | `entry`, `stock_adjustment`, `grn`, `grn_item`, `grn_allocation`, `grn_charge`, `cement_conversion`, `cement_conversion_layer` |
| Delivery | `delivery`, `delivery_item`, `delivery_rent`, `delivery_person_payment` |
| Accounts/cash | `account_transaction`, `account_reconciliation`, `loan_party`, `loan_movement`, `cash_flow_entry`, `cash_flow_entry_audit`, `cash_flow_category`, `cash_flow_subcategory`, `cash_flow_party`, `cash_flow_difference_adjustment`, `cash_flow_reconciliation_audit`, `cash_day_account_position`, `cash_day_difference`, `cash_day_lock`, `cash_day_shift_close`, `cash_day_shift_close_position`, `fbm_cash_drawer_entry`, `fbm_cash_drawer_category` |
| Rentals (FBM) | `fbm_client`, `fbm_rental`, `fbm_rental_item` |
| Notifications | `follow_up_contact`, `follow_up_reminder`, `staff_email` |
| Import/migration | `import_upload`, `import_job`, `import_history_entry`, `migration_run`, `migration_row`, `migration_mapping` |
| Logs/audit | `audit_log`, `accounting_audit_log`, `future_account_audit_log`, `activity_event`, `activity_session` |
| Backup/system | `daily_db_backup_settings`, `daily_db_backup_history`, `root_backup_settings`, `root_backup_email_history`, `tenant_wipe_backup_history`, `recon_basket`, `schema_version` |

## 3. Tracking database — 11 tables (bind `tracking`)

Owned by Tasker, Payment Promises and Client Follow Up
(models carry `__bind_key__ = 'tracking'`; registry in
`full_db_sync/tracking.py::TRACKING_TABLES`, pinned by
`tests/test_tracking_db.py::test_registry_matches_models`):

| Module | Tables |
|---|---|
| Tasker | `tasker_task`, `tasker_item`, `tasker_event`, `tasker_deadline_reset`, `tasker_setting`, `tasker_cleanup_log` |
| Payment Promises | `payment_promise`, `payment_promise_event` |
| Client Follow Up | `client_followup_tab`, `client_followup_note`, `client_followup_event` |

Design rules (non-negotiable):

* **No foreign keys to any main-database table** — client/material are plain
  text snapshots (optional integer ref hints, never FKs).
* The only FKs are *within* the tracking bind (children-first delete order is
  the `TRACKING_TABLES` tuple).
* Backups merge these tables into the single artifact; restore/import split
  them back out; wipes clear both stores (see
  [09_OPERATIONS_RUNBOOK](09_OPERATIONS_RUNBOOK.md)).

## 4. Integrity conventions

* `PRAGMA foreign_keys=ON` on every connection (engine listeners).
* Bill numbers: `SB-<NS>-<seq>` / `MB NO.<n>` with collision detection
  (`bill_counter`, `entry_seq` permanent numbering on 8 transaction tables).
* Booking cancellation retains `booking_item` (even at zero), reduces `qty`, and
  records removed quantity in `cancelled_qty`; active sale allocations remain linked
  when a booked return offsets them. New `entry.type='CANCEL'` notes carry
  `booking_item_id=<id>` for exact revert; no schema change.
* Wipe classification (`app/services/full_wipe.py`): **BUSINESS_TABLES**
  (wiped), **PRESERVED_TABLES** (identity/config/system history — survive),
  **TRACKING** (own store + embedded legacy copies, wiped). Unknown tables
  abort a full wipe protectively.

## 5. Schema lifecycle

1. `db.create_all()` per bind (models are authoritative).
2. **Tracking migration** (`app/services/tracking_db.py`): embedded legacy
   tracking tables in the main file move to `ams_tracking.db` (previous
   tracking file archived as `ams_tracking.archived-<ts>.db`).
3. `_ensure_model_columns()` — bind-aware ALTER for missing model columns.
4. `app/services/auto_migrate.py` — numbered SQL `app/migrations/0001–0018`.
5. Defaults backfills (admin user, open-cement category, bill counter,
   permission defaults, account classifications …).

## 6. Backup artifact layout (single-file contract)

| Artifact | Layout |
|---|---|
| Daily backup | one `ams_db_<ts>.db` = main **+ merged tracking tables** |
| Maintenance backup | `backup_<ts>/database.sqlite3` (merged) + `uploads/` + `manifest.json` (sha256 + table list) |
| `.amsdb` snapshot | one SQLite file incl. `__ams_full_db_meta__` + merged tracking tables |

Restore/import always **split** the tracking tables back to `ams_tracking.db`.

## 7. External store - Turso `sync_inbox` (offline-sync add-on, not an ERP table)

The offline-entry add-on (`blueprints/offline_sync/`, ADR-0007) keeps ONE table at a Turso database reached over https (`TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN`): `sync_inbox`, 14 columns, defined in `blueprints/offline_sync/schema.py`. It is a delivery inbox for entries typed on devices (`pending` -> `posted` / `rejected`). It is **not** part of the 87 + 11 tables above, so it is deliberately **not** classified in `app/services/full_wipe.py` and is **not** in the backups. Column-by-column description: `sdlc-software-development-loop-cycle/08_DATA_MODEL_AND_DB.md` section 3a. Since build step 4 the table is written only by `blueprints/offline_sync/inbox.py` (one upsert for entries, one verdict update per entry) and creates itself if it is missing.

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created from recursive app study (87+11 tables counted live) · arena/cad15de0-amsv6 · (initial)
- 2026-12-16 · Cancellation lot metadata and active allocation preservation documented · arena/b378969f-amsv6 — CHG-0010 · 04_DATABASE_DESIGN.md
- 2026-12-22 · Offline-entry add-on step 3 of 6: Turso connection layer, sync_inbox definition (external Turso table, not an ERP table), tools/turso_check.py, requests dependency; no ERP table, route or page added · CHG-0019 / ADR-0007 / arena/f2b27980-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
