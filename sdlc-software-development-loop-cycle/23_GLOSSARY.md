---
title: Glossary
doc_version: 1.0.4
last_updated: 2026-12-23
owner: UNVERIFIED
status: living
update_triggers: new domain term
---

# 23 · Glossary (as used in this codebase)

| Term | Meaning here |
|------|--------------|
| **AMS** | The application ("AHMED SYSTEM FOR EASE" / v6 ERP) |
| **AMSDB** | Full-database snapshot file (`.amsdb`) produced by `full_db_sync` |
| **AMSENC** | Encrypted backup (`.amsenc`, optional crypto extras) |
| **Auto bill no** | System-generated bill number via `bill_counter` namespace |
| **Booking** | Advance order from client at agreed rate (`booking`, `booking_item`) |
| **Booking allocation** | Link consuming a booking line's qty from a sale (`booking_allocation`) |
| **Booked return** | Material return restoring booking availability (tagged entries) |
| **Cash day** | Reconciliation day per account (`cash_day_*` tables); lock freezes it |
| **Cement conversion** | Bag ↔ open-cement transformation with cost layers |
| **Client ledger** | Statement of a client's bills/payments/balances |
| **Decision ledger** | Owner's view combining transactions with filters (see decision_ledger.py) |
| **Direct sale** | Counter sale (`direct_sale`) — the POS flow |
| **Dispatch / receiving** | Manual stock out/in entries (`entry` table, `/dispatching`) |
| **GRN** | Goods Received Note — purchase receipt with landed costs |
| **Landed cost** | Purchase price + freight/loading allocated per item |
| **Lost ledger** | Stock adjustments for shrinkage/damage (`stock_adjustment`) |
| **Minor units** | Integer paisa columns (`*_minor`) for precise money |
| **Open Khata** | Special open-credit account code (`OPEN_KHATA_CODE` in constants) |
| **Pending bill** | Receivable row owed by client (`pending_bill`) |
| **P&L** | Profit & loss reports (`profit_reports`) |
| **Tracking DB** | Second SQLite file for Tasker/Promises/FollowUp (`ams_tracking.db`) |
| **Tasker** | Task board module with stages/deadlines/alarms |
| **Void** | Soft-delete marking money rows inactive + rebuild derived state |
| **Waive-off** | Settling a receivable by discount instead of cash |
| **Wipe** | Classified data reset (`full_wipe.py`: BUSINESS/PRESERVED/TRACKING) |
| **v44** | Current schema version (only supported runtime schema) |
| **PA** | PythonAnywhere (production host) |
| **Busy-retry** | Wrapper waiting out SQLite locks on mutations |
| **CSRF token** | Per-session `_csrf_token` required on mutating requests |
| **`can_*` flag** | Per-user boolean permission column on `user` |
| **Feature pack** | Auto-discovered module under `blueprints/` with `MODULE_CONFIG` |
| **pkg_wire** | Helper wiring blueprint packages (`utils/pkg_wire.py`) |
| **PA cron** | Scheduled `tools/maintenance.py` runs (backup-daily) |
| **QR public URL** | Signed `/c/<token>` or `/b/<token>` page (no login) |
| **Recon basket** | `recon_basket` helper rows matching invoices during recon |
| **Entry seq** | Monotonic per-document sequence (`entry_seq` column) |
| **Idempotency key** | Client-generated key preventing duplicate money POSTs |
| **Add-on (Offline Sync)** | The auto-loaded package `blueprints/offline_sync/`: offline entry on devices with a Turso inbox (ADR-0007) |
| **Turso / libSQL** | Hosted SQLite-compatible database reached over https; used here only for the `sync_inbox` table |
| **Hrana (HTTP v2 pipeline)** | Turso's JSON-over-HTTP protocol: `POST <url>/v2/pipeline` with a Bearer token; what `offline_sync/db.py` speaks |
| **sync_inbox** | The one Turso table where device entries wait (`pending` -> `posted` / `rejected`) before landing in the ERP; not an ERP table |
| **client_uuid** | The device's unique tag for one entry; `UNIQUE` in `sync_inbox`, so a repeat send never duplicates |
| **Dormant (add-on)** | Installed but doing nothing because no Turso settings exist |
| **pending / posted / rejected** | The three states of an entry in `sync_inbox`: waiting for the ERP, added to the ERP (with its reference, e.g. `PP-000123`; locked), or refused by the ERP's rules (with the reason) |
| **Post step** | The part of `POST /api/sync` that turns this user's waiting entries into ERP records (`posting.py`, one handler per kind in `handlers/`) |
| **Typed time** | When an entry was last edited on the device (`updated_at`); a late payment promise is judged by it, not by the arrival time |
| **hello** | `GET /api/sync/hello`: tells the device who is signed in and gives a fresh form token |
| **Device** | Whatever a person uses to open the ERP: a phone, a tablet or a computer. The add-on's queue lives in that device's browser, not in Flask and not in a separate app |
| **Queue (waiting list, outbox)** | The entries typed on a device that the server has not confirmed yet, kept in the browser's IndexedDB (`ams-offline`). An entry is removed only when the server lists its id in `synced_uuids` |
| **Service worker** | A small script the browser runs in the background of a site (`/sw.js`). Here it only keeps the add-on's own pages so they open with no signal; it never keeps ERP pages or data and it does not send entries |
| **Shell** | The 13 addresses the service worker keeps: the three offline pages, nine scripts/style/icon files and the manifest |
| **Build fingerprint** | A short hash of the shell's files, put on the first line of `/sw.js`; when a file changes the hash changes and devices fetch the new version |
| **Offline hub** | `/offline`: the page a device shows when an ERP page cannot be reached; links to the promise form and the waiting list |
| **Live folder** | The folder on PythonAnywhere that the web app really starts from (named in the WSGI file); `tools/pa_where.py` finds it |
| **Check folder** | The folder (`~/ams-check`) where the owner keeps a copy of this project to run the checking tools in a console; it is not the live site |
| **WSGI configuration file** | The start-up file of a PythonAnywhere web app (Web tab); it names the project folder and, for the offline add-on, holds the two Turso settings; it is outside the project and not in git |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | 34 terms defined | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added 6 terms for the offline-sync add-on | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Added pending/posted/rejected, post step, typed time and hello | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added device, queue, service worker, shell, build fingerprint, offline hub | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Added live folder, check folder, WSGI configuration file | AI agent (Arena) | CHG-0024 |
