---
title: ADR-0007 — Offline entry on phones as an auto-loaded add-on with a Turso inbox (no new ERP table)
doc_version: 1.0.3
last_updated: 2026-12-22
owner: UNVERIFIED
status: accepted
update_triggers: offline-sync design, Turso table, sync driver or hosting-limit change
---

# ADR-0007: Offline entry on phones as an auto-loaded add-on with a Turso inbox

> **Reading note (added in CHG-0023):** in this record "phone" means any device the staff use (a phone, a tablet or a computer): the queue is browser JavaScript, not a Flask part and not a separate app. The decision itself is unchanged.

- **Date:** 2026-12-22
- **Status:** Accepted (owner chose each point below while the add-on was designed; the three open points were decided in build step 4: ADR-0008)
- **Context:** Staff want to type entries (first: payment promises) on a phone with weak or no signal, and have them reach the ERP later without duplicates. The ERP runs on the PythonAnywhere **free** tier: one web app, one worker, no background threads in the web process, 512 MB disk, outbound internet only to allow-listed hosts (`*.turso.io` is on the list). The ERP database is SQLite, the backup and wipe code works from fixed table lists and aborts on unknown tables (ADR-0005), and feature packs under `blueprints/` are auto-discovered (ADR-0004). The owner already has a Turso database (URL + token, never shared with the AI agent or stored in the repo).
- **Decision:**
  1. **Inside the ERP, as an add-on package** `blueprints/offline_sync/` found by the module loader (ADR-0004). The free plan allows one web app, so a second app is not possible. The add-on is dormant when no Turso settings exist, and deleting the folder removes it. Existing files change only where unavoidable (`requirements*.txt`, later about 3 lines in `templates/layout.html`).
  2. **Turso holds exactly one table, `sync_inbox`** (14 columns, locked with the owner in build step 1; see 08_DATA_MODEL §3a). It is a delivery inbox, not a second copy of the business data. The ERP's SQLite stays the single source of truth (ADR-0001). **No new ERP table** (a logbook table would have to join the backup and wipe lists, ADR-0005); posting idempotency uses the phone's tag stored in the promise's own event row plus Turso `status` / `posted_ref`.
  3. **Driver: a thin `requests` client for Turso's HTTP API** (`POST <url>/v2/pipeline`, Bearer token), in `blueprints/offline_sync/db.py` with `execute`, `execute_each`, `batch` (one all-or-nothing transaction), and `close`. The owner declined `libsql-client`: it relies on threads (reported to hang in PythonAnywhere web processes, PythonAnywhere forum topic 36376), is about 121 MB, and its upstream repository is archived. `requests` adds about 3.5 MB (measured 2026-12-22 on Python 3.11), follows the PythonAnywhere proxy settings, and every call is one short, finished request that closes its server-side stream. No embedded replicas on the server.
  4. **Idempotent by design:** `client_uuid` is `UNIQUE`; a repeat send never makes a second row. Edits use last-write-wins on `updated_at`, but only while a row is `pending` or `rejected` and only for its author; a `posted` row is locked (implemented and tested in build step 4).
  5. **Plain data rules:** money as whole paisa integers, times as UTC text `YYYY-MM-DDTHH:MM:SS.mmmZ`, `created_by` filled by the server from the login (never by the phone).
  6. **Secrets only in environment variables** `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`. The token is never logged or printed (output shows only its length); the address must be https (plain http only for localhost); a token pasted into the address variable is refused with an explanation.
  7. **Tests never need a Turso account:** a local SQLite-file stand-in (`OFFLINE_SYNC_LOCAL_DB`, tests and laptops only) and a protocol-faithful fake Turso server in `tests/`. The live connection is checked by the owner with `tools/turso_check.py`.
- **Alternatives rejected:** a second PythonAnywhere app (not allowed on free); `libsql-client` (above); embedded local replicas on the server (owner constraint); a new ERP-side posted-log table (backup/wipe conflict); a queue with no Turso at all (the owner wants Turso as the remote database).
- **Consequences:**
  - Works inside the free-tier limits and leaves backups and wipes untouched.
  - One more runtime dependency (`requests` plus four small packages, pinned in `requirements-lock.txt`).
  - Business-sensitive text (party names, amounts, notes) now also sits at a third party until posted rows are cleaned up; see risk R-016 in 22_RISK_REGISTER. `sync_inbox` is outside the ERP's backups.
  - Two stores can briefly disagree (entry posted in the ERP, still `pending` in Turso after a crash); posting must be repeat-safe (R-017).
  - Turso plan limits apply (not measured here).
- **Verification status (2026-12-22):** The client was written from Turso's published protocol (HTTP v2 / Hrana) and is covered by 191 automatic tests, including a fake server that rejects malformed requests. **It had not yet been run against a live Turso database**; the owner ran `python tools/turso_check.py` on PythonAnywhere on 2026-12-22 and it passed (so the connection, the token, the table creation and a write and read-back are proven live).
- **Update (CHG-0020, 2026-12-22):** the check tool now asks for the address and the token in hidden prompts instead of making the owner type `export` / `read` lines (a token was pasted into the wrong place and was shown outside the console). The settings messages explain the usual copy/paste slips in plain words. 227 offline-sync tests pass. Live Turso is still unverified.
- **Update (CHG-0021, 2026-12-22):** the live check on PythonAnywhere passed (5 of 5 steps of the check as it was then; the token was not shown). Since this change the check has a sixth step that tries the sync commands (step 5 of 6). Build step 4 is done: the owner chose to add entries to the ERP **inside the sync request** and to **accept a late promise and show it overdue**; both, and the audit approach (`note_audit_coverage` through the promise's own history helper, no `app/hooks.py` edit), are recorded in [ADR-0008](0008-offline-sync-post-inside-sync-request.md). The upsert and per-statement error handling still have to be confirmed on live Turso: the owner runs `tools/turso_check.py` (KI-021).
- **Evidence:** `blueprints/offline_sync/{__init__,config,db,local_db,schema,inbox,posting}.py`, `handlers/`, `routes/`, `tools/turso_check.py`, `tests/test_offline_sync_*.py`, `tests/offline_sync_fake_turso.py`, `requirements.txt`, `requirements-lock.txt`.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-22 | Recorded the offline add-on, the Turso `sync_inbox` inbox and the `requests` driver (build step 3 of 6) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Open points decided (ADR-0008); live connection check passed; step 4 files added to the evidence | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Reading note: "phone" means any device (wording only; the decision is unchanged) | AI agent (Arena) | CHG-0023 |
