# 05 · API & Routes (interface surface)

> Last updated: 2026-12-22 · Doc version: 1.0.5

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> **New route → count it here** (regenerate the inventory with the snippet at
> the bottom and update the table).

## 1. Inventory (measured 2026-12-18, v6.0; 678 routes on 2026-12-22 after the eight offline-sync routes)

**Total: 678 routes** across 21 endpoint groups.

| Endpoint group | Routes | Covers |
|---|---:|---|
| (core) legacy handlers | 260 | dashboard, clients/materials/sales/payments forms & lists, most `/api/*` lookups, notifications, settings posts |
| accounts | 67 | financial accounts, transactions, reconciliations, loan register, cash day boards |
| misc | 45 | data wipe flows, system report, pending, terms, users/settings, materials helpers |
| masters | 42 | clients/suppliers/materials/services/delivery-person masters |
| system | 42 | logs, notifications admin, daily backup settings, tenants (disabled), sidebar, settings pages |
| sales | 32 | bookings, direct sales, returns, bills, void/unvoid, waivers |
| import_export | 26 | full-raw XLSX, full DB snapshots, templates, preview, transfer, all-tables CSV ZIP |
| ledgers | 25 | client/supplier ledgers, financial ledger, clearance |
| reports | 24 | P&L, decision ledger, daily transactions, tracker, exports |
| inventory | 17 | stock, GRN, cement conversion, dispatching/receiving |
| api | 16 | permission-gated JSON API surface |
| tasker | 15 | Tasker board + APIs (stages, deadlines, cleanup, alarm) |
| client_followup | 14 | Follow Up board + APIs (tabs, notes, alarm) |
| ops | 12 | entries register, ops views |
| auth | 9 | login/logout, profile |
| payment_promises | 8 | Promises board + APIs (create, reset, complete, delete, alarm) |
| legacy_migration | 7 | old-database migration wizard |
| admin | 4 | accounts-domain wipe, ERP consistency rebuild |
| data_lab | 4 | CSV basket corrections |
| offline_sync | 8 | add-on (ADR-0007, ADR-0008): `POST /api/sync`, `GET /api/sync/hello`, and the device side `/sw.js`, `/manifest.json`, `/pwa/<file>`, `/offline`, `/offline/promise`, `/offline/outbox` |
| core | 1 | core index |

## 2. Key public/JSON contracts

| Surface | Notes |
|---|---|
| `/api/*` (16 routes) | deny-by-default permission floor (2026-11-19 audit fix) |
| `/api/clients/search`, `/api/suppliers/search`, `/api/delivery_persons/search`, `/api/material_next_code` | type-to-search combos |
| `/api/notifications/due` (+`/ack`), `/api/activity/heartbeat` | alarms & presence |
| `/api/audit/financial-integrity` | integrity audit results |
| Tasker: `/tasker/api/*` | board, create, stage, deadlines, cleanup, alarm_state |
| Promises: `/payment-promises/api/*` | board, CRUD, alarm_state |
| Follow Up: `/client-follow-up/api/*` | board, tabs, notes, alarm (allowlist 403 for others) |
| QR public: bill view + live client ledger | signed URLs, no login |
| Offline sync: `/api/sync` (POST), `/api/sync/hello` (GET) | add-on; login + the ERP's CSRF header; JSON with `synced_uuids` / `conflicts` / `errors` / `results`; HTTP 503 when Turso is not set up or not reachable (contract: `sdlc-software-development-loop-cycle/09_API_AND_INTERFACE_SPEC.md` section 7) |
| Import/export: `/import_export/full_db_export`, `/full_db_import`, `/full_db_import_status` | `.amsdb` round trips (admin/root) |
| Import/export: `/import_export/export_all_tables` (GET list + POST zip) | All-tables CSV ZIP: every table listed with row counts, tick/select-all, one `.zip` of per-table `.csv` + `_manifest.csv` (admin; read-only) |

## 3. Conventions

* HTML routes use server-rendered Jinja + flash messages; JSON APIs return
  `{ok, ...}` shapes and are CSRF-protected (form `_csrf_token` or
  `X-CSRF-Token` header).
* Mutating routes are wrapped by the busy-retry layer (`app/hooks.py`).
* Permission mapping lives in `ENDPOINT_PERMISSION_MAP`
  (`app/services/constants.py`) — new protected endpoints must be added there.
* `POST /client_booking_cancel/<client_id>` accepts selected lot IDs and cancels only
  remaining quantities (including booked returns); active sale links are preserved.
  `POST /client_booking_cancel_revert/<client_id>/<entry_id>` restores the exact lot
  recorded on new cancellation entries and reverses `cancelled_qty`.

## 4. Regenerating this inventory

```python
# with the app booted (see tests' create_app pattern):
rules = sorted(app.url_map.iter_rules(), key=lambda r: (r.endpoint, r.rule))
from collections import Counter
print(Counter(r.endpoint.split('.')[0] if '.' in r.endpoint else '(core)' for r in rules))
print(len(rules))
```

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created; inventory measured live: 666 routes / 20 groups · arena/cad15de0-amsv6 · (initial)
- 2026-12-16 · Cancellation selection and exact-lot revert contracts documented · arena/b378969f-amsv6 — CHG-0010 · 05_API_ROUTES.md
- 2026-12-16 · Accounts client/supplier payment `/data` endpoints return `%Y-%m-%dT%H:%M` in `date` to prevent edit timestamp truncation · arena/7a7f08c8-amsv6 — CHG-0011 · 05_API_ROUTES.md
2026-12-18 · Export All Tables (CSV ZIP) feature: Import/Export Center card opens a full table list (every main+tracking table with live row counts), select/select-all checkboxes, then one in-memory .zip download with one UTF-8 .csv per table (tracking/ subfolder) plus _manifest.csv; read-only, stdlib-only, admin-gated, endpoints added to ENDPOINT_PERMISSION_MAP, 4 new tests (suite 297 passed) · arena/adae997a-amsv6 · 05_API_ROUTES.md, 06_UX_UI_FLOWS.md
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 5 of 6: six device routes (/sw.js, /manifest.json, /pwa/<file>, /offline, /offline/promise, /offline/outbox); 678 routes in all · CHG-0023 / arena/5136e26e-ams-turso · 05_API_ROUTES.md
