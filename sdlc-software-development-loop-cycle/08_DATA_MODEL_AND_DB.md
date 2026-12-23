---
title: Data Model and Database
doc_version: 1.0.3
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: schema/migration/table/column/index/data-lifecycle change
---

# 08 · Data Model & Database

SQLite + SQLAlchemy (Flask-SQLAlchemy 3.1). **Two physical databases**; schema
version **v44**; naive timestamps in **Asia/Karachi** (`pk_model_now`, `models/__base.py`).
Measured 2026-12-10: **98 tables** = 87 main + 11 tracking.

## 1. Engine & files

| Bind | File (default) | Set by | Contents |
|------|----------------|--------|----------|
| default | `instance/ahmed_cement_v44_fresh.db` | `APP_DB_PATH` (`app/__init__.py:48–56`, `wsgi.py:11`) | business + system (87 tables) |
| `tracking` | `instance/ams_tracking.db` | `TRACKING_DB_PATH` (`app/__init__.py:78–82`) | Tasker, Payment Promises, Client Follow Up (11 tables) |
| (external) | Turso database over https (not a file here) | `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | ONE table, `sync_inbox`, for the offline-sync add-on (see 3a); **not** an ERP table, not in backups or wipes |

- Journal: WAL by default; `DELETE` forced on PythonAnywhere (`wsgi.py:41–49`), overridable via `SQLITE_JOURNAL_MODE`.
- Every connection: `PRAGMA foreign_keys=ON`, `busy_timeout=15000` (`app/__init__.py:275–290`).
- Retired files never opened: `ahmed_cement.db`, `ahmed_cement_v44.db` (`app/__init__.py:50–54`).
- The provided `old data bases/AMS_FULL_20261216-080313.amsdb` snapshot is tracked; cancellation regression tests copy it to a temporary database and never modify the original.

## 2. ERD (core business flow)

```mermaid
erDiagram
    client ||--o{ booking : "places"
    booking ||--|{ booking_item : contains
    booking ||--o{ booking_allocation : "allocated to sales"
    direct_sale ||--|{ direct_sale_item : contains
    direct_sale }o--|| direct_sale_draft : "held/resumed from"
    direct_sale ||--o| invoice : "generates"
    booking_allocation }o--|| booking_item : references
    booking_allocation }o--|| direct_sale_item : references
    direct_sale_item }o--|| material : "product"
    direct_sale_item }o--o{ grn_allocation : "costed from"
    grn ||--|{ grn_item : contains
    grn ||--o{ grn_charge : "charges"
    grn_item ||--o{ grn_allocation : "consumed by sales"
    grn_item ||--o{ cement_conversion_layer : "cost layers"
    cement_conversion ||--o{ cement_conversion_layer : layers
    entry ||--o{ grn_allocation : "legacy stock rows"
    pending_bill }o--o| direct_sale : "receivable of"
    pending_bill }o--o| booking : "receivable of"
    payment }o--|| client : "received from"
    payment ||--o{ waive_off : "settled by discount"
    material_return ||--|{ material_return_item : contains
    material_return }o--o| direct_sale : "source sale (booked return)"
    supplier ||--o{ grn : "supplies"
    supplier ||--o{ supplier_payment : "paid"
    grn ||--o{ supplier_payment : "paid via grn_id"
    delivery_person ||--o{ delivery_person_payment : "paid"
    delivery_person ||--o{ sale_delivery_persons : "assigned"
    direct_sale ||--o{ sale_delivery_persons : "delivered by"
    account ||--o{ account_transaction : "moves money"
    cash_flow_entry }o--|| account : "on account"
    cash_flow_entry }o--o{ cash_flow_category : "categorized"
    account ||--o{ account_reconciliation : "reconciled"
```

Full column lists per table: extract live with
`python -c "from app import create_app; … db.metadata.tables"` (see ledger) or
[`../SDLC/04_DATABASE_DESIGN.md`](../SDLC/04_DATABASE_DESIGN.md) §2.

## 3. Tables by domain (main DB — 87)

| Domain | Tables (count) |
|--------|----------------|
| Identity/config (9) | `user`, `user_login_session`, `settings`, `terms_and_conditions`, `sidebar_category`, `sidebar_item`, `system_lock`, `root_recovery_code`, `schema_version` |
| Masters (10) | `client`, `client_category`, `supplier`, `material`, `material_category`, `service`, `delivery_person`, `account`, `account_category`, `staff_email` |
| Sales/booking (16) | `booking`, `booking_item`, `booking_allocation`, `booking_allocation_repair_archive`, `direct_sale`, `direct_sale_item`, `direct_sale_draft`, `invoice`, `pending_bill`, `payment`, `waive_off`, `material_return`, `material_return_item`, `bill_counter`, `sale_delivery_persons`, `delivery_rent` |
| Stock/purchasing (9) | `entry`, `stock_adjustment`, `grn`, `grn_item`, `grn_allocation`, `grn_charge`, `cement_conversion`, `cement_conversion_layer`, `delivery`, `delivery_item`* |
| Delivery (2) | `delivery_person_payment`, `sale_delivery_persons` (listed above) |
| Accounts/cash (19) | `account_transaction`, `account_reconciliation`, `loan_party`, `loan_movement`, `cash_flow_entry`, `cash_flow_entry_audit`, `cash_flow_category`, `cash_flow_subcategory`, `cash_flow_party`, `cash_flow_difference_adjustment`, `cash_flow_reconciliation_audit`, `cash_day_account_position`, `cash_day_difference`, `cash_day_lock`, `cash_day_shift_close`, `cash_day_shift_close_position`, `fbm_cash_drawer_entry`, `fbm_cash_drawer_category`, `recon_basket` |
| Rentals FBM (3) | `fbm_client`, `fbm_rental`, `fbm_rental_item` |
| Notifications (3) | `follow_up_contact`, `follow_up_reminder`, `staff_email`* |
| Import/migration (6) | `import_upload`, `import_job`, `import_history_entry`, `migration_run`, `migration_row`, `migration_mapping` |
| Logs/audit (5) | `audit_log`, `accounting_audit_log`, `future_account_audit_log`, `activity_event`, `activity_session` |
| Backup/ops (6) | `daily_db_backup_settings`, `daily_db_backup_history`, `root_backup_settings`, `root_backup_email_history`, `tenant_wipe_backup_history`, `delivery`* |

\* counts overlap slightly; authoritative list is the metadata dump (VERIFIED, 2026-12-10).

**Tracking DB — 11 tables** (`__bind_key__='tracking'`, `models/{tasker,followup,payment_promise}.py`):

| Module | Tables |
|--------|--------|
| Tasker (6) | `tasker_task`, `tasker_item`, `tasker_event`, `tasker_deadline_reset`, `tasker_setting`, `tasker_cleanup_log` |
| Payment Promises (2) | `payment_promise`, `payment_promise_event` |
| Client Follow Up (3) | `client_followup_tab`, `client_followup_note`, `client_followup_event` |

Registry pinned by `tests/test_tracking_db.py::test_registry_matches_models`
against `full_db_sync/tracking.py::TRACKING_TABLES`. **Design rule:** no cross-bind
FKs; tracking rows name-snapshot masters (e.g. `client_name` not `client_id`).

### 3a. External store - Turso `sync_inbox` (not one of the 87 ERP tables)

Defined in `blueprints/offline_sync/schema.py` (locked with the owner, ADR-0007). It is a delivery inbox for entries typed on devices: **do not** add it to `full_wipe.py` and do not expect it in backups.

| Column | Meaning |
|--------|---------|
| `id` | server counter, never set by the device |
| `client_uuid` | the device's tag for the entry; `UNIQUE`, so a repeat send never makes a second row |
| `entity_type` | kind of entry, e.g. `payment_promise` |
| `payload` | the entry as JSON text (`CHECK json_valid`) |
| `created_by` | ERP user id, filled by the server from the login |
| `device_id` | which device/browser sent it (troubleshooting) |
| `created_at` / `updated_at` | when typed / last edited on the device (UTC text `YYYY-MM-DDTHH:MM:SS.mmmZ`) |
| `deleted_at` | set = deleted by the user; row kept |
| `received_at` | when the server got it (database default) |
| `status` | `pending` / `posted` / `rejected` (`CHECK`) |
| `status_note` | why it was rejected, or remarks |
| `posted_ref` / `posted_at` | the ERP's own reference and time once posted |

Index `idx_sync_inbox_status (status, entity_type, id)` serves the pending queue. Money inside `payload` is whole paisa (`amount_minor`). The edit rule is implemented in `blueprints/offline_sync/inbox.py` (build step 4) as one upsert: a repeat send changes nothing; an edit replaces the entry only when its `updated_at` is strictly newer, only while the row is `pending` or `rejected`, only for the user who first sent it and only for the same `entity_type`; a replaced `rejected` row goes back to `pending` and its note is cleared; a `posted` row is locked (the device is told `already_posted` with the ERP's reference); an older or same-time different edit is reported as a conflict and the server's copy is kept. After the ERP step, a verdict is written once, and only for a row that is still `pending` and owned by the same user. Every statement that touches the table carries the create-if-missing statements at its front, so an emptied or re-created database heals itself without a manual step. The payload is stored as canonical JSON (sorted keys, Urdu text readable), at most 8 KB.

## 4. Key invariants & money handling

- **Minor units:** money columns paired `*_minor` (int paisa) alongside float — e.g.
  `cash_flow_entry.amount_minor`, `account.balance_minor` (`models/cash.py`).
  `INFERRED:` minor columns are the precision-safe source; float columns legacy.
- **Idempotency:** mutating money APIs carry `idempotency_key` + payload hash
  (`payment`, `direct_sale`, `supplier_payment`, `cement_conversion`).
- **Void, don't delete:** `is_void` + `voided_by/at/reason` on business rows;
  `void_rebuild.py` rewrites derived balances after voids.
- **Bill numbers:** `manual_bill_no` + `auto_bill_no` + `bill_counter(namespace,count)`
  (`models/sales.py:194`); uniqueness enforced in billing service, collision page exists.
- **Optimistic concurrency:** `revision` columns (`cash_flow_entry`, `grn`, `account`).
- **Entry seq:** `entry_seq` on high-volume docs (`app/services/entry_seq.py`, migration 0016).
- **Booking cancellation:** `booking_item.qty` is current quantity; `cancelled_qty` is cumulative
  removed quantity, not subtracted again. Zeroed lines stay present. New `entry.type='CANCEL'`
  notes carry `booking_item_id=<id>` for exact revert; active `booking_allocation` rows are
  preserved even when a booked return offsets their historical gross quantity. No schema change.

## 5. Migrations

- **Mechanism:** numbered SQL files `app/migrations/0001…0018_*.sql`, applied on every
  boot by `app/services/auto_migrate.py` (idempotent; duplicate-column statements are
  re-run tolerated — see boot log). Gated by `MIGRATIONS_ALLOW_DESTRUCTIVE` (default off).
- **Baseline:** `schema.py::_bootstrap_database` → `create_all` → tracking migration →
  `_ensure_model_columns` → defaults/admin → backfills → indexes.
- **Catalog:** see `app/migrations/README.md`; highlights: 0003–0005 GRN landed cost,
  0006 daily recon counters, 0011 client ledger QR token, 0013 indexes, 0014 stock
  adjustment lost ledger, 0015 loan party two-way, 0017 activity log, 0018 bag→open cement.
- v44 SQL bundle is optional and **not in the repo** (`app/__init__.py:447` comment) —
  `UNVERIFIED:` whether production ships one.

## 6. Data lifecycle

| Stage | Mechanism |
|-------|-----------|
| Create | route → service → model insert (audit row via `utils/audit.py` / `activity_capture.py`) |
| Update | `revision` bump + audit before/after JSON |
| Soft delete | `is_void` (business), `is_active` (masters) |
| Hard delete | only explicit wipe flows with registry classification (`full_wipe.py`: BUSINESS/PRESERVED/TRACKING); unknown table → abort |
| Retention | temp files 24 h (`TEMP_RETENTION_SECONDS=86400`), import artifacts (`IMPORT_ARTIFACT_RETENTION_SECONDS`), backup keep-count (`BACKUP_RETENTION=3`) |
| Backup | single-file `.amsdb`/`.amsenc`; tracking tables folded in at backup, split on restore (`app/services/tracking_db.py`, `full_db_sync/`) |
| Health | pre/post-bootstrap drop-ratio guard + `health_snapshot.json` (`app/services/health.py`) |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Initial data-model doc from metadata dump (98 tables), migration list, lifecycle study | AI agent (Arena) | CHG-0001 |
| 2026-12-16 | Documented cancellation lot metadata and preserved active allocation history | AI agent (Arena) | CHG-0010 |
| 2026-12-22 | Documented external Turso table sync_inbox (section 1 row, new 3a) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | sync_inbox edit rule documented as implemented (step 4) | AI agent (Arena) | CHG-0021 |
