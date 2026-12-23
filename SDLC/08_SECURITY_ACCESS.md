# 08 · Security & Access

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> New privileged surface or secret handling → update here.

## 1. Authentication

* Flask-Login with **session protection "basic"** (marks — not drops —
  IP+UA changes, so shared-NAT yard PCs survive).
* Login throttling (`app/services/login_throttle.py`), password hashing
  (Werkzeug), legacy `password_plain` purge (`AMS_PURGE_PASSWORD_PLAIN`),
  `root_recovery_code` for recovery flows.
* Cookies: `ams_session`, HttpOnly, SameSite Lax/None+Secure via `AMS_HTTPS`.
* Default admin bootstrap via `DEFAULT_ADMIN_USER` / `DEFAULT_ADMIN_PASSWORD`
  only when no user exists.

## 2. Authorization model

| Layer | Mechanism |
|---|---|
| Role | `root` (mostly disabled via `require_root()`→404), `admin`, `user` |
| Per-user flags | `can_view_stock`, `can_view_daily`, `can_view_history`, module permissions |
| Read-only | `access_mode='read_only'` |
| Endpoint map | `ENDPOINT_PERMISSION_MAP` in `app/services/constants.py` |
| `/api` floor | deny-by-default (audit fix AMS-2026-1119-02) |
| Follow Up gate | **username allowlist** (Adnan Ahmed, tolerant match) — every route 403 otherwise (`app/services/followup_access.py`) |
| Tracking writes | Tasker create/reset/cancel = admin; stage buttons = any signed-in user; Promise reschedule/delete = admin |
| Import/export | admin-only; full-DB sync also gated by `FULL_DB_SYNC_ENABLED` |
| Offline sync API | `/api/sync` and `/api/sync/hello`: any signed-in user (JSON 401 otherwise); the ERP's CSRF check and the read-only rule apply; each kind of entry applies its own rule inside its handler (payment promises: admin only); an entry belongs to the user who sent it and nobody else can change it |

## 3. Web hardening

* CSRF tokens per session (form `_csrf_token` / `X-CSRF-Token` header).
* Uploads capped (`MAX_UPLOAD_MB`, default 64), stored in instance temp dirs,
  secure filenames.
* Public QR pages are **signed, single-resource URLs** (bill / client ledger),
  read-only, no session.

## 4. Data protection

* Backups optionally encrypted (AUDIT-111/R16): `AMSENC1` container =
  magic + salt(16) + Fernet token, key = PBKDF2-HMAC-SHA256(passphrase, salt,
  200k). Passphrase lives out-of-band (`AMS_BACKUP_ENCRYPTION_PASSWORD`),
  never in the mailbox with the backup.
* SMTP passwords via env (`AMS_BACKUP_SMTP_PASSWORD`), never persisted in DB.
* Secret key persisted in `instance/secret_key` (mode-safe) when not in env.
* Audit trail: `audit_log`, `accounting_audit_log`, activity tables, module
  event tables (tracking) — attribution via username snapshots.

## 5. Threat notes (accepted/known)

* Root/tenant admin routes exist but return 404 — deliberate single-store
  posture.
* GET-side effects remain a design caveat on some legacy read routes (noted
  in the PRD).
* Anyone with filesystem access to `instance/` owns the data — rely on host
  permissions; use backup encryption when backups leave the host.

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created from recursive app study · arena/cad15de0-amsv6 · (initial)
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on, stage 1 of the owner's choice to make Turso the ERP's main database: tools/turso_import.py copies an SQLite backup into a NEW, EMPTY Turso database (hidden prompts for the address and token; reads the file read-only; rehearses its commands on test tables; copies tables, rows, indexes, views, triggers and id counters; then proves the copy by reading every row back and comparing it value by value); TursoClient.batch() gained an optional setup list; the ERP itself is unchanged and still uses its own SQLite file (ADR-0007 stands) · CHG-0022 / BL-022 / arena/5136e26e-ams-turso; business data in Turso needs its own database and token (SEC-014)
- 2026-12-22 · Offline-entry add-on step 5 of 6: public device pages that hold no data; the service worker keeps only a fixed shell and never ERP pages or data; unsent entries are stored unencrypted in the browser until the server confirms them (SEC-015); entries are sent only by the user who typed them · CHG-0023 / arena/5136e26e-ams-turso · 08_SECURITY_ACCESS.md
- 2026-12-23 · Offline-entry add-on step 6 of 6: the two Turso settings live in the PythonAnywhere WSGI file (outside the project and git); the helper tools never print the address or the token and change nothing (SEC-016) · CHG-0024 / arena/5136e26e-ams-turso
