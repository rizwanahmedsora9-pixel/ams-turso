# KNOWN ISSUES — Database Storage & Logging

> **LIVING DOCUMENT** — storage/logging known issues and tech debt, IDs
> **S-###** (aligned with the register in
> [DATABASE_STORAGE_AUDIT.md](DATABASE_STORAGE_AUDIT.md) §7). General product
> issues live in `sdlc-software-development-loop-cycle/KNOWN_ISSUES_AND_TECH_DEBT.md`
> (KI-###). Never delete history; move items to Resolved with a date.

## Open

| ID | Sev | Issue | Where | Plan |
|---|---|---|---|---|
| S-001 | CRITICAL | Presence heartbeat POSTs insert permanent `audit_log` rows (`http.post.system.activity_heartbeat`) — 83.6% of `audit_log`, ~45 MB/yr | `app/hooks.py::_stamp_actor_on_crud` | Phase 3 rank 1 |
| S-002 | HIGH | Generic `http.*` audit rows duplicate `activity_event`/semantic audit coverage for every successful mutating request | `app/hooks.py::_stamp_actor_on_crud` | Phase 3 rank 2 |
| S-003 | MEDIUM | Login/logout multi-write: skip-list `('login','logout')` never matches real endpoints `auth.login`/`auth.logout` (3 rows per login) | `app/hooks.py`, `app/blueprints/auth.py` | Phase 3 rank 5 |
| S-004 | MEDIUM | ORM capture logs derived-mirror updates (`Material.total` 1,438 rows, `Account.balance*` 505, `PendingBill.amount` reductions 766, bill-no normalization rewrites 908) — ~22% of `activity_event` | `app/services/activity_capture.py::_stage_one` | Phase 3 rank 4 |
| S-005 | HIGH | Write amplification: ~7 `activity_event` rows per direct sale (per-row ORM capture) — accepted trade-off, bounded by retention (collapse option rejected to protect reconstruction) | `app/services/activity_capture.py` | documented; no change |
| S-006 | HIGH | `purge-logs` retention exists but is not in any scheduled maintenance line — tables grow unbounded in practice | `tools/maintenance.py`, deploy docs | Phase 3 rank 3 |
| S-007 | MEDIUM | `audit_log` retention opt-in (`AMS_AUDIT_RETENTION_DAYS`) off by default and boot-time only | `app/services/schema.py::_ensure_audit_log_retention` | Phase 5 approval |
| S-008 | MEDIUM | Duplicate index pairs on `activity_event` (`sid`, `bucket`) + 16 named indexes on one table | `app/migrations/0017_activity_log.sql`, `models/activity.py` | Phase 3 rank 6 |
| S-009 | LOW | `activity_event.request_id`/`status_code` never populated (0/9,813 rows); `g.ams_request_id` never set | `app/services/activity_capture.py` | Phase 3 rank 9 |
| S-010 | LOW | Page-view buckets barely aggregate (6,494 rows/6,747 hits); `/favicon.ico` counted as a page view | `app/hooks.py::_capture_page_view` | Phase 3 rank 8 |
| S-011 | LOW | `import_history_entry` / `migration_row.data_json` have no retention (burst risk 10–20 MB on large migrations) | `app/services/import_jobs.py`, `models/migration.py` | Phase 3 policy / Phase 5 deletion |
| S-012 | LOW | Session rows never expire end-to-end (34/36 `user_login_session` unended; no purge for that table) | `utils/sessions.py`, `activity_capture.purge` | Phase 3 rank 7 |
| S-013 | INFO | `future_account_audit_log` placeholder table (0 rows) kept for registry-extensibility test | `models/core.py` | next schema cleanup |
| S-014 | INFO | Tracking-module event tables (`tasker_event` etc.) have no documented retention lifecycle (near-zero rows today) | tracking DB modules | LOGGING_POLICY §4; revisit on adoption |
| S-016 | INFO | `daily_db_backup_history` uncapped (1 row/day; ~365 rows/yr — negligible but should get a 180-row cap) | `app/services/daily_backup.py` | Phase 3 rank 10 |

## Resolved

| ID | Severity | Issue | Resolved in | Fix |
|---|---|---|---|---|
| S-001 | HIGH | `http.post.system.activity_heartbeat` telemetry rows (83.6% of `audit_log`) | commit `dfdd5ae` (2026-12-20) | `_TECHNICAL_POST_ENDPOINTS` exclusion in `_stamp_actor_on_crud` |
| S-002 | HIGH | `http.*` mirror rows duplicating covered requests | commit `46d7abc` (2026-12-20) | `g.ams_audit_covered` gate + `note_audit_coverage()` at all row writers; safety net kept for uncovered endpoints |
| S-003 | MED | Duplicate `http.post.auth.*` rows + missing logout activity row (skip-list mismatch; dead hook branch) | commit `f8624ee` (2026-12-20) | short-endpoint skip match; `close_login_session` owns all logout facts |
| S-004 | MED | Derived-mirror flips + temp-invoice relinks logged as business edits (~22% of `activity_event`) | commit `bac56e8` (2026-12-20) | `_is_system_generated()` subset rules in ORM capture |
| S-006 | MED | `purge-logs` existed but was never scheduled | commit `7d69dc5` (2026-12-20) | opt-in `AMS_LOG_PURGE_AUTO=1` end-step in `backup-daily` + docs (first real deletion run remains approval-gated) |
| S-008 | LOW | Duplicate `ix_activity_event_sid`/`ix_activity_event_bucket` (750 KB + double writes) | commit `ef8b2fd` (2026-12-20) | migration 0019 drops the 0017-created twins |
| S-009 | LOW | `request_id` never populated (correlation impossible) | commit `b311df8` (2026-12-20) | `g.ams_request_id` set in `_request_log_start`, stamped by `_on_commit` |
| S-010 | LOW | Static asset fetches counted as page views | commit `febf37d` (2026-12-20) | extension skip in `log_page_view` (pdf/csv kept) |
| S-012 | LOW | Sessions never expire: open forever, `user_login_session` unretained | commit `094399c` (2026-12-20) | purge() sweep ends silent-7-day sessions; ended rows retained 90 days |
| S-016 | INFO | `daily_db_backup_history` uncapped | commit `b74476b` (2026-12-20) | 180-row cap in `_record()` |
| S-017 | HIGH | **Discovered during Phase 3:** `tools/maintenance.py` crashed at startup (`NameError: os`) — every command incl. the documented daily backup task | commit `7d69dc5` (2026-12-20) | `import os` added; CLI smoke-tested |
| S-018 | MED | **Discovered during Phase 3:** `presence.close_presence`/`_mirror_to_login_session` were permanent silent no-ops (`text()` + `?` tuples raised ArgumentError swallowed by `except: pass`) | commit `f8624ee` (2026-12-20) | `:named` parameters; covered by the S-003 logout test |

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Document created; S-001…S-014, S-016 logged from the Phase 1 investigation · arena/62046501-amsv6 · (initial)
- 2026-12-20 · Phase 3 implementation: S-001…S-004, S-006, S-008…S-010, S-012, S-016 resolved; S-017/S-018 discovered + fixed · arena/62046501-amsv6 · (Phase 3 commits)
