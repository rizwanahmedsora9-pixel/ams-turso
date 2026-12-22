---
title: Decisions (ADR Index)
doc_version: 1.0.3
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: new ADR
---

# Decisions (ADR Index)

Architecture Decision Records live in [`adr/`](adr/). Never edit an old ADR — supersede it
with a new numbered ADR and note the supersession here.

| ADR | Title | Status | Date |
|-----|-------|--------|------|
| [0000](adr/0000-template.md) | Template | n/a | 2026-12-10 |
| [0001](adr/0001-flask-sqlite-single-store.md) | Flask + SQLite monolith for single-store ERP | Accepted (backfilled) | INFERRED pre-2026 |
| [0002](adr/0002-two-database-tracking-isolation.md) | Separate tracking database (bind `tracking`) | Accepted (backfilled) | 2026-12-10 |
| [0003](adr/0003-no-ci-release-via-manifest-zip.md) | Release via manifest-verified zip (no CI) | Accepted (backfilled); BL-003 to improve | 2026-11 |
| [0004](adr/0004-module-loader-feature-packs.md) | Auto-discovered feature packs with MODULE_CONFIG | Accepted (backfilled) | INFERRED |
| [0005](adr/0005-wipe-table-classification.md) | Classified wipe registry (unknown tables abort) | Accepted (backfilled) | INFERRED |
| [0006](adr/0006-booking-cancellation-returned-allocation.md) | Preserve active sale allocations when cancelling returned booked quantity | Accepted | 2026-12-16 |
| [0007](adr/0007-offline-sync-turso-inbox-addon.md) | Offline entry add-on with a Turso inbox (`sync_inbox`), `requests` driver, no new ERP table | Accepted | 2026-12-22 |
| [0008](adr/0008-offline-sync-post-inside-sync-request.md) | Offline entries are added to the ERP inside the sync request (repeat-safe); a promise's due time is judged by when it was typed | Accepted | 2026-12-22 |

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Index created | AI agent (Arena) | CHG-0001 |
| 2026-12-16 | Linked ADR-0006 for preservation of active sale allocations | AI agent (Arena) | CHG-0010 |
| 2026-12-22 | Linked ADR-0007 (offline-sync add-on, Turso inbox) | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Linked ADR-0008 (inline posting, late-promise rule, audit approach for the offline-sync add-on) | AI agent (Arena) | CHG-0021 |
