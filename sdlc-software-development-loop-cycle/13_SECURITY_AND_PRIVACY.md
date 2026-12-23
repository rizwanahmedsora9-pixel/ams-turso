---
title: Security and Privacy
doc_version: 1.0.6
last_updated: 2026-12-23
owner: UNVERIFIED
status: living
update_triggers: auth/permission/security/PII change or new finding
---

# 13 · Security & Privacy

Threat model: internet-facing (PA free tier) shop ERP with money data, LAN yard PCs
(plain HTTP), optional public QR pages. Findings tagged with severity.

## 1. Controls (VERIFIED)

| Area | Control | Evidence |
|------|---------|----------|
| AuthN | Username/password, Werkzeug hash, Flask-Login session (`session_protection='basic'`) | `app/__init__.py:299`, `auth.py` |
| Brute force | 5 fails / 15 min per (IP, username) → 15 min lock, in-process | `login_throttle.py` |
| CSRF | Per-session token, constant-time compare, all mutating methods, login included | `hooks.py:367–394` |
| AuthZ | Role bypass (admin/root) + 30 `can_*` flags + `ENDPOINT_PERMISSION_MAP` + `/api` deny-by-default floor | `permissions.py`, `constants.py:216` |
| Read-only mode | POST/PUT/PATCH/DELETE → 403 | `hooks.py:476` |
| Session cookies | Secure/SameSite policy from env, never from client headers (audit fix R8) | `hooks.py:396+` comment |
| Uploads | `MAX_UPLOAD_MB=64`, `secure_filename` usage | `app/__init__.py:64`, services |
| SQL injection | SQLAlchemy ORM parametrisation throughout | `VERIFIED` (no raw f-string SQL in routes seen) |
| FK integrity | `PRAGMA foreign_keys=ON` every connection | `app/__init__.py:275` |
| Public pages | Narrow token surface `/c/<token>`, `/b/<token>`; no listing | `_client_ledger_qr.py`, `_bills_verify.py` |
| Audit | `audit_log`, `accounting_audit_log`, `activity_event` with actor/IP/session | `utils/audit.py`, `activity_capture.py` |
| Error pages | Reference codes, no stack traces to browser in prod (`wsgi.py` boot exception is the exception — plain-text traceback) | `errors.py`, `wsgi.py:64–77` |
| Debugger | Off unless `AMS_DEBUG=1` (comment: arbitrary code execution risk) | `main.py:21–26` |
| Turso token (offline-sync add-on) | read only from env `TURSO_AUTH_TOKEN` (the check tool can also ask for it in a hidden prompt, and refuses to run where typing cannot be hidden); never logged or printed (the check tool shows only its length and every error text hides it); sent as the `Authorization: Bearer` header through the session's `auth` hook so a `~/.netrc` entry cannot replace it; https required (plain http only to localhost); a token pasted into the address variable or as `?authToken=` is refused | `blueprints/offline_sync/config.py`, `db.py`, `tools/turso_check.py`, `tests/test_offline_sync_*` |
| Offline sync API (`/api/sync`) | login required (JSON 401 otherwise); the ERP's own CSRF check applies (the device gets a fresh token from `GET /api/sync/hello`); read-only accounts are stopped by the ERP's own rule (403); `created_by` comes from the login, never from the device, and nobody can change another user's entry; at most 25 entries and 256 KB per request and 8 KB per entry; an unreadable entry id is never echoed back; answers never contain the Turso address, the token or internal error text; the promise handler is admin-only | `routes/sync_api.py`, `inbox.py`, `handlers/payment_promise.py`, `tests/test_offline_sync_api.py` |
| Offline pages (`/sw.js`, `/manifest.json`, `/pwa/<file>`, `/offline*`) | public on purpose: identical for every visitor, no data, no form token, no database access, so the browser may keep a copy; `/pwa/<file>` serves a fixed list of 9 files (no other file of `static/` and no path outside it); the service worker keeps only the 13 shell addresses (never an ERP page, cookie, token or data) and never touches a POST, `/api/*` or another site; the layout loads the scripts only for a signed-in user and only when the add-on is set up | `routes/pages.py`, `static/sw.js`, `tests/test_offline_sync_pwa.py`, `tests/js/offline_sw.js` |

## 2. Auth/authz matrix (summary)

| Capability | admin/root | flag-gated user | read-only user |
|------------|:----------:|:---------------:|:--------------:|
| View pages | ✔ | per `can_view_*` | ✔ |
| Mutate data | ✔ | per `can_manage_*` | ✘ (403) |
| `/api/*` JSON | ✔ | mapped flag only | read GETs allowed (`INFERRED` — verify per endpoint) |
| Users/settings/logs | ✔ | `can_access_settings` | view only |
| Wipe/admin tools | ✔ | ✘ | ✘ |
| Tenants | 404 for everyone (disabled) | — | — |

## 3. Findings (append-only; move to resolved, don't delete)

| ID | Sev | Finding | Evidence | Suggested fix |
|----|-----|---------|----------|---------------|
| SEC-001 | HIGH | **Default admin credentials shipped in docs/code** (`Admin / Admin@fbm12345`) | `schema.py:1292`, `LOCAL_RUN.md` | force password change on first login; rotate in prod |
| SEC-002 | MED | **`user.password_plain` column still exists** (purged opportunistically; legacy rows may persist until login/boot purge) | `models/core.py:57`, `schema.py:878` | backfill purge + drop column migration |
| SEC-003 | MED | **No rate limiting on login beyond in-process throttle** — restart clears counters; multi-worker would bypass (single worker today) | `login_throttle.py` docstring | persist counters or accept documented risk |
| SEC-004 | MED | **HTTP LAN mode**: yard PCs use plain HTTP — session cookies unencrypted on LAN | `app/__init__.py:105–115` comments | network isolation assumption; document |
| SEC-005 | MED | **Boot-time traceback served as500 body** if factory fails | `wsgi.py:64–77` | acceptable for debugging; gate behind flag in prod |
| SEC-006 | LOW | **`/debug/db`, `/debug/recent_errors`, `/debug/recent_errors` endpoints exist** — check gating (admin?) | `system/settings.py:5`, `system/extra.py:12` | confirm permission map entry |
| SEC-007 | LOW | **No security headers** (CSP, X-Frame-Options deliberately relaxed for iframe embed) | `hooks.py:167` CORS/iframe hook | document intentional embedding |
| SEC-008 | LOW | **CSRF skipped in TESTING** unless `AMS_CSRF_ALWAYS` | `hooks.py:378` | test-only; ensure never set in prod |
| SEC-009 | INFO | **Dependency CVE review process absent** | repo has no dependabot/CI | periodic manual audit |
| SEC-010 | INFO | **`generate_dummy_data`, `delete_all_data`, wipe routes** exist in prod surface — admin-gated but dangerous | `misc/extra.py:139–145` | confirm permission floor (audit says /api floor only) |
| SEC-011 | MED | **Business text will also live at Turso (a third party)** once the add-on is live; the token gives read/write on the inbox; retention of `posted` rows is not yet decided | ADR-0007, R-016 | keep the token only in the PythonAnywhere WSGI file; decide cleanup of posted rows (build steps 4/6); rotate the token if it is ever pasted somewhere shared |
| SEC-012 | MED | **A secret typed into a command is shown on the screen and kept in the console history. This happened on 2026-12-22:** the Turso token was pasted into the wrong place of a console command and was shown outside the console. Turso cannot cancel a single token (only all tokens of a database at once) | R-020, SEC-011, ADR-0007 | the check tool asks for the token (and the address, so a token pasted into the wrong question never shows) in hidden prompts and refuses to run where typing cannot be hidden; never ask anybody to type a secret into a command; a leaked token is replaced as described in `SDLC/09_OPERATIONS_RUNBOOK.md` section 10 (new database while the old one is empty, or invalidate all tokens of the database) |
| SEC-013 | LOW | **Any signed-in user can add rows to the Turso inbox** through `/api/sync` (an entry from an account that may not add that kind of record is stored and then rejected); there is no per-route rate limit (the ERP has none) | `routes/sync_api.py`, R-016 | caps per request already apply (25 entries, 256 KB, 8 KB each); decide cleanup of old rows (BL-020); a later wave may add a per-user cap |
| SEC-014 | MED | **The copy tool puts the whole business data into Turso.** Whoever holds that database's token can read and change all of it. Separately, business-data backups are committed to this public repository (KI-024; the owner decided on 2026-12-22 to keep the repositories public) | `tools/turso_import.py`, KI-024 | the copy goes to a NEW database with its own token (the tool refuses a database that already holds other tables, such as the `sync_inbox` one); address and token only in hidden prompts, never printed; no value is ever printed or logged; the file is opened read-only; do not add any more real data to a repository |
| SEC-015 | MED | **Entries that have not been sent yet sit unencrypted in the browser's own storage on the device** (IndexedDB `ams-offline`: supplier or party names, amounts, notes), readable by anyone who can use that browser profile. Log out keeps them on purpose (no work is lost); clearing the site's data or removing the installed app deletes them for good | `static/offline-queue.js`, `static/pwa-boot.js`, KI-025 | an entry carries the id of the user who typed it and is sent only by that user; nobody new can add entries after a log-out (the next sign-in lifts that); entries leave the device as soon as the server confirms them; the staff rule for step 6: use your own device or browser profile, and open the app after you get a signal; an `Offline (Queued: N)` badge shows what is waiting |
| SEC-016 | LOW | **The two Turso settings sit in the PythonAnywhere WSGI file**, which belongs to the account and is not in git: whoever can open the account's Web tab can read the token. The helper tools never print the address or the token (`pa_where.py` says only set / not set and the token's length; `turso_peek.py` shows neither; a last filter in `pa_where.py` hides anything that looks like a token or a Turso address) and change nothing | `tools/pa_where.py`, `tools/turso_peek.py`, runbook "Going live on PythonAnywhere" | keep the token only in that file and in a private note; if it is ever shown, replace it (SEC-012, runbook "If the token was shown or pasted somewhere") |

`INFERRED:` overall posture is better than typical small-shop ERPs (CSRF+throttle+audit),
gaps are operational (default creds, HTTP LAN).

## 4. PII map

| Data | Tables | Handling |
|------|--------|----------|
| Client name/phone/address/Urdu name | `client` | business data; exported via XLSX (admin) |
| National ID (FBM rentals) | `fbm_client.identity_card` | sensitive; rentals module `UNVERIFIED` active? |
| User IPs/user-agents/sessions | `user_login_session`, `activity_session` | retained for audit |
| Payment bank details | `payment.bank_name/account_*` | stored plaintext in row (business need) |
| QR tokens | hash+salt only | raw shown once |
| Email addresses | `staff_email`, backup settings | for backup delivery |

Privacy posture: **no third-party analytics/telemetry**; no outbound calls except
configured SMTP (`LOCAL_RUN.md`). Data residency = the PA instance disk + email backups. `VERIFIED`

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Threat model + 10 findings recorded from code study | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added Turso token control and SEC-011 | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Added SEC-012 (a secret typed on a command line was shown outside the console; hidden prompts); token control row updated | AI agent (Arena) | CHG-0020 |
| 2026-12-22 | Added the offline sync API control row and SEC-013 | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added SEC-014 (business data copied into Turso; backups in a public repository) | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | Added the offline pages control row and SEC-015 (unsent entries are stored in the browser) | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Added SEC-016 (the Turso settings live in the WSGI file; what the helper tools show) | AI agent (Arena) | CHG-0024 |
