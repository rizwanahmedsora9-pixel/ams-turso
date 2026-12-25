---
title: SRS — Functional and Non-Functional Requirements
doc_version: 1.0.10
last_updated: 2026-12-24
owner: UNVERIFIED
status: living
update_triggers: requirement change (new/changed FR or NFR)
---

# 05 · SRS — Functional & Non-Functional Requirements

IDs: FR-xxx functional, NFR-xxx non-functional. Traceability matrix:
[REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md). Status: `Implemented`,
`Partial`, `Planned`, `Disabled`.

## 1. Functional requirements

### Authentication & authorization
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-001 | Users log in with username/password; hashes via Werkzeug | Implemented | `auth.py:77,101` |
| FR-002 | Failed logins throttled 5/15 min per (ip,username) | Implemented | `login_throttle.py` |
| FR-003 | Role `admin`/`root` bypasses permission flags; others checked per endpoint via `ENDPOINT_PERMISSION_MAP` | Implemented | `permissions.py:93`, `constants.py:216` |
| FR-004 | Admin manages users & 30+ `can_*` flags | Implemented | `users_settings.py` |
| FR-005 | Read-only accounts cannot mutate (POST blocked) | Implemented | `hooks.py:476` |
| FR-006 | All mutations require valid CSRF token | Implemented | `hooks.py:367` |

### Sales & bookings
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-010 | Direct sale with items, discount, driver, payment method/account; auto+manual bill no | Implemented | `_direct_sales_add_direct_sale.py` |
| FR-011 | Hold/resume sale drafts | Implemented | `_direct_sales_hold*.py`, `drafts.py` |
| FR-012 | Booking with items & per-item rate; edit modal; remaining cancellation and exact-lot revert | Implemented | `bookings.py`, `booking_cancel.py`, `booking_cancel_plan.py` |
| FR-013 | Booking allocation FIFO by date_posted | Partial | `sales_core.py`; `booking_fifo.py` planner not wired (plan doc) |
| FR-014 | Payments CRUD against bills; methods cash/bank | Implemented | `payments.py`, `payments_crud.py` |
| FR-015 | Material returns; booked returns restore availability (aggregate) and returned quantity is cancellable without deleting active sale allocations | Implemented (exact per-allocation links Planned) | `returns.py`, `booking_cancel_plan.py`, `test_booking_cancellation.py`, plan doc |
| FR-016 | Void/delete/unvoid any transaction with rebuild of derived state | Implemented | `_bills_void_transaction.py`, `void_rebuild.py` |
| FR-017 | Waive-off settles receivable via discount | Implemented | `waive.py` |
| FR-018 | Invoice PDF/HTML download incl. Urdu layout | Implemented | `_bills_download_invoice.py` (1021 lines) |
| FR-019 | Public bill verification by signed token (+PDF) | Implemented | `_bills_verify.py` |

### Purchasing & stock
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-020 | GRN wizard: items, charges, landed cost, payment type | Implemented | `ops/grn.py`, `grn_costing.py` |
| FR-021 | GRN edit re-costs consuming sales; expense floor = paid amount | Implemented | `grn_edit.py`, EDIT_POLICY |
| FR-022 | GRN cancel with reversals | Implemented | `grn_cancel.py` |
| FR-023 | Stock summary + physical count | Implemented | `inventory/stock.py` |
| FR-024 | Lost-ledger adjustments w/ cost value | Implemented | `stock_adjustments.py` |
| FR-025 | Cement conversion bag↔kg with cost layers + reverse | Implemented | `cement_conversion.py`, tests |
| FR-026 | Dispatch/receiving entries; import dispatch XLSX | Implemented | `_dispatch_*.py` |
| FR-027 | Negative stock blocked unless setting allows | Implemented | `models/core.py:116` |

### Ledgers & finance
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-030 | Client ledger page ordered with pending amounts | Implemented | `tests/test_client_ledger_row_order.py`, `_client_client_ledger.py` |
| FR-031 | Public client-ledger QR page (signed token) | Implemented | `_client_ledger_qr.py:362` |
| FR-032 | Financial ledger per client | Implemented | `_client_financial_ledger.py` |
| FR-033 | Decision ledger with time filter/categories | Implemented | `decision_ledger.py`, tests |
| FR-034 | Supplier ledger, payments, ledger shift | Implemented | `supplier_ledger_shift.py` |
| FR-035 | Delivery-person ledger, pay, waive, void | Implemented | `ledgers/delivery_person.py` |
| FR-036 | Accounts: CRUD, transfers, reconcile, loans | Implemented | `blueprints/accounts/*` |
| FR-037 | Cash flow entries with categories/audit/revision | Implemented | `cash_flow_svc.py` |
| FR-038 | Daily reconciliation + difference resolution + day lock | Implemented | `reports/cash.py`, `cash_day_recon.py` |
| FR-039 | P&L with transaction drill-down, PDF/Excel export | Implemented | `profit_loss.py`, exports |
| FR-040 | Pending bills CRUD + import/export | Implemented | `misc/pending.py` |

### Tracking modules
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-050 | Tasker tasks: stages, deadlines, reset, alarms, cleanup, two-card open | Implemented | `blueprints/tasker/*`, FIXES-2026-11-23/29 |
| FR-051 | Payment promises CRUD + siren alarm | Implemented | `payment_promises.py`, tests |
| FR-052 | Client follow-up tabs/notes/events + alarm | Implemented | `client_followup/*`, tests |
| FR-053 | Tracking data physically separated; backup merges, restore splits | Implemented | `tracking_db.py`, `test_tracking_db.py` |

### System
| ID | Requirement | Status | Evidence |
|----|-------------|--------|----------|
| FR-060 | XLSX import/export (masters, transfers, full-raw) w/ preview & progress jobs | Implemented | `blueprints/import_export/*` |
| FR-061 | Full-DB `.amsdb` snapshot export/import + status | Implemented (2 tests fail on missing fixture) | `_pages_full_db.py`, `full_db_sync/` |
| FR-062 | Auto schema migrations on boot | Implemented | `auto_migrate.py` |
| FR-063 | Daily backup w/ email + history; root backup settings | Implemented | `daily_backup.py`, `auth.py:279+` |
| FR-064 | Integrity system report (4 detector families) | Implemented | `_wipe_system_report.py` |
| FR-065 | Classified data wipes w/ preview | Implemented | `full_wipe.py` |
| FR-066 | Notifications: due bills, reminders, severity, contact log | Implemented | `notifications.py` |
| FR-067 | Logs center: server/errors/users/import/activity tabs | Implemented | `system/logs.py` |
| FR-068 | Sidebar customization persisted | Implemented | `sidebar_nav.py` |
| FR-069 | Activity log + presence heartbeat | Implemented | `activity_capture.py` |
| FR-070 | Legacy migration wizard from old spreadsheets/DB | Implemented | `migration.py`, `legacy_migration.py` |
| FR-071 | Multi-tenant admin | **Disabled** | `permissions.py:78` (404) |
| FR-072 | Staff can enter a payment promise on a device while offline; it is queued on the device with a client-generated tag and synced when back online (automatic on the `online` event, plus a Sync Now button); a repeat send never duplicates | Implemented (server: step 4; device: step 5); not yet run live on PythonAnywhere (step 6) | ADR-0007 |
| FR-073 | Turso connection layer: settings from `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN`, thread-free https client (`execute`, `batch`, safe close), dormant when unset | Implemented; live check passed 2026-12-22 | `blueprints/offline_sync/{config,db,local_db}.py`, tests |
| FR-074 | `sync_inbox` table (14 columns) created if missing, idempotently and in one transaction; connectivity self-check tool (asks for the address and the token in hidden prompts; since CHG-0021 also tries the sync commands on marked test rows) | Implemented; live check passed 2026-12-22 (the 5-step version) | `schema.py`, `tools/turso_check.py`, tests |
| FR-075 | `POST /api/sync` takes up to 25 entries from a signed-in user: each is checked (id, kind, contents, times, size) and a damaged one is refused alone; the rest are saved in Turso in one round trip; a repeat send leaves one row; the newest edit wins only while the entry is `pending` or `rejected`; an entry already added to the ERP is locked; nobody can change another user's entry; the answer lists `synced_uuids`, `conflicts`, `errors` and a per-entry verdict; Turso unreachable or not set up gives HTTP 503 and every entry stays on the device. `GET /api/sync/hello` gives the signed-in user, a fresh form token and the server time | Implemented (proven on SQLite and a fake; step 5 of `tools/turso_check.py` tries the Turso commands on a live database: KI-021 stays open until the owner has run it) | `routes/sync_api.py`, `inbox.py`, tests |
| FR-076 | Waiting entries are added to the ERP inside the same request (no button, no background job). The pilot handler creates a real payment promise under the ERP's own rules (admin only, same limits) with the device's id in its history row; a promise that reaches the server after its due time is accepted and shown overdue (judged by the time typed on the device); an entry the ERP refuses is marked `rejected` with the reason in plain words | Implemented | `posting.py`, `handlers/`, tests |
| FR-077 | A backup file (SQLite) can be copied from the command line into a NEW Turso database that holds nothing but this file's tables (the add-on's `sync_inbox` may already be there - one database, ADR-0009): the file is opened read-only; the tool refuses any other table, or a table with more rows than the file; with the owner's explicit `--reset` it first drops this file's tables and views (never `sync_inbox`, never another table) and copies everything again; its exact commands are rehearsed on test tables first; tables, rows (in all-or-nothing groups, sent with the link check switched off for that request), indexes, views, triggers and AUTOINCREMENT counters are copied; the copy is then proven by reading EVERY row back and comparing it value by value (names, counts, kinds of values, lengths and totals are only a shortcut: a difference in the sums alone does not fail the copy - CHG-0026); running it again carries on where it stopped | Implemented on the fake Turso; first real run 2026-12-24 copied all rows but stopped at step 6 on sums - fixed by CHG-0026, owner's re-run pending (KI-023) | `tools/turso_import.py`, `db.py` (`batch(setup=)`), tests |
| FR-078 | Device side of the add-on (only when the add-on is set up and a user is signed in): the layout loads the queue and the badge; `/sw.js` keeps a fixed shell of the add-on's own pages so they open with no signal and the app can be installed (Android Chrome "Install app", iPhone/iPad Safari "Add to Home Screen", computer Chrome/Edge); `/offline`, `/offline/promise` and `/offline/outbox` let staff type a payment promise, see what waits, needs fixing or was answered, and press Sync Now; the badge says `Online`, `Offline (Queued: N)` or `Syncing...`; entries are sent when the browser comes online, when a page opens, when a tab becomes visible again, right after saving and on Sync Now, and after a failure the waiting time grows from 30 s to 5 min; the ERP's own pages load none of this for a visitor who is not signed in, or when the add-on is off | Implemented and tested (`test_offline_sync_pwa`, `_js_contract`, `_browser` and `tests/js/offline_*.js`); live run pending (step 6) | `routes/pages.py`, `static/*`, `templates/offline_sync/*`, `templates/layout.html` (2 lines) |
| FR-079 | Two read-only helpers for going live. `tools/pa_where.py` (standard library only, no virtualenv needed, no network): finds the web app's WSGI file and the live folder, reports each of the two Turso settings as set / not set / empty / set by a formula and never shows a value (the token only by its length), shows the folder's GitHub project, latest change and whether `git pull` can run, the add-on's version and whether the layout loads it, the database file, the disk use and the virtualenvs with Flask, Flask-SQLAlchemy and `requests`, then prints the exact commands still to do; it advises no `git pull` for a folder that is no clone or pulls from another project. `tools/turso_peek.py`: lists the entries in the Turso inbox (counts per state, newest first; the typed text only with `--show-text`). Neither changes anything (git runs with optional locks off; only SELECT / PRAGMA go to Turso) and neither prints a token or an address (a last filter hides anything that looks like one) | Implemented (proven on fake accounts and on the in-process fake Turso; first real run is the owner's, KI-027) | `tools/pa_where.py`, `tools/turso_peek.py` |
| FR-080 | The ERP's data location is a switch read at startup: `APP_DB_BACKEND` unset or `sqlite` keeps today's behavior exactly (the file in `instance/`); `turso` makes every read and write of both database binds (business tables + tracking tables, one database, ADR-0009) travel through our own thread-free requests driver as a SQLAlchemy dialect — SQLite SQL unchanged, one transaction per stream with BEGIN/COMMIT spanning HTTPS round trips (rollback, last-insert id and read-your-writes behave like SQLite), foreign keys and a busy timeout enabled per stream, constraint failures raised as SQLAlchemy's own errors, half-set settings failing at boot in plain words; in turso mode the local-file numbered migrations are skipped with a report (KI-028) | Implemented on the fake Turso (13 dialect tests + a full app boot: schema, admin and both binds in the one fake database); live trial on a copy is M2, the flip is M3 | `app/__init__.py`, `blueprints/offline_sync/turso_dialect.py`, `blueprints/offline_sync/db.py` (`Stream`), `tests/test_offline_sync_turso_dialect.py` |

## 2. Non-functional requirements

| ID | Requirement | Target / measure | Evidence |
|----|-------------|------------------|----------|
| NFR-001 | Integrity | FKs ON, busy_timeout 15 s, drop-ratio health guard | `app/__init__.py:275`, `health.py` |
| NFR-002 | Availability on free tier | single worker, no background threads in web proc | `wsgi.py:24–39` |
| NFR-003 | Backup RPO | daily scheduled backup, keep `BACKUP_RETENTION=3` | `daily_backup.py` |
| NFR-004 | Security baseline | CSRF, throttle, hashed pw, permission floor, audit | see 13_SECURITY |
| NFR-005 | Latency | template bytecode cache + warm-up (avoid ~200 ms first hit) | `app/__init__.py:347` |
| NFR-006 | Upload limit | 64 MB default (`MAX_UPLOAD_MB`) | `app/__init__.py:64` |
| NFR-007 | Localization | English/Urdu bills & ledgers | `bilingual.py`, `urdu_receipt.py` |
| NFR-008 | Testability | pytest suite, throwaway DBs, 269 green | `tests/`, 2026-12-10 run |
| NFR-009 | Portability | core deps wheel-friendly for ARM/Android; no Node build | `requirements.txt` comments |
| NFR-010 | Observability | rotating logs, request summaries, error reference codes | `_configure_logging`, `errors.py` |
| NFR-011 | Secrets hygiene (offline-sync add-on) | Turso token only from env or a hidden prompt (never on a command line); never logged or printed; https enforced (plain http only to localhost) | `config.py`, `db.py`, `tools/turso_check.py` |
| NFR-012 | Repeat safety (offline-sync add-on) | No duplicate ERP record under retries (lost reply, the ERP's busy-retry re-running the request, Turso unreachable after the ERP commit); no Turso address, token or internal error text in any answer | `posting.py`, `handlers/payment_promise.py`, `routes/sync_api.py` |
| NFR-013 | Copy integrity (import tool) | No value changes on the way (kind, digits, bytes, row numbers); no value, address or token is ever printed; the file is byte-identical afterwards; a re-run never doubles or deletes a row; any difference ends in FAIL naming the table, row and column (never the value) | `tools/turso_import.py` |
| NFR-014 | Device-side data safety (offline queue) | An entry leaves the device only when the server lists its id in `synced_uuids` and the person did not edit it while it was on its way; a lost answer, any HTTP error, a reply that is not the expected JSON, `ok:false` or an ended session removes nothing; the same id is always sent again (a retry never makes a second row or record); an entry is sent only by the user who typed it; the service worker never keeps an ERP page or ERP data and never answers a POST, `/api/*` or another site; amounts and text are read exactly as the server reads them (refused rather than guessed) | `static/offline-queue.js`, `static/sw.js`, `static/offline-kinds.js` |

`UNVERIFIED:` numeric SLOs (uptime %, p95 latency) — none defined in repo.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | FR/NFR set reverse-engineered (59 FR + 10 NFR) | AI agent (Arena) | CHG-0001 |
| 2026-12-16 | Clarified booking cancellation and booked-return availability requirements | AI agent (Arena) | CHG-0010 |
| 2026-12-22 | Added FR-072..FR-074 and NFR-011 (offline-sync add-on) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | FR-074 and NFR-011: the check asks for the address and token in hidden prompts | AI agent (Arena) | CHG-0020 |
| 2026-12-22 | Added FR-075, FR-076, NFR-012; FR-072 server half done; FR-073/074 live check passed | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added FR-077 and NFR-013 (copy an SQLite backup into Turso) | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | FR-072 implemented (step 5); added FR-078 and NFR-014 (device side of the offline add-on) | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Added FR-079 (read-only go-live helpers); FR-072 live run is step 6, still the owner's | AI agent (Arena) | CHG-0024 |
