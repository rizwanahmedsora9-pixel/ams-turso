# STORAGE OPTIMIZATION PLAN — AMS v6

> **LIVING DOCUMENT** — part of the Database Storage Optimization & Logging
> Elimination program. Evidence: [DATABASE_STORAGE_AUDIT.md](DATABASE_STORAGE_AUDIT.md).
> 2026-12-18 · `arena/62046501-amsv6` · Status: PHASE 2 complete (recommendations
> ranked; nothing implemented yet).

Constraint: **500 MB lifetime database budget.** Priority order for every
change: (1) business/financial data integrity, (2) safety & reversibility,
(3) storage savings, (4) implementation simplicity.

---

## 1. Ranked optimization backlog

Savings measured against the 36-day production window (see audit §5).
Complexity: L = local change + tests · M = cross-module care · H = data migration.

| Rank | Issue | Change | Est. savings | Risk | Complexity | Phase |
|---|---|---|---|---|---|---|
| 1 | S-001 | Exclude technical POST endpoints (heartbeat, theme, due-ack, session-touch) from `_stamp_actor_on_crud`'s `audit_log` write | **−45 MB/yr** (83.6% of `audit_log` growth) | Very low | L | 3 |
| 2 | S-002 | Stop `http.*` `audit_log` rows for operations already covered by `activity_event`/semantic rows; keep flash tagging | −2.5 MB/yr now, scales with traffic; removes structural duplication | Low (must verify per-endpoint coverage) | L | 3 |
| 3 | S-006 | Schedule `purge-logs` (views 30 d / events 365 d / sessions 90 d) in the documented maintenance job | bounds steady state (~−150 MB over 3 years) | Low (default windows generous) | L | 3 (schedule) / 5 (first deletion run) |
| 4 | S-004 | Exclude derived-mirror updates from ORM capture (`Material.total`, `Account.balance*`, identity-normalization rewrites) | −11 MB/yr (~22% of `activity_event` rows) | Medium → mitigated by subset-rule | M | 3 |
| 5 | S-003 | Fix endpoint skip-list mismatch (`auth.login`/`auth.logout`); one audit row + one activity row per auth event | small; prevents duplication class | Very low | L | 3 |
| 6 | S-008 | Drop true duplicate indexes `ix_activity_event_sid`, `ix_activity_event_bucket` | −750 KB one-time + faster writes on the busiest writer | Low | L (reviewed SQL) | 3 |
| 7 | S-012 | Session expiry sweep (mark stale ended_at after 7 d, delete ended after 90 d) | ~1 KB/day + honest Users tab | Low | L | 3 |
| 8 | S-010 | Skip asset paths in page-view capture (`/favicon.ico` etc.); optional hourly aggregation | −2–10% of view rows | Very low | L | 3 |
| 9 | S-009 | Wire `request_id`/`status_code` correctly or stop copying empty values | bytes/row; log quality | Very low | L | 3 |
| 10 | S-011 | Import/migration row lifecycles | bounds burst risk (10–20 MB worst case) | Low (preview first) | M | 3 (policy) / 5 (deletion) |
| 11 | S-007 | Set `AMS_AUDIT_RETENTION_DAYS` for `http.%` rows only, after ranks 1–2 land | caps legacy noise | Medium → filter `action LIKE 'http.%'` only | M | 5 (approval) |
| 12 | S-005 | *(Deferred / rejected)* collapse per-row ORM capture per request | −? but weakens reconstruction | **Do not implement** — retention bounds it instead | — | — |
| 13 | Phase 6 | Storage monitoring (size, monthly growth, top tables, dashboard warnings at 300/350/400/425 MB) with **zero DB writes per check** | prevention | Very low | M | 6 |

Estimated total effect: logging steady state **~15–25 MB** (vs. ~200 MB/yr
unbounded today); business data headroom measured at ~15 MB/yr → the 500 MB
budget supports 20+ years of business growth.

**Phase 3 status (2026-12-20):** ranks 1–10 implemented one commit each
(`dfdd5ae`, `46d7abc`, `7d69dc5`, `bac56e8`, `f8624ee`, `ef8b2fd`,
`094399c`, `febf37d`, `b311df8`, `b74476b`) — S-001, S-002, S-006
(scheduling; the first real purge run stays approval-gated), S-004, S-003,
S-008, S-012, S-010, S-009, S-016.  Rank 11 (S-011 import/migration
lifecycles) is a policy change with Phase-5 deletions; rank 12 (S-005)
remains rejected; rank 13 (Phase 6 monitoring) is next.  S-007 stays
Phase-5.  See `SDLC/CHANGELOG.md` and `TEST_RESULTS.md` for evidence.

**Phase 6 status (2026-12-20): DONE.** `app/services/storage_monitor.py` —
read-only size probe (main + tracking files), threshold classification
(300 warning / 350 review / 400 high / 425 critical against the 500 MB
decimal-MB budget), month-over-month growth + top-5 tables via `dbstat`
(best-effort), dashboard badge + warning banner on `/admin/`, and a
`tools/maintenance.py storage-status` CLI.  The once-a-day snapshot lives in
**`storage_health_snapshot.json`** next to the DB file (the plan named
`health_snapshot.json`, which the app already uses for DB-liveness snapshots —
kept separate to avoid the clash).  Zero DB rows per check; the monitor only
ever *recommends* cleanup previews.

---

## 2. Exact files requiring changes (Phase 3 scope)

| File | Change |
|---|---|
| `app/hooks.py` | `_stamp_actor_on_crud`: technical-endpoint exclusion list; fix skip-list matching (`rsplit('.',1)[-1]`); remove `http.*` rows where coverage exists (keep flash tagging + logout handling) |
| `app/services/activity_capture.py` | `_IGNORED_COLUMNS` / derived-mirror rule (S-004); `log_page_view` asset-path skip (S-010); optional: populate or drop `request_id`/`status_code` copies (S-009); purge extension for `user_login_session` (S-012) |
| `tools/maintenance.py` | add `purge-logs` to the documented/scheduled maintenance flow (S-006) |
| `DEPLOY_PA.md`, `SDLC/09_OPERATIONS_RUNBOOK.md` | document the schedule line (S-006) |
| `app/migrations/` (new `0019_…​.sql`) | `DROP INDEX IF EXISTS ix_activity_event_sid; DROP INDEX IF EXISTS ix_activity_event_bucket;` (S-008) |
| `tests/` | new `tests/test_logging_storage_policy.py` — asserts: heartbeats write 0 `audit_log` rows; login writes exactly 1 audit + 1 activity row; derived-mirror updates write 0 rows; real edits still write rows; purge keeps class A/B windows |
| `SDLC/*` | per AGENTS.md on every merge |

No changes to: `utils/accounting_audit.py`, `record_accounting_audit` call
sites, cash-flow audit writers, business models, transaction logic, routes
that perform business mutations.

---

## 3. Implementation order & safety rules (Phase 3)

One issue per commit, in rank order 1 → 9. After **each** commit:

1. `pytest tests/` (baseline: 310 passed / 2 pre-existing fixture failures / 4 skipped).
2. `python tools/logs_selfcheck.py` (25/25 baseline).
3. Manual smoke: login, sale create, payment, GRN, logout — confirm audit rows
   still appear in Logs tabs for genuine business ops.

Rollback: every change is local and independently revertible; no schema change
except the two index drops (restorable by re-running migration 0017
statements). **Never** delete data in Phase 3 — deletions are Phase 5 only.

---

## 4. Historical cleanup (Phase 5) — previews only, owner approval required

See [DATABASE_CLEANUP_HISTORY.md](DATABASE_CLEANUP_HISTORY.md) for the
approval-gated proposals. Nothing there executes without explicit sign-off.

---

## 5. Phase 6 — storage control system (design)

* A read-only size probe (SQLite: `page_count*page_size` + `dbstat` top-N;
  Postgres: `pg_database_size` + `pg_total_relation_size`) recorded to
  `instance/health_snapshot.json` (file, **not** a DB row) at most once/day.
* Dashboard badge: current size + month-over-month delta + top-3 growing
  tables; thresholds 300/350/400/425 MB.
* Alerting writes at most one state-change row per threshold crossing
  (not per check).
* Never deletes business records; only ever *recommends* a cleanup preview.

---

## 6. Review checklist for storage impact (see also LOGGING_POLICY §5)

Every PR answers: rows/day added at worst case · retained rows · which class ·
which cleanup removes them · MB/year.

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Plan created (ranked backlog S-001…S-012, file map, safety rules, Phase 6 design) · arena/62046501-amsv6 · (initial)
