---
title: ADR-0008 — Offline entries are added to the ERP inside the sync request; a promise's due time is judged by when it was typed
doc_version: 1.0.1
last_updated: 2026-12-22
owner: UNVERIFIED
status: accepted
update_triggers: offline-sync posting, handler contract, late-arrival rule or audit approach change
---

# ADR-0008: Offline entries are added to the ERP inside the sync request

> **Reading note (added in CHG-0023):** in this record "phone" means any device the staff use (a phone, a tablet or a computer): the queue is browser JavaScript, not a Flask part and not a separate app. The decision itself is unchanged.

- **Date:** 2026-12-22
- **Status:** Accepted (the owner answered the open questions of ADR-0007 on 2026-12-22: "post straight away, automatically" and "accept a late promise and show it overdue")
- **Context:** A phone hands entries to `POST /api/sync`; they pass through the Turso table `sync_inbox` and must end up as real ERP records. Three things had to be decided. (1) *Who triggers the adding?* The PythonAnywhere free plan has one worker, no background threads and no scheduled tasks for accounts created after 2026-01-15, so nothing can run "in the background"; a manual "Post pending" button would make staff do an extra step and leave entries waiting. (2) *Late promises.* The normal promise form refuses a due time that is already in the past (`parse_due`). A promise typed at 10:00 for 10:30 that reaches the server at 11:00 would be thrown away although it was valid when typed. (3) *The audit row.* `app/hooks.py` writes a generic `http.post.*` audit row for requests that do not mark themselves as audited; editing that file is outside the approved edit list.
- **Decision:**
  1. **Add the entries inside the same request**, automatically. `POST /api/sync` does: check every entry, save them in Turso (one round trip), read this user's waiting entries (one round trip), hand each to the handler for its kind, write the verdicts back (one round trip). It also picks up leftovers of earlier requests, so nothing is ever stuck.
  2. **Repeat-safe by construction.** The handler first looks for the phone's id (`offline ref <client_uuid>` in the promise's `CREATED` history row, written in the same commit as the promise) and answers with the existing record. A busy-database error is re-raised so the ERP's own `install_busy_retry` can re-run the whole request (safe for the reason above); any other crash rolls back, is logged, and leaves the entry `pending` for the next sync; if Turso cannot be told the verdict after the ERP commit, the entry stays `pending` in Turso and the next sync finds the record by its marker.
  3. **Late promise rule.** The due time is compared with the moment the entry was last edited on the phone (`updated_at`, converted to Pakistan time and never later than the server's own clock, so a phone whose clock runs fast cannot wrongly refuse a future promise). A promise that was valid when typed is **accepted and shows as overdue**; one that was already late when typed is refused with a plain-words reason. The history row records the typed time.
  4. **Audit.** The ERP's own history helper for promises (`blueprints/payment_promises.log`) already marks the request as audited (`note_audit_coverage`), so a request that adds a promise writes no duplicate `http.post.*` row and `app/hooks.py` stays untouched. A request that changes nothing in the ERP keeps the generic row.
  5. **One handler per kind of entry** (`blueprints/offline_sync/handlers/`, a registry keyed by `entity_type`). The table, the route and the phone queue are shared; a later wave adds one file and one registry line. The pilot handler follows the ERP's own rules (admin only, same limits).
  6. **Turso unreachable or not set up** gives HTTP 503 with every entry marked `retry: true`; nothing is lost because the phone keeps its queue until an entry is listed in `synced_uuids`.
  7. **The table heals itself.** Every statement that touches `sync_inbox` carries the `CREATE TABLE IF NOT EXISTS` statements at its front inside the same request (no extra round trip), so a database that was emptied or re-created needs no manual step.
- **Alternatives rejected:** a manual "Post pending" button (extra step, entries wait); a background thread or scheduled task (not available on the free plan); a new ERP table that remembers what was posted (backup and wipe lists, ADR-0005); refusing late promises like the form does (loses valid work); editing `app/hooks.py` for the audit row (not approved, not needed).
- **Consequences:**
  - A sync request keeps the single worker busy while it runs: at most 25 entries, three Turso round trips (each limited by `OFFLINE_SYNC_HTTP_TIMEOUT`, default 20 s) and one ERP commit per entry.
  - The late rule is a deliberate difference from the normal form (BR-021).
  - An entry whose ERP step keeps crashing is retried on every sync with no cap (KI-020, BL-021).
  - The repeat protection (look up the phone's id, then add) is not atomic: two syncs of the same user arriving at the same instant on a host with several workers could add one promise twice (KI-022). The free plan runs one worker, which handles one request at a time.
  - The upsert, the per-statement error handling and a request of about 55 statements are proven against SQLite and the in-process fake Turso only. Step 5 of `tools/turso_check.py` tries exactly these commands on whatever Turso database it is given (it is how the owner proves them live, KI-021); until the owner has run it they remain unproven live.
- **Evidence:** `blueprints/offline_sync/{inbox,posting}.py`, `handlers/{__init__,base,payment_promise}.py`, `routes/sync_api.py`; `tests/test_offline_sync_{inbox,posting,payment_promise,api}.py` (180 tests), 2 more in `test_offline_sync_module.py`, `tools/turso_check.py` step 5 with 13 more tests in `test_offline_sync_check_tool.py` (195 new tests in all); 36 deliberate breakages of the step-4 code and 11 of the check's step 5, each caught by a test.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-22 | Recorded inline posting, repeat-safety, the late-promise rule, the audit approach and the self-healing table (build step 4 of 6) | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Reading note: "phone" means any device (wording only; the decision is unchanged) | AI agent (Arena) | CHG-0023 |
