# 03 · Architecture & Design

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> Recount module sizes whenever the layout changes.

## 1. Shape

Flask application factory (`app:create_app`) + Flask-SQLAlchemy 3 + SQLite,
with a hybrid blueprint layout:

```
amsv6/
├── main.py / wsgi.py          entry points (dev / WSGI)
├── app/
│   ├── __init__.py            create_app: config, binds, bootstrap, workers
│   ├── hooks.py               CSRF, busy-retry, activity hooks
│   ├── migrations/            NNNN_*.sql auto-migrations (0001–0018)
│   ├── blueprints/            framework-side blueprint groups
│   │   ├── auth.py, core.py, api.py, migration.py
│   │   ├── masters/ sales/ ledgers/ reports/ ops/ misc/ system/
│   └── services/              97 domain service modules (the engine room)
├── blueprints/                feature modules (auto-discovered)
│   ├── tasker/ client_followup/ payment_promises/
│   ├── accounts/ inventory/ import_export/ data_lab.py
│   ├── admin.py, module_template.py (disabled template)
├── models/                    SQLAlchemy models (per-file, 2 binds)
├── utils/                     audit, reconciliation, module_loader, urdu …
├── full_db_sync/              pure-stdlib snapshot engine + tracking helpers
├── templates/  static/        153 Jinja templates, JS/CSS assets
├── tools/                     CLI: maintenance, restore_drill, data_status …
└── tests/                     pytest suite (see 07_TESTING_QA)
```

## 2. Layers and request flow

```
browser ─► Flask route (blueprint / core handlers)
             │  hooks: CSRF → login throttle → busy-retry wrapper
             ▼
          app/services/*  (domain logic: billing, accounting, FIFO, wipes …)
             ▼
          models (SQLAlchemy) ── bind None ──► ahmed_cement_v44_fresh.db
                     └────── bind 'tracking' ► ams_tracking.db
```

* **Module loader** (`utils/module_loader.py`) auto-registers every enabled
  module in `blueprints/` (`module_template` is the disabled example).
* **Services, not fat routes**: legacy ERP core was split into
  `app/services/*` (billing, ledgers, accounting, full_wipe, maintenance …).
* **`models/__base.py`** holds `db`, PK-timestamp helpers and bill-number
  normalisation used across models.
* **Background workers** (opt-in `AMS_ENABLE_BACKGROUND_WORKERS=1`): hourly
  backup worker, auto-reconcile worker, daily backup scheduler; all stand
  down during wipes (`state.WIPE_IN_PROGRESS`).

## 3. Key cross-cutting mechanisms

| Concern | Where | Notes |
|---|---|---|
| AuthN/AuthZ | `app/services/permissions.py`, `app/hooks.py` | roles + `can_*` flags; `/api` deny-by-default |
| CSRF | `app/hooks.py` | per-session token, form/header |
| Errors | `app/services/errors.py` | reference code + bounded log + retry |
| Busy/locks | `app/services/db_busy.py`, `locks.py` | retry budget, write-lock budget |
| Audit | `utils/audit.py`, `activity_capture.py` | audit_log + activity tables |
| Health | `app/services/health.py` | pre/post-bootstrap guard, snapshot baseline |
| Schema boot | `app/services/schema.py` | create_all, tracking migration, column ensure, defaults |
| Auto-migrate | `app/services/auto_migrate.py` | numbered SQL files, idempotent |
| Backup | `app/services/maintenance.py`, `daily_backup.py` | see 09_OPERATIONS_RUNBOOK |
| Wipe | `app/services/full_wipe.py`, `wipe.py` | classified tables, atomic reset |
| Snapshots | `full_db_sync/engine.py` (+`tracking.py`) | stdlib, portable, CLI+UI |
| Bilingual docs | `app/services/bilingual.py`, `bill_urdu.py`, `urdu_*` | receipts/ledgers |

## 4. Data isolation by design

* Tracking modules (Tasker, Payment Promises, Client Follow Up) use the
  SQLAlchemy bind **`tracking`** → `ams_tracking.db`. No cross-bind foreign
  keys; name snapshots instead of FKs to masters (see
  [04_DATABASE_DESIGN](04_DATABASE_DESIGN.md)).
* Public QR pages read via signed URLs with a narrow, explicit surface.

## 5. Boot sequence (`create_app`)

1. Resolve paths/env (instance dir, `APP_DB_PATH`, journal mode).
2. `ensure_instance_runtime` + `ensure_tracking_runtime` (files/pragma).
3. Config: SQLAlchemy URI + binds, backup/upload dirs, cookie policy.
4. `db.init_app` → error handling → FK pragma listeners (every engine).
5. Login manager, module loading, blueprint registration.
6. Bootstrap: v44 SQL bundle (optional) → `_bootstrap_database`
   (create_all → **tracking migration** → column ensure → defaults/admin →
   accounting backfills → indexes) → health check → warm caches.

## 6. Design decisions on record

* One SQLite file per store (main + tracking) instead of shared tables —
  physical isolation so tracking data can never mix with business data
  (FIXES-2026-12-10).
* Backup artifacts stay **single files** (tracking tables folded in at
  backup time, split out on restore) — no format change for emails/tools.
* Deletes in domain code are explicit and classified (see full_wipe
  registries) — unknown tables abort a full wipe rather than being dropped.
* Offline entry on devices is an **auto-loaded add-on** (`blueprints/offline_sync/`, ADR-0007): a thread-free `requests` client reaches one Turso table (`sync_inbox`) over https; the ERP's SQLite stays the source of truth and no ERP table was added. Dormant unless the `TURSO_*` environment variables are set. Since build step 4 it has two routes: `POST /api/sync` checks the entries, saves them in Turso and then adds them to the ERP **inside the same request** through one handler per kind of entry (ADR-0008), and `GET /api/sync/hello` tells the device who is signed in. Since build step 5 it also serves the device side: `/sw.js`, `/manifest.json`, `/pwa/<file>`, `/offline`, `/offline/promise`, `/offline/outbox` (the same for everyone, no data in them) and the browser queue that keeps waiting entries in IndexedDB until the server lists them in `synced_uuids`; `templates/layout.html` includes two small templates (only when the add-on is set up and a user is signed in).

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created from recursive app study · arena/cad15de0-amsv6 · (initial)
- 2026-12-22 · Offline-entry add-on step 3 of 6: Turso connection layer, sync_inbox definition (external Turso table, not an ERP table), tools/turso_check.py, requests dependency; no ERP table, route or page added · CHG-0019 / ADR-0007 / arena/f2b27980-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 5 of 6: the device side (pages, service worker, manifest, browser queue, badge); one core file touched (templates/layout.html, 2 include lines); no ERP table · CHG-0023 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md
- 2026-12-23 · Offline-entry add-on step 6 of 6: tools/pa_where.py and tools/turso_peek.py (read-only command-line helpers; standard library for the first, the add-on's own Turso client for the second); no add-on file, ERP table, route or page changed · CHG-0024 / arena/5136e26e-ams-turso
