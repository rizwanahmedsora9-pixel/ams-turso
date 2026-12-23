---
title: API and Interface Specification
doc_version: 1.0.8
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: endpoint/route/CLI/webhook/event contract change
---

# 09 · API & Interface Specification

**666 URL rules** measured 2026-12-10 by booting `create_app()` and reading
`app.url_map` (matches `../SDLC/05_API_ROUTES.md` count). This doc specifies the
*contract families*; the exhaustive per-route inventory is `tools/urlmap.txt`
(619 lines, generated) — regenerate after route changes (snippet in §6). On 2026-12-22 the app has **678** URL rules (the eight offline-sync routes included, §7); `tools/urlmap.txt` (619 lines) has not been regenerated since CHG-0021 and is out of date.

## 1. Interface surfaces

| Surface | Count | Auth | Notes |
|---------|------:|------|-------|
| Server-rendered HTML pages | majority of 666 | session login (`/login`) | Jinja + flash; sidebar-driven nav |
| JSON APIs `/api/*` (app) | 46 | login + **deny-by-default permission floor** | `{ok: ...}` / `{error: ...}` shapes |
| Module JSON APIs (`/tasker/api/*`, `/payment-promises/api/*`, `/client-follow-up/api/*`, `/accounts/api/*`) | ~60 | login + module permission | Tasker/Promises/FollowUp use alarm-state polling |
| Offline-sync add-on `/api/sync`, `/api/sync/hello` | 2 | login (session) + the ERP's CSRF header; read-only accounts get 403 | `{ok: ...}` shape with `synced_uuids` / `conflicts` / `errors`; see §7 |
| Public token pages (no login) | 6 | signed token | `/c/<token>` client ledger QR, `/b/<token>[.pdf]` bill verify (`_bills_verify.py:29–65`) |
| Static/upload | `/static/<path>`, `/uploads/<path:filename>` | static public; uploads: login-gated (`misc/extra.py:109`) | |
| CLI | `python main.py`, `python tools/maintenance.py …`, `tools/restore_drill.py`, `tools/data_status.py` | local shell | see 15_DEVOPS |

## 2. Conventions

- **Methods:** GET = page/read; POST = all mutations (no PUT/DELETE routes in app blueprints).
- **CSRF:** every mutating request needs `_csrf_token` form field or `X-CSRF-Token`
  header, compared with `secrets.compare_digest` (`app/hooks.py:367–394`). Login form
  included. Skip only in `TESTING` unless `AMS_CSRF_ALWAYS`.
- **JSON success:** `{"ok": true, ...}`; failure: `{"error": "..."}` (HTTP 400/403) or
  flash+redirect for HTML. Payment Promises API endpoints return JSON `401` when unauthenticated;
  only the HTML board route redirects to login.
- **Permissions:** endpoint→permission mapping in `ENDPOINT_PERMISSION_MAP`
  (`app/services/constants.py:216`); `/api` blueprint has a deny-by-default floor
  (audit fix AMS-2026-1119-02, `app/blueprints/api.py`). Admin/root bypass.
- **Read-only users:** any POST/PUT/PATCH/DELETE blocked (403) by `app/hooks.py:476`.
- **Busy retry:** mutating routes wrapped by `install_busy_retry` (`app/__init__.py:331`)
  — waits out SQLite locks instead of 500.
- **Rate limiting:** none per-route; login throttle only (`login_throttle.py`: 5 fails /
  15 min per (ip, username)).

## 3. Key JSON endpoints (representative — full list in urlmap.txt)

| Method | Path | Auth/perm | Request | Response |
|--------|------|-----------|---------|----------|
| GET | `/api/health` | any | — | health JSON (module `api`) |
| GET | `/api/clients/search?q=` | login | query | client matches |
| GET | `/api/suppliers/search?q=` | login | query | supplier matches |
| GET | `/api/delivery_persons/search` | login | query | person matches |
| GET | `/api/material_next_code` | login | — | next material code |
| GET | `/api/client_next_code` | login | — | next client code |
| GET | `/api/last_sold_price?...` | login | product | last sold price |
| GET | `/api/client_booking_status/<client_code>` | login | code, optional `exclude_sale_id` | booked/delivered/returned per material + latest rate (`api.py:34`); `exclude_sale_id` (edit forms only) excludes that sale's own entries/allocations so the balance matches what the edit handler computes |
| GET | `/api/check_bill/<path:bill_no>` | login | bill no | collision info (`api.py:496`) |
| GET | `/api/ledger_revision` | login | — | change token for live reload |
| GET | `/api/grn_consumption` | login | — | GRN consumption data (`api.py:434`) |
| GET | `/api/notifications/due` (+`/ack`) | `can_manage_notifications` | — | due-bill reminders (`api.py:332,369`) |
| GET | `/api/activity/heartbeat`, `/api/activity/state` | login | — | presence (`logs.py:363,384`) |
| GET | `/api/audit/financial-integrity` | admin | — | integrity sweep (`api.py:583`) |
| GET | `/api/supplier_balance/<int:id>` | login | id | balance (`api.py:566`) |
| GET | `/api/ui/theme` | login | — | theme (`api.py:19`) |
| GET/POST | `/tasker/api/tasks` (+`/<id>`, `/action`, `/delete`, `/open_sale`, `/reset_deadline`, `/bulk_delete`) | login | JSON | Tasker CRUD (`blueprints/tasker/api.py`) |
| GET | `/tasker/api/alarm_state`, `/board`, `/cleanup`, `/tabs` | login | — | board/alarm polling |
| GET/POST | `/payment-promises/api/*` | login; unauthenticated → JSON 401 | JSON | board, party search, alarm polling, promise CRUD; HTML board keeps login redirect |
| GET | `/client-follow-up/api/board`, `/notes*`, `/tabs*` | login (allowlist 403 others) | JSON | follow-up board |
| POST | `/import_export/upload`, `/uploads/<id>/start`, `/jobs/<id>/cancel` | admin-ish | multipart/JSON | import job lifecycle (`app/services/import_jobs.py:105–311`) |
| GET | `/import_export/jobs/<id>/progress` | login | — | progress snapshot |
| GET | `/full_db_export` / POST `/full_db_import` | admin/root | file | `.amsdb` snapshot round-trip |
| GET | `/c/<token>` | signed token | — | public client ledger page (`_client_ledger_qr.py:362`) |
| GET | `/ledger/<int:client_id>/material-analysis/print` | `can_view_client_ledger` | `report=category\|material` (default `category`), `lang=ur\|en` (default `ur` = approved Urdu bill sheet; `en` = English A4), `format=html` (force the browser print page), `auto=0\|1` (default `1`) | printable Material Analysis sheet — same `build_client_material_analysis` aggregation as the tab (`_client_material_analysis_print.py` → `urdu_material_analysis.py` / `client_material_analysis_print.html`); PDF when Nastaleeq shaping is available, else the same drawing as an HTML print page; `no-store` |
| GET | `/b/<token>` (+`.pdf`) | signed token | — | public bill verify page/PDF |
| GET | `/accounts/payments/clients/<int:id>/data`, `/accounts/payments/suppliers/<int:id>/data` | login | id | JSON edit payload; `date` is formatted as `%Y-%m-%dT%H:%M` so `datetime-local` edits preserve the transaction time (`blueprints/accounts/payments.py`) |

## 4. HTML page groups (by module, route counts measured)

| Group | Rules | Notable pages |
|-------|------:|---------------|
| accounts | 67 | dashboard, register, ledger, reconcile, loans, KPIs |
| api | 46 | (JSON only) |
| import_export | 33 | center, full raw, full DB, templates |
| settings | 28 | settings, activity, sessions |
| notifications | 26 | due/upcoming/bill detail |
| tenants | 20 | **effectively disabled** (`require_root()`→404, `permissions.py:78`) |
| inventory | 17 | stock, GRN wizard, cement conversion, lost ledger |
| tasker | 15 | board + APIs |
| legacy-migration | 14 | upload/run/dry-run/import/errors.xlsx |
| client-follow-up | 14 | board + APIs |
| root | 14 | recovery, backup settings |
| sales & bills | ~60 | direct sales, bookings, returns, pending bills, view/download/verify |
| masters | ~42 | clients, suppliers, materials, services, delivery persons |
| ledgers | ~24 | client/financial/decision/material/delivery-person |
| reports | ~24 | profit, cash flow, daily recon, tracker, payables |
| system | 42 | logs, sidebar, daily backup, tenants |
| misc | 45 | wipe, system report, users, terms, pending helpers |
| (core/login/…) | remainder | `/`, `/login`, `/logout` |

### Client Ledger booking cancellation (HTML POST)

- `POST /client_booking_cancel/<client_id>` accepts `has_selection_ui=1` and
  `selected_item_ids_csv` (or repeated `selected_item_ids`). It cancels only currently
  available selected lots; confirmation totals reflect that selection. Booked returns can
  reopen availability without deleting active sale allocations. A still-consumed active
  sale or broken active parent blocks the entire request before any write.
- `POST /client_booking_cancel_revert/<client_id>/<entry_id>` restores the exact lot
  recorded in new cancellation notes and decrements `cancelled_qty`; legacy notes without
  a lot ID use the matching material/rate and recorded cancellation history.

## 5. Events / jobs / webhooks

- **No inbound webhooks** and **no message queue** (`VERIFIED`: none in repo).
- **Background jobs** (only when `AMS_ENABLE_BACKGROUND_WORKERS=1`, i.e. dev `main.py`):
  hourly backup worker, auto-reconcile, daily backup scheduler — all gated by
  `state.WIPE_IN_PROGRESS`; production runs them via cron → `tools/maintenance.py backup-daily` (`wsgi.py:24–33`).
- **Presence heartbeat:** browser POSTs `/api/activity/heartbeat` (interval set in JS).
- **Alarm polling:** Tasker/Promises/FollowUp pages poll `alarm_state` endpoints (`static/tasker_alarm.js`, `payment_promises_siren.js` tests).

## 6. Regenerating the inventory

```bash
.venv/bin/python - <<'PY'
from app import create_app
app = create_app({'TESTING': True})
for r in sorted(app.url_map.iter_rules(), key=lambda r: str(r)):
    print(f"{str(r):60s} {r.endpoint:45s} {sorted(r.methods - {'HEAD','OPTIONS'})}")
print("total", len(app.url_map._rules))
PY
```

(Or `tools/urlmap.py` — note it hardcodes `/home/user/AMS` path; fix path before use.)

## 7. Offline-sync add-on endpoints (ADR-0007, ADR-0008)

The two sync endpoints below live in the add-on blueprint `offline_sync` (empty URL prefix), always answer JSON and send `Cache-Control: no-store`. The device pages and files (build step 5) are listed after them. Without `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` the add-on is "not set up": `hello` still works and says `sync_enabled: false`, `POST /api/sync` answers 503.

### `GET /api/sync/hello`

"Am I still signed in, and what is my fresh form token?" The device calls it before a sync and after a failed token check. It does not touch Turso.

| Case | Answer |
|------|--------|
| signed in | 200 `{ok: true, user: {id, username, role}, csrf_token, server_time, sync_enabled}` |
| not signed in | 401 `{ok: false, code: "not_signed_in", error, ...}` (same keys as a sync failure) |

### `POST /api/sync`

Needs the session cookie and the header `X-CSRF-Token` (value from `hello`). A rejected token is answered by the ERP itself with HTTP 400 `{"error": "Invalid or expired form token. ..."}` - that body has **no** `ok` or `code` key, so the device treats a 400 without `synced_uuids` as "get a new token from `hello` and try once more". Read-only accounts get the ERP's own 403.

Request (at most 25 entries and 256 KB per request; the same `client_uuid` twice in one request counts once, the later copy wins):

```json
{"device_id": "web-3f2a9c1b",
 "records": [{"client_uuid": "6f1c...-4...", "entity_type": "payment_promise",
              "payload": {"party_name": "...", "party_type": "Supplier", "amount_minor": 125050,
                          "due_at": "2026-12-23T10:30", "note": ""},
              "created_at": "2026-12-22T09:30:00.000Z", "updated_at": "2026-12-22T09:30:00.000Z",
              "deleted_at": null}]}
```

Times are UTC text `YYYY-MM-DDTHH:MM:SS.mmmZ`; `due_at` is Pakistan time like the normal form; money is whole paisa, at least 1 and at most `10**15 - 1` (Rs 9,999,999,999,999.99; more is refused with "The amount is too large (the most is Rs 9,999,999,999,999.99).", BR-022); a payload is at most 8 KB; `device_id` is `web-` plus 8 hex digits, made once per browser. Answer (HTTP 200 whenever the batch was looked at):

| Key | Meaning |
|-----|---------|
| `ok` | `true` |
| `server_time` | the server's clock, same format |
| `synced_uuids` | entries that are now safe in Turso: **the device may remove exactly these from its queue** (a `rejected` entry is also listed: it is kept in Turso with its reason) |
| `conflicts` | `{client_uuid, code, message}`: the server's copy was kept. Codes: `not_yours`, `type_mismatch`, `already_posted` (the ERP's reference is in the message), `newer_on_server`, `same_time_different`, `not_applied` |
| `errors` | `{client_uuid, code, message, retry}`: not saved. `retry: false` = fix the entry first (`invalid_record`, `unknown_type`, `payload_too_large`, `bad_time`, `clock_wrong`); `retry: true` = try again later (`turso_error`) |
| `results` | the ERP's verdict per entry: `{client_uuid, status, posted_ref, note}`; `status` is `posted` (with the reference, e.g. `PP-000123`), `rejected` (with the reason in plain words) or `pending` (received; it is added on the next sync) |

Whole-request failures keep the same keys plus `ok: false`, `code` and `error`:

| HTTP | `code` | Meaning |
|------|--------|---------|
| 401 | `not_signed_in` | sign in again; the queue stays on the device |
| 400 | `bad_request`, `too_many_records` | the body is not `{records: [...]}`, or more than 25 entries |
| 413 | `too_large` | body over 256 KB |
| 503 | `sync_not_configured` | the add-on has no Turso settings; every entry is in `errors` with `retry: true` |
| 503 | `turso_unavailable` | Turso could not be reached or refused the call (no address, token or internal text is ever sent); every entry is in `errors` with `retry: true` |

Behaviour worth knowing: the entry is saved in Turso first and added to the ERP in the same request; an ERP step that fails leaves it `pending` (it is retried on the next sync, even if the device sends nothing new); sending an entry twice never adds a second ERP record; a promise typed in time but arriving after its due time is accepted and shown overdue (BR-021).

### Device pages and files (build step 5)

All are GET, need no login and carry no data (the same bytes for every visitor); who the person is, and what is waiting, lives only in the browser's own storage. Without the Turso settings every row except `/sw.js` answers 404, and `/sw.js` is a short script that removes the service worker and its copies from the browser.

| Address | What it is | Caching |
|---------|------------|---------|
| `/sw.js` | the service worker, with its settings (build fingerprint, the 13 addresses to keep, the fallback page) on its first line; header `Service-Worker-Allowed: /` | `no-cache` |
| `/manifest.json` | install description: name, colours, icons, `scope` `/`, `display: standalone`, two shortcuts | `public, max-age=3600` |
| `/pwa/<file>` | one of 9 fixed files: `offline-queue.js`, `offline-kinds.js`, `pwa-boot.js`, `offline-pages.js`, `offline.css`, four icons; any other name is 404 (nothing else in `static/` can be read) | `public, max-age=31536000, immutable` when asked as `?v=<build>` (the layout does), else `no-cache` |
| `/offline`, `/offline/promise`, `/offline/outbox` | the hub, the payment-promise form, the waiting list with the server's last 20 answers and Sync Now | `no-cache` |

The service worker answers only GET requests for the same site: the 13 shell addresses come from its copy; any other page comes from the server and, only if the server cannot be reached, the `/offline` page replaces it; a POST, `/api/*`, `/static/*` and other sites are never touched. A new build fingerprint (a hash of those files) makes a browser install a new worker and delete the old copy.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Initial API spec: 666 routes measured, contract families, regeneration snippet | AI agent (Arena) | CHG-0001 |
| 2026-12-11 | Material Analysis print route documented | AI agent (Arena) | CHG-0003 |
| 2026-12-12 | `/api/client_booking_status` gained optional `exclude_sale_id` (edit-form view) | AI agent (Arena) | CHG-0007 |
| 2026-12-14 | Payment Promises API now returns JSON 401 to unauthenticated calls; board client handles non-JSON responses safely | AI agent (Arena) | CHG-0009 |
| 2026-12-16 | Documented cancellation selection, effective allocation guard and revert contracts | AI agent (Arena) | CHG-0010 |
| 2026-12-16 | Account payment `/data` endpoints return `%Y-%m-%dT%H:%M` in `date` | AI agent (Arena) | CHG-0011 |
| 2026-12-22 | Documented `POST /api/sync` and `GET /api/sync/hello` (section 7); route count 672; urlmap.txt not regenerated | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Documented the device pages and files (section 7), the amount limit; route count 678; sample `device_id` | AI agent (Arena) | CHG-0023 |
