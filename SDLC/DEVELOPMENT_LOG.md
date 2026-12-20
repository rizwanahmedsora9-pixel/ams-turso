# DEVELOPMENT LOG — Database Storage Optimization & Logging Elimination

> Working log of the program: what was done in each phase, what was learned,
> what happens next. One entry per phase/work session.

---

## 2026-12-18 · PHASE 1 — Investigation (complete)

**Goal:** study the entire application and produce the logging inventory.
No code changes; no production data touched.

**What was done:**

1. Recursive study of the repo: Flask app factory (`app/__init__.py`), request
   hooks (`app/hooks.py`), 20+ blueprints, 80+ services, 20 model modules,
   18 migrations, frontend pollers (`templates/layout.html`, `static/*.js`),
   tools & tests.
2. Traced every DB logging write from trigger → route → service → table:
   16 write families (W-01…W-16) documented in
   [DATABASE_STORAGE_AUDIT.md](DATABASE_STORAGE_AUDIT.md) §3.
3. Measured real storage against the production snapshot
   `old data bases/AMS_FULL_20261216-080313.amsdb` (read-only): 25.1 MB file,
   86% of row bytes is `activity_event` + `audit_log`; 83.6% of `audit_log` is
   `http.post.system.activity_heartbeat` (16,480 rows in 36 days).
4. Identified 6 duplicate-logging findings (DUP-1…DUP-6) and 15 issues
   (S-001…S-015); classified every table A–F; produced growth projections
   (~200–230 MB/yr logs unbounded vs ~15 MB/yr business).
5. Established [LOGGING_POLICY.md](LOGGING_POLICY.md) and the ranked
   [STORAGE_OPTIMIZATION_PLAN.md](STORAGE_OPTIMIZATION_PLAN.md).
6. Registered cleanup previews CLN-001…CLN-006 in
   [DATABASE_CLEANUP_HISTORY.md](DATABASE_CLEANUP_HISTORY.md) — **nothing
   deleted**.
7. Ran test baselines: pytest 310 passed / 2 pre-existing fixture failures /
   4 skipped; `tools/logs_selfcheck.py` 25/25.

**Key learnings:**

* The heartbeat presence write is already the right pattern (upsert, no
  inserts) — the damage is done by the *generic mutating-request hook* that
  wraps every POST in a permanent audit row.
* The ORM capture engine is high-quality (transactional staging, failed saves
  log nothing, field-level diffs) but over-captures derived mirrors.
* Retention tooling exists (`purge-logs`) but is unscheduled — the fix for
  unbounded growth is half-built.
* Duplicate indexes on `activity_event` came from migration 0017 + model
  `index=True` double-creation.

**Next:** PHASE 3 — safe implementation, one issue per commit in plan rank
order (S-001 first), full suite + self-check after each.

---

## 2026-12-20 · PHASE 3 — implementation (one issue per commit, rank order)

**Done — 10 commits, each with its own tests:**

1. `dfdd5ae` **S-001** — `_TECHNICAL_POST_ENDPOINTS` (heartbeat, theme, due-ack)
   excluded from `_stamp_actor_on_crud`; short-endpoint matching.
2. `46d7abc` **S-002** — `g.ams_audit_covered` gate: `http.*` safety-net rows
   only when no semantic/activity row covered the request.  Fixed the latent
   `UnboundLocalError` in `record_accounting_audit` discovered by the
   self-check.
3. `f8624ee` **S-003** — one authoritative login/logout record each; dead hook
   branch removed; `close_login_session` owns logout facts.  Fixed the latent
   `close_presence` no-op (`text()`+`?` → ArgumentError swallowed).
4. `7d69dc5` **S-006** — `AMS_LOG_PURGE_AUTO` end-step in `backup-daily`
   (approval-gated, default off) + docs.  Fixed the latent `NameError: os`
   that crashed every `tools/maintenance.py` command.
5. `bac56e8` **S-004** — `_is_system_generated()`: derived mirrors
   (`Material.total`, `Account.balance*`) and temp-invoice→final-bill relinks
   no longer log; real edits and renumbers keep full diffs.
6. `ef8b2fd` **S-008** — migration 0019 drops duplicate activity_event
   indexes (750 KB + doubled writes).
7. `094399c` **S-012** — purge() sweep: ends silent-7-day sessions at their
   real last activity; ended `user_login_session` rows join the 90-day
   retention.
8. `febf37d` **S-010** — page-view buckets skip asset fetches (pdf/csv kept).
9. `b311df8` **S-009** — `g.ams_request_id` per request, stamped on rows.
10. `b74476b` **S-016** — `daily_db_backup_history` capped at 180 rows.

**Verification:** policy suite grew to 13 tests (13 passed each commit);
`tools/logs_selfcheck.py` 25/25 after every commit; targeted regressions
(tracking/tasker/promises/followup 66 passed 1 skipped; account-payment-edit +
booking-cancellation 15 passed; direct-sale + entries register 10 passed);
full suite run recorded in `TEST_RESULTS.md`.  Phase 5 deletions (CLN-001…006)
remain PROPOSED awaiting explicit owner approval.

**Next:** PHASE 6 — storage monitoring thresholds (S-015 design in audit doc
§7.1), then the Phase 5 preview package on request.

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Log created; Phase 1 entry · arena/62046501-amsv6 · (initial)
- 2026-12-20 · Phase 3 implementation entry · arena/62046501-amsv6 · (10 commits)
