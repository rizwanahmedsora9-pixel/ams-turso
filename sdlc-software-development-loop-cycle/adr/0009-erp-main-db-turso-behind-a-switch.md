---
title: ADR-0009 — The ERP's main database moves to Turso behind a switch; SQLite stays the default until a copy-trial passes
doc_version: 1.0.0
last_updated: 2026-12-24
owner: UNVERIFIED
status: accepted
update_triggers: ERP database switch, database driver, or the staged move plan changes
---

# ADR-0009: The ERP's main database moves to Turso behind a switch

- **Date:** 2026-12-24
- **Status:** Accepted — the owner approved this record on 2026-12-24 (PR #7). The direction itself is his (2026-12-22: "Make Turso the ERP's main database", staged); the record was written **before** any core file changes, as stage 2 of BL-022. It amends ADR-0007 (which stays untouched, as all older ADRs do).
- **Context:**
  - **The goal (owner, 2026-12-22):** all business data lives in Turso; offline entries ride up from devices into Turso; the app's files on PythonAnywhere stop growing and only Turso grows.
  - **Today:** the ERP runs on one SQLite file (`APP_DB_PATH`, default `instance/ahmed_cement_v44_fresh.db`) through Flask-SQLAlchemy — about 1,210 `.query.` uses in 150 files. The offline add-on already writes exactly one table, `sync_inbox`, into Turso over HTTPS with `TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` (ADR-0007), and the live five-step check passed against the owner's real database.
  - **Host limits (PythonAnywhere free):** one web worker, no background threads, 100 CPU-s/day, 512 MB disk, Python 3.10, outbound only to allowlisted sites through the proxy `proxy.server:3128`. PythonAnywhere's own help page says: with `requests` "you don't need to do anything special" — other libraries must be configured for the proxy and some cannot use it at all.
  - **Cost, measured on a copy of the real backup:** a page runs 11 statements (median) up to 2,641, and every statement is one network round trip; `/add_direct_sale` is a single transaction of 60 statements; Turso keeps a transaction open for about 5 seconds. At the estimated ≈0.07 s per round trip from PythonAnywhere (`aws-us-east-1`) to the owner's existing database (`aws-us-west-2`), a median page ≈1 s and `/decision_ledger` ≈3 min; a database placed in `aws-us-east-1` is expected ≈10× faster. These are estimates from statement counts, not yet measured on real Turso (BL-022, KI-023).
  - **The two Turso environment variables are already taken by the add-on** (both set ⇒ add-on on), so the ERP cannot infer "use Turso" from them; it needs a switch of its own.
- **Decision:**
  1. **A switch, not a jump.** New setting `APP_DB_BACKEND`, read from the environment: `sqlite` (default) or `turso`. Unset or `sqlite` behaves exactly as today — same engine, same file, byte for byte. `turso` is opt-in and only after the trial below passes.
  2. **One Turso database holds both the ERP's tables and `sync_inbox`**, using the same two environment variables the add-on already reads: one address, one token to manage, one place for every row.
  3. **The driver is our own, built on `requests`.** A small SQLAlchemy dialect (SQLAlchemy's own SQLite dialect with our DBAPI underneath) over the same Hrana-over-HTTPS transport the add-on already proved live. The rules carry over unchanged: thread-free, no embedded replica, HTTPS only to `*.turso.io`, secrets only from the environment, never from the repository.
  4. **No ready-made package fits this host** — the three candidates were checked on PyPI and GitHub on 2026-12-24; each is rejected in "Alternatives rejected" below.
  5. **File-based features are NOT switched by this record.** Daily backup, restore, maintenance, health, void purge, the tracking database, import/export, sessions, reconciliation and photo saving open SQLite files directly today (BL-022). Each is rewritten or kept on its own file in a later step, one at a time, each needing a fresh OK for every core file.
  6. **The staged order stands:** stage 1 (done as a tool) copy the old backup into a NEW, EMPTY Turso database with `tools/turso_import.py` — the first real run is the owner's; stage 2 this record; stage 3 the switch plus driver, proven on the fake Turso; stage 4 a trial on a COPY with the SQLite file kept as the way back; stage 5 flip the live site only after the trial passes and only with a fresh OK per core file.
  7. **Place the copy next to PythonAnywhere.** If the Turso page offers a location when the database is created, choose `aws-us-east-1` (PythonAnywhere runs there); round trips dominate the cost. If the page offers no choice, keep the default and measure the real latency in the trial.
- **Alternatives rejected:**
  - **`sqlalchemy-libsql` 0.2.0** — its only engine dependency is `libsql-experimental`, which Turso deprecated on 2025-06-10; the repository was archived on 2025-06-11 (its README: progress continues at `tursodatabase/libsql-sqlalchemy`, still unreleased at 0.2.0); the package describes itself as "experimental … not production grade"; and it is not built on `requests`, so the PythonAnywhere proxy path would be unproven.
  - **`pylibsql-community` 0.2.0** (released 2026-12-11) — needs Python ≥3.12 while PythonAnywhere has 3.10, so it cannot be installed there at all; Pre-Alpha; built on `httpx`, not `requests`.
  - **Official `libsql` 0.1.11** — Turso's own SQLAlchemy page does not offer a dialect for it; it is a Rust extension whose proxy and thread behaviour on the free worker is unproven.
  - **`libsql-client`** — archived upstream on 2025-06-10 and already declined for the add-on.
  - **Move everything at once** — no way back, and the file features break the moment the main file is gone.
  - **Two databases (ERP in one, inbox in the other)** — double credentials and double backups, and a second pair of environment variables that breaks the add-on's settled contract.
- **Consequences:**
  - Until stage 5 passes, ADR-0007 stands as written: Turso holds exactly one table, `sync_inbox`, and the ERP's own data stays in its SQLite file.
  - In `turso` mode every statement costs a network round trip (the measured/estimated page costs above); the default `sqlite` mode is untouched.
  - The dialect is new code with a large blast radius (the whole ORM): it must pass the fake-Turso tests first and the copy-trial second. SQLAlchemy's full dialect compliance suite is out of scope — the trial measures what the ERP actually runs.
  - One worker stays busy per round trip: pages in `turso` mode queue behind each other (the free plan's single-worker rule, only slower).
  - Two facts stay **unverified until the real trial**: per-statement latency in `aws-us-east-1`, and whether the 60-statement write transaction fits Turso's ~5 s window (BL-022).
- **Evidence:** `tools/turso_import.py` (stage 1 tool; proven against the fake Turso and a full copy of the real backup — 864 requests, 0 differences); `blueprints/offline_sync/db.py` (the transport to reuse); BL-022 in `21_ROADMAP_AND_BACKLOG.md`; CHG-0022; PyPI metadata for `sqlalchemy-libsql`, `pylibsql-community` and `libsql` read on 2026-12-24; Turso's post "New SDKs for Python and SQLAlchemy" (2025-06-10, deprecations); PythonAnywhere help page "403 Forbidden error" (proxy `proxy.server:3128`, `requests` needs no set-up).

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-24 | Recorded the staged decision: `APP_DB_BACKEND` switch, one Turso database for the ERP tables plus `sync_inbox`, our own `requests` driver; three ready-made packages rejected with their reasons (stage 2 of BL-022) | AI agent (Arena) | CHG-0025 |
