---
title: Roadmap and Backlog
doc_version: 1.0.7
last_updated: 2026-12-24
owner: UNVERIFIED
status: living
update_triggers: TODO/FIXME/backlog/roadmap change
---

# 21 · Roadmap & Backlog

Sources: TODO/FIXME harvest (1 hit: `app/services/wipe.py:364` — "TODO: add further
ledger consistency fixes"), plan docs, audit findings, gaps found in study. Priorities
MoSCoW: **M**ust / **S**hould / **C**ould / **W**on't (this round).

## 1. Inferred roadmap (from plan docs & audit trail)

```mermaid
timeline
    title AMS delivery history (inferred)
    2026-11-16 : v5.2 build : audit started
    2026-11-18 : QR downloads : logs redesign
    2026-11-19 : v6 audit remediation : integrity detectors : /api floor
    2026-11-21-29 : cash-flow & tasker fixes
    2026-12-05 : decision-ledger filters
    2026-12-10 : tracking-DB separation : living SDLC doc system
```

## 2. Backlog (MoSCoW)

| ID | Item | Priority | Evidence / source |
|----|------|:--------:|-------------------|
| BL-001 | Wire `booking_fifo.py` exact per-allocation FIFO + booked-return links (Phases A–D) | M | `BOOKING_FIFO_RATE_AND_RETURNS_PLAN.md` status "partially implemented" |
| BL-002 | Restore test fixture `AMS_FULL_20261116-044312.amsdb` or re-point 2 tests | M | 2026-12-10 suite run |
| BL-003 | CI pipeline running pytest on push | M | no `.github/` (15 §7) |
| BL-004 | Force default-password change on first login | M | SEC-001 |
| BL-005 | Purge + drop `user.password_plain` column | S | SEC-002 |
| BL-006 | Confirm `/debug/*` endpoint gating | S | SEC-006 |
| BL-007 | Pagination/limits on big ledger & P&L queries | S | 07 §5 perf note |
| BL-008 | Accessibility pass (ARIA, keyboard) on core screens | C | 10 §5 |
| BL-009 | Automated coverage reporting | C | 14 §4 |
| BL-010 | Release tooling (`tools/release.py` for manifest + zip) | C | 15 §7 |
| BL-011 | Decide fate of `fbm_rental` module (activate or remove) | S | Open Q7 |
| BL-012 | Decide fate of tenants feature & `SDLC/` folder | S | Open Q1/Q5 |
| BL-013 | Ledger consistency fixes beyond wipe registry (wipe.py TODO) | S | `wipe.py:364` |
| BL-014 | Security headers review (CSP) w/ iframe tradeoff documented | C | SEC-007 |
| BL-015 | Dependency CVE cadence (manual quarterly OK) | C | SEC-009 |
| BL-016 | DONE 2026-12-22 (CHG-0021): Offline add-on step 4: `/api/sync` (upsert, dedup, `synced_uuids` / `conflicts` / `errors`) + ERP post step for payment promises | M | ADR-0007, ADR-0008 |
| BL-017 | DONE 2026-12-22 (CHG-0023): Offline add-on step 5: PWA layer (manifest, service worker, IndexedDB queue, `Online` / `Offline (Queued: N)` / `Syncing...` badge, Sync Now) | M | ADR-0007 |
| BL-018 | WRITTEN 2026-12-23 (CHG-0024; the owner's live run is still to do, KI-021, KI-027): Offline add-on step 6: PythonAnywhere checklist (commands, env vars, offline -> queue -> reconnect -> verify rows in Turso) | M | ADR-0007 |
| BL-019 | Offline waves 2-4 (proposed; owner confirmed only the pilot): client payments + expenses; direct sales + bookings; deliveries + GRN + stock counts | C | ADR-0007 |
| BL-020 | Decide what happens to old `posted` / `rejected` rows in Turso (cleanup routine; the inbox is outside the ERP backups) | S | SEC-011, SEC-013, R-016 |
| BL-021 | Retry cap and an admin view for offline entries whose ERP step keeps failing (today they are retried on every sync and logged) | S | KI-020, R-021 |
| BL-022 | Make Turso the ERP's main database (the owner's direction, 2026-12-22). Stage 1 = copy the old data (tool done, F-135; first real run 2026-12-24: all rows copied, step 6 failed on sums, fixed by CHG-0026 - the owner's re-run pending). Stage 2 = ADR-0009 (amends ADR-0007), recorded 2026-12-24. Next, each needing the owner's OK: a config-switched database adapter behind the ORM (`APP_DB_BACKEND`: `sqlite` stays the default, `turso` opt-in), proven on the fake Turso; the file-based features (backup, restore, maintenance, health, void purge, tracking database) rewritten; a trial on a copy with the SQLite file kept as the way back; a fresh OK for every core file and every merge. Measured cost: a page runs 11 statements (median) and up to 2,641, each one a network round trip; `/add_direct_sale` is one transaction of 60 statements (Turso allows about 5 s per transaction) | L | KI-023, R-022, ADR-0007, ADR-0009 |

## 3. Recently delivered (context)

Tracking-DB separation (2026-12-10), decision-ledger time filter (12-05), tasker fixes
(11-23/29), cash-flow master-data fixes (11-21/22), v6 audit remediation (11-19).
Offline-entry add-on step 4 (2026-12-22, CHG-0021): `/api/sync` and the post step into the ERP. Full list: root `CHANGELOG_AMSV6.md` + `FIXES-*.md` + [CHANGELOG.md](CHANGELOG.md).

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Backlog seeded (15 items) from TODO/audit/plan harvest | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added BL-016..BL-019 (offline add-on steps 4-6 and later waves) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | BL-016 done; added BL-020 (cleanup of Turso rows) and BL-021 (retry cap, admin view) | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added BL-022 (Turso as the ERP's main database, staged) | AI agent (Arena) | CHG-0022 |
| 2026-12-22 | BL-017 done (offline add-on step 5, device side) | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | BL-018 written (go-live checklist and helpers); the live run is the owner's | AI agent (Arena) | CHG-0024 |
| 2026-12-24 | BL-022 stage 2: ADR-0009 written (switch, one database, our own driver); stage 1 copy still the owner's run | AI agent (Arena) | CHG-0025 |
| 2026-12-24 | BL-022 stage 1 first real run: copy stopped at step 6 on sums; CHG-0026 makes the row-by-row read the proof | AI agent (Arena) | CHG-0026 |
