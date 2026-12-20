# TEST RESULTS — Database Storage Optimization & Logging Elimination

> **LIVING DOCUMENT** — actual executed results only. Every entry records the
> command, environment and real outcome. Nothing is claimed as passing that
> was not run.
> 2026-12-18 · `arena/62046501-amsv6` · Python 3.13 venv (`.venv`), Flask 3.1.3, pytest 8.4.2
> 2026-12-20 · Phase-3 verification entries appended · `arena/62046501-amsv6`

---

## TR-2026-12-18-1 · Pre-change baseline (PHASE 1 — no code changed)

**Command:** `.venv/bin/python -m pytest tests/ -q`
**Result:** `2 failed, 310 passed, 4 skipped in 982.64s (0:16:22)`

| Outcome | Detail |
|---|---|
| Passed | 310 |
| Skipped | 4 (PDF/layout tests without optional fixtures) |
| Failed (pre-existing) | `tests/test_full_db_import_progress.py::test_json_upload_keeps_session_and_returns_report` |
| Failed (pre-existing) | `tests/test_full_db_snapshot_import.py::test_production_snapshot_upload` |

The 2 failures are the **known pre-existing** failures documented in
`FIXES-2026-12-10-tracking-database-separation.md`: they require the missing
fixture `OLD DATABASES WHICH WE NEED TO MIGRATE SAFELY IN NEW SCHEMA/AMS_FULL_20261116-044312.amsdb`
and fail identically on the base commit. They are unrelated to this program.

## TR-2026-12-18-2 · Logging pipeline self-check baseline

**Command:** `.venv/bin/python tools/logs_selfcheck.py`
**Result:** `SELF-CHECK PASSED — 25/25 checks` (isolated copy; real database untouched)

Checks cover: bad/good login recording, create/update/soft-delete capture with
field diffs, failed-save writes nothing, page-view recording, all 9 Logs tabs
render, `/api/activity/state`, session redirects, retention purge runs.

## TR-2026-12-18-3 · Read-only snapshot measurements (evidence for the audit)

**Command:** read-only SQL (`file:…?mode=ro`) against
`old data bases/AMS_FULL_20261216-080313.amsdb`
**Result:** 100 tables counted; per-table row/byte totals, `dbstat` page
totals, per-day/per-action/per-field breakdowns of `audit_log` and
`activity_event` — all figures in
[DATABASE_STORAGE_AUDIT.md](DATABASE_STORAGE_AUDIT.md) come from these queries.
No writes were made (connection opened read-only).

## TR-2026-12-20-1 · PHASE 3 policy suite (per commit, `tests/test_logging_storage_policy.py`)

**Command:** `.venv/bin/python -m pytest tests/test_logging_storage_policy.py -q`
**Result:** run after **every** one of the 10 Phase-3 commits; counts grew
2 → 5 → 9 → 10 → 11 → 12 → 13 and every run was fully green at its commit:

| After commit | Tests | Result |
|---|---|---|
| `dfdd5ae` (S-001) | 2 | `2 passed` |
| `46d7abc` (S-002) | 4 (login 1-audit-1-activity, business create) | `4 passed` |
| `f8624ee` (S-003) | 5 (+logout/presence) | `5 passed` |
| `bac56e8` (S-004) | 9 (+mirrors/normalization silent, real edits kept) | `9 passed` |
| `094399c` (S-012) | 10 (+session sweep) | `10 passed` |
| `febf37d` (S-010) | 11 (+asset skip) | `11 passed` |
| `b311df8` (S-009) | 12 (+request_id) | `12 passed` |
| `b74476b` (S-016) | 13 (+backup-history cap) | `13 passed` |

Final: **13 passed**.  Every negative case is proven by a companion
positive case (a mirrored field flip logs nothing; a name edit in the same
flush still logs with the name diff; a temp-invoice relink logs nothing; a
genuine renumber still logs).

## TR-2026-12-20-2 · Logging pipeline self-check (after every commit)

**Command:** `.venv/bin/python tools/logs_selfcheck.py`
**Result:** `SELF-CHECK PASSED — 25/25 checks` after **all 10** Phase-3
commits (re-run each time; no check regressed at any point).

## TR-2026-12-20-3 · Targeted business regression (post S-002; re-run post S-003)

**Commands & results:**

| Command | Result |
|---|---|
| `pytest tests/test_tracking_db.py tests/test_tasker.py tests/test_payment_promises.py tests/test_client_followup.py -q` | `66 passed, 1 skipped` in 225 s |
| `pytest tests/test_account_payment_edit_time.py tests/test_booking_cancellation.py -q` | `15 passed` |
| `pytest tests/test_direct_sale_booked_due_flow.py tests/test_entries_register.py -q` (post S-004) | `10 passed` |

Nothing in payment editing, booking cancellation, sales flow, entries
register, tracking or task/promise/follow-up modules regressed.

## TR-2026-12-20-4 · Maintenance CLI + purge functional smoke (S-006 / S-012)

**Commands:** `tools/maintenance.py --help`, `daily-status`, `backup-daily
--no-email` with `AMS_LOG_PURGE_AUTO` off and on, `purge-logs` — all against
throwaway `/tmp` databases (never the real one).
**Result:** CLI previously crashed at startup (`NameError: os`) and now
works for every subcommand.  With the flag **off** (default) the daily run
performs no purge; with it **on**, seeded 400-day-old rows were purged with
exact counts reported (`10/10`), and the session sweep ended stale-open
sessions at their real last activity while deleting 400-day-ended rows from
both session tables (covered by `test_purge_ends_stale_open_sessions_and_deletes_long_ended`).

## TR-2026-12-20-5 · Full suite after Phase 3

**Command:** `.venv/bin/python -m pytest tests/ -q`
**Result:** `2 failed, 323 passed, 4 skipped in 971.55s (0:16:11)`

| Outcome | Detail |
|---|---|
| Passed | 323 (= 310 baseline + 13 new policy tests) |
| Skipped | 4 (unchanged) |
| Failed (pre-existing, unchanged) | `tests/test_full_db_import_progress.py::test_json_upload_keeps_session_and_returns_report` |
| Failed (pre-existing, unchanged) | `tests/test_full_db_snapshot_import.py::test_production_snapshot_upload` |

Both failures are the same missing-fixture failures as the TR-2026-12-18-1
baseline (they need
`OLD DATABASES WHICH WE NEED TO MIGRATE SAFELY IN NEW SCHEMA/AMS_FULL_20261116-044312.amsdb`,
which is not in this checkout) and fail identically on the base commit.
**No regressions from the Phase-3 changes.**

## TR-2026-12-20-6 · Phase 6 storage monitoring

**Command:** `.venv/bin/python -m pytest tests/test_storage_monitor.py -q`
**Result:** `4 passed` — threshold boundaries (300/350/400/425 exact),
`storage_status()` twice writes **zero** DB rows (activity_event, audit_log,
backup history, login sessions all unchanged), `/admin/` renders the storage
badge, and the warning + CRITICAL banners appear when the probe reports a
threshold-crossing size (monkeypatched).

**Command:** `.venv/bin/python tools/maintenance.py storage-status`
**Result:** JSON size report on a throwaway DB (`2.5 MB, level ok`) — CLI
works end-to-end.  Policy suite re-run after the change: `13 passed`.

## TR-2026-12-20-7 · Phase-5 cleanup preview tool (SELECT-only)

**Command:** `.venv/bin/python tools/cleanup_preview.py --db "old data bases/AMS_FULL_20261216-080313.amsdb"`
**Result:** exact per-CLN counts (also cross-checked against an independent
read-only probe — identical): CLN-001 16,480 heartbeat rows (2026-11-19 →
2026-12-16); CLN-002 2,709 generic `http.*` rows (top actions recorded);
CLN-003 0; CLN-004 0; CLN-005 0 ended>90d (34 + 25 open rows excluded by
predicate); CLN-006 1,942 derived-only rows with 1 mixed row spared and 20
samples emitted.  **Nothing was deleted** — the tool contains SELECT
statements only.  Recorded in `DATABASE_CLEANUP_HISTORY.md` with frozen
predicates and the execution runbook.

## TR-2026-12-20-8 · Full suite after Phase 6 + preview tooling

**Command:** `.venv/bin/python -m pytest tests/ -q`
**Result:** `2 failed, 327 passed, 4 skipped in 973.58s (0:16:13)`

327 = 310 baseline + 13 policy tests + 4 storage-monitor tests.  The 2
failures are the same pre-existing missing-fixture pair as every baseline
run.  **No regressions from Phase 6 or the preview tooling.**

## TR-2026-12-20-9 · Production cleanup execution (Phase 5, owner-approved)

**Command:** the single-block runbook on the production server (PA account
`mirzazain90`, 2026-12-20 19:20–19:22) — safety check → preview → approved
deletes → `VACUUM` → after-preview → `storage-status`, then one
`backup-daily` run with `AMS_LOG_PURGE_AUTO=1`.
**Result (all figures from the live console output):**

| Check | Result |
|---|---|
| Safety check before delete | user 7, client 218, direct_sale 1042, payment 246, audit_log 22,031, activity_event 22,986 — real production DB confirmed |
| Backup taken | `backup_20261220_192120` (53,194,752 B, `integrity: ok`, sha256 recorded) + `instance/*.bak-20261220` |
| Deleted (CLN-001…006) | 18,582 + 2,577 + 434 + 0 + 0 + 2,082 = **23,675 rows** — deleted counts match the previews exactly |
| After-preview | CLN-001 0 · CLN-002 297 (intended freeze-list tail) · CLN-003 10 → removed by the same day's `log_purge` (10) · CLN-004 0 · CLN-006 0 with 4 mixed rows kept |
| `VACUUM` | **53.0 MB → 44.1 MB** |
| `storage-status` | 44.3 MB / 500 MB = **8.9%, level: ok** |
| Business counts after | users 7, clients 218, direct_sales 1,042, payments 246, entries 2,232 — **unchanged** |
| Daily purge side-run | `stale_ended` 17 activity_session + 26 user_login_session sessions ended at real last activity (S-012 sweep working on production) |

---

## Planned regression matrix (PHASE 4 — to be executed after Phase 3 changes)

| Area | Test | Status |
|---|---|---|
| Admin login / user login / logout | suite + self-check + manual | pending |
| Multiple simultaneous sessions / online display / expiration | self-check + manual | pending |
| Heartbeat writes 0 `audit_log` rows | **new test** `tests/test_logging_storage_policy.py` | pending |
| Login writes exactly 1 audit + 1 activity row | new test | pending |
| Sales create/edit/void produce activity rows | suite (`test_direct_sale_booked_due_flow` etc.) + new test | pending |
| Bookings, payments, refunds, GRNs, returns, adjustments | suite (278→310 tests) | pending |
| Ledgers, cash flow, P&L | suite | pending |
| Financial audit rows unchanged in count/shape | new assertions | pending |
| Derived-mirror updates write 0 rows; real edits write rows | new test | pending |
| Purge windows (views 30 / events 365 / sessions 90) | self-check + new test | pending |
| Storage probe (Phase 6) | new test | pending |

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Baselines TR-1…TR-3 recorded (310 passed / 2 pre-existing fails / 4 skipped; self-check 25/25) · arena/62046501-amsv6 · (initial)
- 2026-12-20 · Phase-3 verification TR-2026-12-20-1…5 recorded (policy suite 13 passed; self-check 25/25 per commit; targeted regressions green; full suite 323 passed / same 2 pre-existing fails / 4 skipped) · arena/62046501-amsv6 · (Phase 3 commits)
- 2026-12-20 · Phase-6 + Phase-5-preview verification TR-2026-12-20-6…8 recorded (storage monitor 4 passed; cleanup preview tool exact counts; full suite 327 passed / same 2 pre-existing fails / 4 skipped) · arena/62046501-amsv6 · (this commit)
- 2026-12-20 · TR-2026-12-20-9 recorded: production cleanup execution verified end-to-end (deleted counts == previews; after-preview zeros; VACUUM 53.0→44.1 MB; storage-status 8.9% level ok; business counts unchanged) · arena/118a5b48-amsv6 · (this commit)
