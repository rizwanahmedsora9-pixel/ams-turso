# DATABASE STORAGE AUDIT — AMS v6

> **LIVING DOCUMENT** — part of the Database Storage Optimization & Logging
> Elimination program (see [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md)).
> Status: **PHASE 1 COMPLETE — investigation only. No application code and no
> production data were changed.**
> Audit date: 2026-12-18 · Branch: `arena/62046501-amsv6`
> Evidence base: real production snapshot `old data bases/AMS_FULL_20261216-080313.amsdb`
> (25,075,712 B, exported 2026-12-16), read-only queries only.

---

## 0. Executive summary

**Measured on the real production snapshot, 86% of all row data — and ~75% of
the entire 25 MB database file — is logging, not business data.**

| Finding | Measured value |
|---|---|
| Database file size (snapshot 2026-12-16) | 25,075,712 B (25.1 MB) |
| Total row data (all 100 tables) | ~11.07 MB |
| `activity_event` heap + indexes | 7.15 MB + ~5.9 MB = **13.0 MB (52% of file)** |
| `audit_log` heap + indexes | 3.67 MB + 2.09 MB = **5.8 MB (23% of file)** |
| All business tables combined (entries, sales, bookings, payments, GRN…) | **~1.8 MB (7% of file)** |
| `audit_log` rows that are heartbeat telemetry | **16,480 of 19,724 (83.6%)** |
| Observed growth (36-day window) | audit_log 548 rows/day · activity_event 582 rows/day |
| Projected unbounded log growth | **~200–230 MB/year** (logs only) |
| Projected business growth | ~15 MB/year (healthy, justified) |

At the observed rate, an unmodified deployment exhausts a 500 MB lifetime
budget in roughly **2.5–3 years with logs alone**, before any business growth,
backups or imports. The single biggest contributor is the presence heartbeat:
one permanent `audit_log` row per browser tab per minute.

**Financial audit trails (`accounting_audit_log`, `cash_flow_entry_audit`,
`cash_flow_reconciliation_audit`) are healthy, small, and protected. They are
NOT part of any cleanup proposal.**

---

## 1. Architecture actually in use (correcting assumptions)

* Data store: **SQLite** (SQLAlchemy / Flask-SQLAlchemy), one main file
  `instance/ahmed_cement_v44_fresh.db` + one tracking file `instance/ams_tracking.db`
  (Tasker / Payment Promises / Client Follow Up, bind key `tracking`).
* The codebase contains **no PostgreSQL/Supabase adapter today**. The 500 MB
  lifetime budget requirement is applied here as the hard design constraint;
  every recommendation is engine-neutral (SQL written for both dialects where
  it matters), so it also holds if the store is later migrated to Supabase
  Postgres.
* File-based logs (`instance/logs/*.log`, `500-errors.jsonl`) are **bounded**
  (3 rotating files × 2 MB × 3 backups ≈ 24 MB max; error JSONL trimmed to
  200 records) and live on the app host, **not** inside the database.
* Background workers (auto-reconcile, backup worker) are **disabled** in the
  deployed WSGI process (`wsgi.py`); they run only from scheduled
  `tools/maintenance.py` or the local dev server.

---

## 2. Complete logging inventory

### 2.1 Persistent logging tables — main database

| Table | Purpose (as implemented) | Rows @2026-12-16 | Row bytes | Index bytes (dbstat) | Class | Retention today |
|---|---|---|---|---|---|---|
| `activity_event` | ORM capture engine (create/update/delete diffs for 18 models), login events, page-view buckets, error events | 16,307 | 7,147,520 | ~5,900,000 | B (CRUD) / C (login) / D (views) | `purge()` exists (views 30 d, events 365 d) but **not scheduled anywhere** |
| `audit_log` | Legacy free-text audit, 65 semantic call sites + 1 middleware hook | 19,724 | 3,670,016 | 2,092,800 | B (semantic) / D (`http.*` rows) | Opt-in `AMS_AUDIT_RETENTION_DAYS` (boot-time only, **off by default**) |
| `accounting_audit_log` | Structured financial audit, written in-transaction with financial mutations | 416 | 258,048 | ~150,000 | **A — permanent** | none (by design) |
| `cash_flow_entry_audit` | Before/after history of manual cash-flow rows | 58 | ~24,301 | small | **A — permanent** | none (by design) |
| `cash_flow_reconciliation_audit` | Physical-cash reconciliation change trail | 0 | 0 | small | **A — permanent** | none (by design) |
| `future_account_audit_log` | Registry-extensibility placeholder (test table) | 0 | 0 | tiny | F | harmless; candidate for removal at next schema change |
| `activity_session` | Per-tab presence (heartbeat **upsert**, UPDATE-in-place) | 25 | ~7,155 | small | D | purge 90 d (ended only) |
| `user_login_session` | One row per login; `last_seen_at` updated in place (300 s throttle) | 36 (34 never closed) | ~8,345 | small | C/E | **no purge** |
| `import_upload` / `import_job` / `import_history_entry` | Import pipeline state + per-event history with `status_snapshot` JSON | 0 | 0 | small | E | artifact files purged; **DB rows never purged** |
| `migration_run` / `migration_row` / `migration_mapping` | Legacy-template migration evidence (`data_json` = full row copy per row) | 0 | 0 | small | B (evidence) | none — burst risk during migrations |
| `daily_db_backup_history` (+settings) | One row per daily backup run | 0 | 0 | tiny | E | none (1 row/day) |
| `root_backup_email_history` | Root backup email log | 0 | 0 | tiny | E | **capped** `keep_history_count=200` (good) |
| `tenant_wipe_backup_history` | Legacy multi-tenant wipe log | 0 | 0 | tiny | E | unused in single-store mode |
| `booking_allocation_repair_archive` | Immutable evidence for removed derived allocations (up to 5 JSON snapshots/row) | 103 | 92,507 | small | B (evidence) | none — keep (wipable via wipe registry) |
| `follow_up_reminder` / `follow_up_contact` | Notification follow-ups (business) | 9 / 5 | ~1.5 KB | tiny | B | none (small) |
| `bill_counter` | Bill-number counters | 1,416 | 13,082 | tiny | E | tiny; bounded by bill count |
| `system_lock` | Cross-process mutex rows | 0 | 0 | tiny | E | TTL-based reclaim |
| `direct_sale_draft` | Saved form drafts | 1 | ~1.2 KB | tiny | E | single-row overwrite |
| `recon_basket` | Data Lab reconciliation scratch | 0 | 0 | tiny | E | manual |

### 2.2 Persistent logging tables — tracking database (`ams_tracking.db`)

| Table | Purpose | Rows @ snapshot | Class | Retention |
|---|---|---|---|---|
| `tasker_event` | Per-task event trail (transitions only: CREATED/SALE_OPEN/status/ALARM_ON-OFF/DEADLINE_RESET…) | 0 | B (tracking) | none defined |
| `tasker_deadline_reset`, `tasker_cleanup_log` | Deadline reset evidence, cleanup runs | 0 / 5 | B/E | none defined |
| `payment_promise_event`, `client_followup_event` | Per-item event trails (transitions only) | 0 | B (tracking) | none defined |

Alarm logging is **transition-gated** (`sync_alarms` / `sync_alarm` write
ALARM_ON/OFF only when the flag flips) — already the correct pattern.

### 2.3 Non-database logging (bounded, for completeness)

| Sink | Writer | Bound |
|---|---|---|
| `instance/logs/request.log` | `app/hooks.py::_log_request_summary` (one line/request) | 2 MB × 3 rotating |
| `instance/logs/server.log` | app `logging` INFO+ | 2 MB × 3 rotating |
| `instance/logs/errorlog.txt` | app `logging` WARNING+ | 2 MB × 3 rotating |
| `instance/logs/500-errors.jsonl` | `app/services/errors.py::_write_record` | trimmed to 200 records |
| `instance/health_snapshot.json` | `app/services/health.py` | single file |
| `instance/reconcile_backups/` | auto-reconcile DB copies | keep 3 |

None of these consume the database budget. ~20 bare `print()` calls exist in
services/blueprints; they go to process stdout only (no DB, no growth).

---

## 3. Complete write-path inventory (every DB write triggered by logging)

ID format: **W-nn**. “Writes/request” = permanent rows per triggering event.

| ID | Source file · function | Trigger / route | Target table | Rows per trigger | Duplicated? | Necessary? | Class | Proposed optimization | Business / security risk |
|---|---|---|---|---|---|---|---|---|---|
| W-01 | `app/hooks.py::_stamp_actor_on_crud` | **every** successful POST/PUT/PATCH/DELETE | `audit_log` (`http.<method>.<endpoint>`) | 1 | **Yes** — duplicates `activity_event` CRUD rows and semantic `audit_log` rows | **No** for technical/polling endpoints; marginal for business endpoints | D (technical) / B (business) | Skip technical endpoints (heartbeat, theme, acks) entirely; skip endpoints whose operation is already captured by `activity_capture`; keep semantic rows only | Low — `http.*` rows carry no unique data (path+status only) |
| W-02 | `app/blueprints/system/logs.py::activity_heartbeat` → `app/services/presence.py::record_heartbeat` | POST `/api/activity/heartbeat` every 60 s per visible tab | `activity_session` (UPSERT) + `user_login_session` (UPDATE mirror) | 0 new rows (updates only) | No | Yes (online-user feature) | D | Keep as-is (already the right pattern) | None |
| W-02b | *(same request falls through W-01)* | POST `/api/activity/heartbeat` | `audit_log` (`http.post.system.activity_heartbeat`) | **1 permanent row per tab-minute** | Yes (pure noise) | **No** | D | **Exclude from W-01** — this alone is 83.6% of `audit_log` | None |
| W-03 | `app/hooks.py::_capture_page_view` → `activity_capture.log_page_view` | authenticated HTML GET | `activity_event` (category `view`, bucketed per user+path+minute, 45 s client throttle) | ≤1/min/path | No (already aggregated) | Optional (usage analytics) | D | Keep buckets; optionally aggregate to hourly; skip `/favicon.ico` | None |
| W-04 | `app/services/activity_capture.py` ORM listeners (`_stage`/`_finalize`/`_on_commit`) | every ORM flush touching 18 audited models (max 60 events/request) | `activity_event` (create/update/delete with before/after/changed JSON) | 1 per changed row | Partly — mirrors W-01 for the same op; also logs **derived-state** updates | **Yes for genuine business changes**; **No for derived mirrors** | B | Keep CRUD capture; add derived columns (`Material.total`, `Account.balance/balance_minor`, bill-no normalization rewrites) to `_IGNORED_COLUMNS`; see S-004 | Medium if over-trimmed — before/after snapshots are the only reconstruction source after `void_purge` hard deletes |
| W-05 | `app/blueprints/auth.py::login` + `utils/sessions.py::open_login_session` + hook W-01 | POST `/login` | `audit_log` ×2 (`auth.login`, `http.post.auth.login`) + `activity_event` (login) + `user_login_session` (1 row) | 3 permanent + 1 session | **Yes** — 2 audit rows for one event | 1 audit + 1 activity is enough | C | Keep `auth.login` + activity login; suppress `http.post.auth.login` | None if one row kept |
| W-06 | `utils/sessions.py::close_login_session` + `app/hooks.py` logout branch | POST `/logout` | `audit_log` (`auth.logout`) + `activity_event` (logout) + session close | 2 permanent | Mild (audit + activity) | Yes (security) | C | Keep both (cheap, low-volume) or fold into activity only | Low |
| W-07 | `utils/accounting_audit.py::record_accounting_audit` (38 call sites) | financial mutations (payments, loans, transfers, edits, voids…) | `accounting_audit_log` | 1 per mutation | No | **Yes — protected** | A | **None. Never change.** | **Do not touch** |
| W-08 | `app/services/cash_flow_svc.py`, `app/blueprints/reports/cash.py` | cash-flow create/edit/void + recon changes | `cash_flow_entry_audit`, `cash_flow_reconciliation_audit` | 1 per change | No | **Yes — protected** | A | **None. Never change.** | **Do not touch** |
| W-09 | `blueprints/tasker/_common.py::log_event`, `blueprints/client_followup/_common.py::log_event`, `blueprints/tasker/api.py`, `blueprints/client_followup/api.py` | tracking transitions + alarm flips | `tasker_event`, `client_followup_event`, `payment_promise_event` (tracking DB) | 1 per transition | No | Yes (module feature) | B | Keep; define retention later (S-016) | None |
| W-10 | `app/services/import_jobs.py::create_history_entry` (+`misc_helpers.py::log_event`) | import pipeline events | `import_history_entry` (+`activity_event` import_export) | 1 per event | No | Yes during runs | E | Retention after run completion (S-011) | None |
| W-11 | `app/services/errors.py` (via `activity_capture.log_event`) | unhandled exception | `activity_event` (category `error`, traceback ≤ 4 KB) + `500-errors.jsonl` | 1 + file | File+DB overlap is intentional (UI vs diagnostics) | Yes | F→D | Keep; errors must stay rare | None |
| W-12 | `app/services/daily_backup.py`, `app/services/api.py::_cleanup_root_backup_history` | backup runs | `daily_db_backup_history`, `root_backup_email_history` | 1 per run | No | Yes | E | Root history already capped; cap daily history at 180 rows | None |
| W-13 | `utils/sessions.py::touch_login_session` | every request (300 s throttle) | `user_login_session.last_seen_at` UPDATE | 0 new rows | No | Yes | D | **Keep — correct lightweight pattern** | None |
| W-14 | `app/services/reconciliation.py::reconcile_account_balances` (auto-reconcile worker; dev/scheduled only) | account drift > tolerance | `account_transaction` (Adjustment rows) | 0 unless drift | No | Yes (integrity) | A/B | Keep — idempotent, business-critical | Do not disable |
| W-15 | `app/services/allocation_integrity.py` | allocation repair runs | `booking_allocation_repair_archive` | 1 per removed allocation | No | Yes (evidence) | B | Keep | Do not delete without approval |
| W-16 | `app/services/void_rebuild.py` (5 × `audit_log`, 3 × accounting audit), `grn_payments.py`, `supplier_ledger_shift.py`, `edit_policy.py`, `wipe.py`, `terms.py`, `sidebar.py`, `tenants.py`, `daily_backup.py` settings, `import_export` pages | named admin/financial operations | `audit_log` (semantic actions: `account.transaction.*`, `cash_flow.*`, `grn.*`, `export.*`, `data.wipe.*`, `tenant.*`, `auth.*`, `loan.*`, `supplier.*`) | 1 per operation | No | Yes | A/B/C | Keep all | None |

---

## 4. Duplicate logging findings

| Dup ID | What duplicates what | Measured volume | Verdict |
|---|---|---|---|
| DUP-1 | `audit_log.http.post.system.activity_heartbeat` duplicates nothing — it records only “a heartbeat happened” | 16,480 rows / 2.7 MB heap (83.6% of `audit_log`) | **Delete-worthy class D.** The presence UPDATE already carries the same information |
| DUP-2 | `audit_log.http.post.*` vs `activity_event` create/update rows for the same business POST (e.g. `http.post.sales.add_direct_sale` + `create:DirectSale` + `create:Entry` ×N …) | ~2,400 `http.post.*` non-heartbeat rows in 36 d | `activity_event` rows carry strictly more data (payloads, diffs). `http.*` rows are redundant |
| DUP-3 | Login triple-write: `audit_log.auth.login` + `audit_log.http.post.auth.login` + `activity_event` login | 36 + 40 + 34 rows | Root cause: hook skip-list uses `'login'/'logout'` but real endpoints are `'auth.login'/'auth.logout'` — the skip never matches (S-003) |
| DUP-4 | Logout double-write: `audit_log.auth.logout` + `activity_event` logout (+ dead hook branch) | 4 + 4 rows | Acceptable (security), but the hook branch for logout is unreachable for endpoint `'logout'` and redundant with `close_login_session` |
| DUP-5 | ORM capture logs **derived-state** changes that authoritative records already cover: `update:Material` `total` (1,438 rows), `update:Account` `balance/balance_minor` (505), `update:PendingBill` `amount` payment reductions (766), `update:Entry` `bill_no/source_bill_no` normalization rewrites (908 of 1,427) | ~3,600 rows / ~1.1 MB of `activity_event` (22%) | Derived mirrors are rebuildable (`_rebuild_material_totals`, ledger sums). Logging them buries real edits (S-004) |
| DUP-6 | One business POST → N ORM-captured rows (write amplification): measured **~7 `activity_event` rows per direct sale** (`/add_direct_sale` = 6,258 rows for 893 `create:DirectSale`) | avg 400–600 B/row | Each row is individually meaningful (per-entity audit) — **keep**, but expect volume; fix S-004 to cut the noise share |

---

## 5. Storage contributors & growth estimates

Measured 36-day window (2026-11-10 → 2026-12-16) from the production snapshot:

| Contributor | Rows/day | Bytes/day (heap+index) | 1-year projection | 3-year projection |
|---|---|---|---|---|
| `audit_log` (as-is) | 548 | ~148 KB | ~54 MB | ~162 MB |
| `activity_event` (as-is, no purge) | 582 | ~465 KB | ~170 MB | ~510 MB |
| `activity_event` (with 30/365-day purge) | 582 | steady-state ~12 KB/day net after year 1 | ~12 MB steady | ~12 MB steady |
| Business rows (entries, sales, bills, payments…) | ~85 | ~40 KB | ~15 MB | ~45 MB |
| Tracking events (if modules adopted) | usage-dependent | small today | <5 MB est. | <15 MB est. |
| Import/migration bursts | burst | `migration_row.data_json` can reach KB/row | event-driven | event-driven |

**Conclusion:** with current behaviour the two log tables exceed the business
data volume within the first year and dominate the 500 MB budget within
~3 years. With the fixes in
[STORAGE_OPTIMIZATION_PLAN.md](STORAGE_OPTIMIZATION_PLAN.md) logging drops to
a bounded ~15–25 MB steady state and the budget supports **decades** of
business growth.

### 5.1 Index storage detail (dbstat, snapshot)

| Object | Bytes |
|---|---|
| `activity_event` heap | 7,147,520 |
| `ix_activity_event_user_time` | 765,952 |
| `ix_activity_event_cat_time` | 729,088 |
| `ix_activity_event_occurred_at` | 643,072 |
| `ix_activity_event_sid` **(duplicate pair)** | 512,000 |
| `ix_activity_event_session_sid` **(duplicate pair)** | 512,000 |
| `ix_activity_event_ip` | 397,312 |
| `ix_activity_event_action` | 352,256 |
| `ix_activity_event_result` | 286,720 |
| `ix_activity_event_module` | 274,432 |
| `ix_activity_event_entity` | 274,432 |
| `ix_activity_event_username` | 270,336 |
| `ix_activity_event_category` | 245,760 |
| `ix_activity_event_entity_type` | 237,568 |
| `ix_activity_event_bucket_minute` **(duplicate pair)** | 237,568 |
| `ix_activity_event_bucket` **(duplicate pair)** | 237,568 |
| `ix_activity_event_entity_id` | 172,032 |
| `ix_activity_event_user_id` | 155,648 |
| `audit_log` heap | 3,670,016 |
| `sqlite_autoindex_audit_log_1` (PK) | 987,136 |
| `ix_audit_log_timestamp` | 774,144 |
| `ix_audit_log_username` | 331,776 |

`activity_event` carries **16 named indexes** (18 index objects incl. dupes)
for a 16K-row table — every extra index multiplies write cost on the busiest
writer and costs ~35% of the table’s total footprint. Two **duplicate index
pairs** (`sid`, `bucket`) are confirmed artifacts of migration `0017` creating
indexes that the model’s `index=True` also creates (S-008).

---

## 6. Risk classification of every logging category

| Class | Tables / rows | Policy | In cleanup proposals? |
|---|---|---|---|
| **A — Financial audit** | `accounting_audit_log`, `cash_flow_entry_audit`, `cash_flow_reconciliation_audit`, `account_reconciliation`, `booking_allocation_repair_archive` (evidence) | Permanent. Never trimmed by automation. | **Never** |
| **B — Business audit** | `activity_event` create/update/delete rows; semantic `audit_log` rows; tracking events; `migration_*` | Permanent or justified retention (≥ 1 year); snapshots kept for reconstruction | Only derived-noise rows (S-004 class) after owner approval |
| **C — Security audit** | login/logout rows (`activity_event` category `login`, `auth.*` audit rows), `user_login_session`, permission changes | Protected long-term retention | Only expired session rows > 90 days (non-active) |
| **D — Operational telemetry** | `http.post.*` audit rows (esp. heartbeats), page-view buckets, `activity_session` | Minimize / aggregate; never permanent per-event rows | **Yes — primary target** |
| **E — Temporary operational** | import rows, backup history, drafts, `system_lock`, counters | Explicit lifecycle + bounded retention | Yes, with previews |
| **F — Debug** | error events, file logs | Bounded; not permanent DB rows | file logs self-bound |

---

## 7. Issue register

### S-001 · CRITICAL — Heartbeats write permanent `audit_log` rows

* **Module:** System / Logs · **File & function:** `app/hooks.py::_stamp_actor_on_crud`
  (triggered by POST `/api/activity/heartbeat`, `app/blueprints/system/logs.py::activity_heartbeat`)
* **Current behaviour:** every 60 s, each visible browser tab POSTs a presence
  heartbeat. The presence write itself is a correct upsert (no insert), but the
  generic mutating-request hook then inserts `audit_log(action='http.post.system.activity_heartbeat')`.
* **Root cause:** `_stamp_actor_on_crud` has no exclusion for technical/polling
  endpoints; its skip-list covers only `/static` and `/import_export/jobs/`.
* **Proposed solution:** exclude presence/theme/ack technical endpoints (a
  small allow-list like `_TECHNICAL_POST_ENDPOINTS`) from the `audit_log`
  write. Keep the presence upsert untouched.
* **Storage impact:** −16,480 rows / −2.7 MB per 36 days ≈ **−45 MB/year**; removes 83.6% of `audit_log` growth.
* **Business risk:** None. Heartbeat rows carry no business/security content.
* **Verification:** `tools/logs_selfcheck.py`; a scripted 3-beat session asserts 0 new `audit_log` rows and correct presence states.

### S-002 · HIGH — Generic `http.*` audit rows duplicate activity capture

* **Module:** System / Logs · **File & function:** `app/hooks.py::_stamp_actor_on_crud`
* **Current behaviour:** every successful mutating request inserts `http.<method>.<endpoint>` with `path=` and `status=` only — the same operation is already captured by `activity_capture` with full payloads, or by a semantic `audit_log` row (`auth.login`, `account.transaction.*`, `export.*`, …).
* **Root cause:** layered logging (old hook + new ORM capture) never de-duplicated after the Logs redesign.
* **Proposed solution:** restrict `_stamp_actor_on_crud` to (a) flash-tagging (keep), and (b) `audit_log` rows **only** for endpoints with no other audit coverage; prefer removing the `http.*` write entirely once S-003 is fixed and semantic coverage is confirmed (list in §3 W-16).
* **Storage impact:** −~25 rows/day ≈ −2.5 MB/year today; grows with traffic.
* **Business risk:** Low. Audit history for business ops remains in `activity_event` + semantic rows. Verification step must confirm zero business endpoint loses its only audit row.
* **Verification:** before/after row-count diff per endpoint over a test day; suite + self-check.

### S-003 · MEDIUM — Login/logout multi-write (skip-list endpoint mismatch)

* **Module:** Auth · **Files:** `app/hooks.py::_stamp_actor_on_crud` (skip-list `('login','logout','static')`), `app/blueprints/auth.py` (blueprint name `auth`), `utils/sessions.py::{open,close}_login_session`
* **Current behaviour:** login writes `audit_log.auth.login` + `audit_log.http.post.auth.login` + `activity_event` login (3 rows); the skip-list never matches because Flask endpoints are `auth.login` / `auth.logout`.
* **Root cause:** endpoint namespacing introduced after the skip-list was written.
* **Proposed solution:** match on both `endpoint` and `endpoint.rsplit('.',1)[-1]`; drop the duplicate `http.post.auth.*` write; keep the semantic + activity rows.
* **Storage impact:** small today (~80 rows/36 d) but prevents future duplication on a high-frequency auth surface.
* **Business risk:** Low; security history preserved (2 rows/login remain).
* **Verification:** self-check asserts exactly one `audit_log` + one `activity_event` per login/logout.

### S-004 · MEDIUM — ORM capture logs derived-state and normalization updates

* **Module:** Sales / Masters / Accounts · **File & function:** `app/services/activity_capture.py::_stage_one` (+ `_IGNORED_COLUMNS`)
* **Current behaviour:** every ORM update to `Material.total` (1,438 rows), `Account.balance/balance_minor` (505), `PendingBill.amount` payment reductions (766), and `Entry.bill_no/source_bill_no` normalization rewrites (908) produces an `update:*` activity row. Measured **~22% of `activity_event` rows** are these system-generated changes.
* **Root cause:** `_IGNORED_COLUMNS` covers timestamps/keys but not derived mirror columns; the bill-identity normalizer (`models/events.py::_normalize_bill_identities`) dirties rows during the same flush as the real edit, and the diff captures its rewrite.
* **Proposed solution:** add derived mirrors (`total` on Material; `balance`, `balance_minor` on Account; normalization-only `bill_no`/`source_bill_no`/`auto_bill_no`/`manual_bill_no` changes where the entity’s *other* fields didn’t change) to the ignore rules — **keep them in create snapshots and keep every genuinely edited field**. `PendingBill.amount` reductions are payment evidence → keep (or fold into the payment’s own event).
* **Storage impact:** −~3,600 rows / −1.1 MB per 36 days ≈ **−11 MB/year**; also removes noise from the Logs UI.
* **Business risk:** Medium if over-trimmed. Safeguard: only suppress a diff whose changed-field set is a subset of the derived-mirror set; any accompanying real field change still logs the full diff. Reconstruction of real changes remains complete (`void_purge` hard deletes keep their before/after snapshots).
* **Verification:** fixture test — saving a sale logs the sale/payment/entry rows but not the `Material.total` mirror flip; a genuine `Material` rename still logs.

### S-005 · HIGH — Write amplification: one business action = up to ~10 activity rows

* **Module:** Sales · **File & function:** `app/services/activity_capture.py` (by design)
* **Current behaviour:** `/add_direct_sale` produced 6,258 `activity_event` rows for 893 sales (~7 rows/sale: DirectSale + Entry×N + PendingBill + Invoice + AccountTransaction + Account update + Material update). Each row 400–600 B.
* **Root cause:** per-row ORM capture of a multi-row business transaction.
* **Proposed solution:** **Phase 2 decision item.** Options: (a) keep per-row capture (max reconstruction value) and rely on S-004 + retention to bound growth; (b) collapse same-request same-entity-type creates into one summary row with an items array. Recommendation: **(a)** — per-row capture is the audit value; bound it with retention rather than losing granularity. Documented so future reviewers don’t “optimize” it away.
* **Storage impact:** with S-004 + retention, remaining CRUD rows ≈ 250/day ≈ 45 MB/yr raw, bounded to ~35 MB steady state by the 365-day window.
* **Business risk:** Option (b) would weaken per-row reconstruction; not recommended.
* **Verification:** row-count-per-route report in the Logs UI remains consistent.

### S-006 · HIGH — Retention purge exists but is not scheduled

* **Module:** Operations · **Files:** `app/services/activity_capture.py::purge`, `tools/maintenance.py purge-logs`
* **Current behaviour:** `purge-logs` (views 30 d / events 365 d / sessions 90 d) is implemented and self-checked, but **no cron/scheduler line references it** (DEPLOY_PA.md documents only `backup-daily`). In production the tables grow unbounded.
* **Root cause:** retention shipped with the Logs redesign; scheduling never landed.
* **Proposed solution:** add `purge-logs` to the documented maintenance schedule (or run it from the daily backup task), and/or at-boot pruning (see S-018). **Deletion of rows is PHASE 5 and requires owner approval** — until then this is a scheduling recommendation only.
* **Storage impact:** bounds steady state at ~15–25 MB instead of hundreds.
* **Business risk:** purge defaults keep non-view events 365 days and never touch financial audit tables. Preview + approval flow per [DATABASE_CLEANUP_HISTORY.md](DATABASE_CLEANUP_HISTORY.md).
* **Verification:** run `purge-logs --events-days 365 --views-days 30 --sessions-days 90` against a copy; row counts match preview; suite green.

### S-007 · MEDIUM — `audit_log` retention off by default and boot-time only

* **Module:** System · **File & function:** `app/services/schema.py::_ensure_audit_log_retention`
* **Current behaviour:** `AMS_AUDIT_RETENTION_DAYS` unset → rows kept forever; even when set, pruning runs only at process boot.
* **Root cause:** deliberate opt-in (AUDIT-115) never given a default or a schedule.
* **Proposed solution:** after S-001/S-002/S-003 remove the noise, set a documented retention (e.g. 365 days) for the **remaining technical** rows only; semantic business/security rows stay permanent. Owner approval required for enabling.
* **Storage impact:** caps `audit_log` at a few MB steady state.
* **Business risk:** medium — never prune semantic rows (`auth.*`, `account.*`, `data.wipe.*`, `export.*`, `tenant.*`). Implementation must filter `action LIKE 'http.%'` only.
* **Verification:** dry-run count query reviewed before enabling.

### S-008 · MEDIUM — Duplicate & excess indexes on `activity_event`

* **Module:** System · **Files:** `app/migrations/0017_activity_log.sql`, `models/activity.py`
* **Current behaviour:** duplicate index pairs `ix_activity_event_sid` ≡ `ix_activity_event_session_sid` (512 KB each) and `ix_activity_event_bucket` ≡ `ix_activity_event_bucket_minute` (238 KB each); 16 named indexes total on one table.
* **Root cause:** migration 0017 pre-creates indexes; `db.create_all()`/model `index=True` creates them again under generated names.
* **Proposed solution:** drop the duplicates (`ix_activity_event_sid`, `ix_activity_event_bucket`) in a reviewed maintenance step; evaluate `result`/`module`/`entity_type`/`entity_id`/`user_id`/`ip` indexes against real Logs-tab queries before touching them (**never drop on statistics alone** — check the query plans of `app/services/activity_queries.py` first).
* **Storage impact:** −~750 KB immediately + faster writes on the busiest writer.
* **Business risk:** low for the true duplicates; medium for any additional drops → do duplicates only in Phase 3.
* **Verification:** Logs tab filters still return identical results; `EXPLAIN QUERY PLAN` before/after.

### S-009 · LOW — Dead columns populated never (`request_id`, `status_code`) and always (`duration_ms`)

* **Module:** System · **File & function:** `app/services/activity_capture.py::_on_commit`, `_request_id()`
* **Current behaviour:** measured 0/9,813 non-view rows have `request_id` or `status_code`; `g.ams_request_id` is never assigned; `status` is stamped in `after_request` but rows are written at `after_commit` (usually earlier).
* **Root cause:** hooks wired in the wrong order / reference never set.
* **Proposed solution:** Phase 2 choice: either wire `g.ams_request_id` in `_request_log_start` and stamp status correctly, or stop copying the empty values into rows. No schema change needed.
* **Storage impact:** trivial bytes/row; cleanliness.
* **Business risk:** none.
* **Verification:** new rows show status 200/302 as appropriate.

### S-010 · LOW — Page-view bucketing barely aggregates; favicon counted

* **Module:** System · **File & function:** `app/hooks.py::_capture_page_view`, `activity_capture.log_page_view`
* **Current behaviour:** 6,494 view rows for 6,747 hits (~1 hit/row); `/favicon.ico` (103 hits) passes the path filter.
* **Root cause:** minute buckets + 45 s throttle still yield ~1 row per page-minute; favicon isn’t under `/static`.
* **Proposed solution:** skip extension-only paths (`/favicon.ico`, `/robots.txt`); optionally aggregate per hour. Low priority.
* **Storage impact:** −2–4% of view rows; aggregation −60% of view rows if adopted.
* **Business risk:** none (views are D-class).
* **Verification:** self-check view assertions updated.

### S-011 · LOW — `import_history_entry` / `migration_row` have no retention

* **Module:** Import/Export · **Files:** `app/services/import_jobs.py::create_history_entry`, `models/migration.py`
* **Current behaviour:** 0 rows today; each import event stores `status_snapshot` JSON; each migrated row stores `data_json` (full row copy) — burst growth during large migrations.
* **Root cause:** evidence tables designed for one-time pipelines; no lifecycle.
* **Proposed solution:** define lifecycle: import history prunable after N days (evidence for completed runs); migration rows kept until owner confirms migration accepted, then prunable to mapping-only. **Any deletion is Phase 5 + approval.**
* **Storage impact:** bounds worst-case burst (a 20K-row legacy migration ≈ 10–20 MB if left in place).
* **Business risk:** migration evidence is one-time-use; confirm before pruning.
* **Verification:** preview counts; app import screens unaffected.

### S-012 · LOW — Session rows never expire end-to-end

* **Module:** Auth · **Files:** `utils/sessions.py`, `app/services/activity_capture.py::purge`
* **Current behaviour:** 36 `user_login_session` rows (34 `ended_at IS NULL` — browsers closed without logout); `activity_session` similar. Purge removes only *ended* `activity_session` rows > 90 d; **`user_login_session` has no purge at all**.
* **Root cause:** sessions close only on explicit logout; no expiry sweep.
* **Proposed solution:** treat rows with `last_seen_at` older than 45 min as expired (that’s already the UI rule) in the purge: mark `ended_at` after 7 days stale, delete ended rows after 90 days. Never touch active sessions.
* **Storage impact:** tiny (~1 KB/day) but keeps C-class table tidy and the Users tab honest.
* **Business risk:** low — session rows are security diagnostics; keep ≥ 90 days.
* **Verification:** sessions page shows correct ONLINE/OFFLINE; stale rows swept.

### S-013 · INFO — `future_account_audit_log` placeholder table

* **Module:** System · **File & function:** `models/core.py::FutureAccountAuditLog`
* **Current behaviour:** 0 rows, exists to test wipe-registry extensibility.
* **Proposed solution:** keep until the next schema cleanup; then remove with a migration. Not a storage concern.

### S-014 · INFO — Tracking-module event tables lack a retention definition

* **Module:** Tasker / Payment Promises / Client Follow Up (tracking DB)
* **Current behaviour:** transition-gated writes (good), near-zero rows today.
* **Proposed solution:** document lifecycle in LOGGING_POLICY (events follow their parent item; deleted with the item); revisit if modules go into heavy use.

### S-015 · INFO — Healthy patterns already in place (do not “optimize”)

* Presence heartbeat = upsert/UPDATE-in-place (no inserts) — **correct**.
* `touch_login_session` 300 s throttle UPDATE — **correct**.
* Alarm events transition-gated — **correct**.
* File logs rotating & bounded; error JSONL trimmed to 200 — **correct**.
* `root_backup_email_history` capped at 200 — **correct**.
* Financial audit rows written **in the same transaction** as the mutation (`record_accounting_audit`) — **correct, protected**.
* Auto-reconcile adjustments idempotent, only on drift — **correct, protected**.

---

## 8. Storage control thresholds (design input for Phase 6)

For the 500 MB lifetime budget: **300 MB warning · 350 MB archive review ·
400 MB high-priority · 425 MB critical.** Monitoring must report size +
monthly growth + top-growing tables without writing a DB row per check
(file snapshot or on-read computation). See
[STORAGE_OPTIMIZATION_PLAN.md](STORAGE_OPTIMIZATION_PLAN.md) §Phase 6.

---

## 9. Method & evidence

* All measurements come from read-only SQL against
  `old data bases/AMS_FULL_20261216-080313.amsdb` (production export,
  2026-12-16): per-table `COUNT(*)`, `SUM(LENGTH(col))`, `dbstat` page totals,
  per-day/per-action/per-field breakdowns of `audit_log` and `activity_event`.
* Every write path in §3 was traced: frontend trigger → Flask route → service
  function → model/SQL write. No table or writer is listed from its name alone.
* No production data was modified; the snapshot was opened
  `file:…?mode=ro`. No application code was changed in Phase 1.

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Document created — Phase 1 logging & storage investigation complete (S-001…S-015 issue register, measured 25.1 MB production snapshot) · arena/62046501-amsv6 · (initial)
