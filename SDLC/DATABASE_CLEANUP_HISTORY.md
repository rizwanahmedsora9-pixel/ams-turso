# DATABASE CLEANUP HISTORY — AMS v6

> **LIVING DOCUMENT** — append-only record of every historical data cleanup:
> preview → backup → **owner approval** → execution → verification.
> Part of the Database Storage Optimization & Logging Elimination program.
> 2026-12-18 · `arena/62046501-amsv6`

## Rules (non-negotiable)

1. No deletion of historical records without a completed preview (exact rows,
   reason, recoverable size, dependency check) in this log.
2. No deletion without a verified backup taken immediately before.
3. No deletion without **explicit owner approval** recorded in this log.
4. Execute inside a transaction where practical; verify deleted row counts.
5. Test affected application features after every cleanup.
6. **Never** delete: sales, payments, customer/supplier ledgers, GRNs,
   inventory movements, booking allocations, financial audit history
   (class A), security history, reconciliation records.
7. Never `TRUNCATE` business tables. Never `CASCADE` as a shortcut.

---

## Proposals awaiting owner approval

> Status legend: `PROPOSED` = preview complete, waiting for approval ·
> `APPROVED` = owner signed off, not yet executed · `DONE` = executed + verified.

### CLN-001 · `audit_log` heartbeat telemetry rows · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `audit_log` WHERE `action = 'http.post.system.activity_heartbeat'` |
| Why unnecessary | Pure presence telemetry; the same liveness is stored by `activity_session` upserts and `user_login_session.last_seen_at`. Zero business/security content. |
| Measured volume | 16,480 rows (83.6% of `audit_log`) at 2026-12-16 snapshot |
| Estimated recoverable storage | ~2.7 MB heap now; grows ~45 MB/yr until S-001 ships |
| Application dependencies | None. No route, report, or UI reads this action (Logs tabs show it only via the generic stream). |
| Cleanup preview | `SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM audit_log WHERE action='http.post.system.activity_heartbeat';` → run and paste result here before execution |
| Backup | required (full DB copy) |
| Approval | ☐ owner signature / date: __________ |

### CLN-002 · `audit_log` generic `http.*` rows duplicating captured events · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `audit_log` WHERE `action LIKE 'http.%'` AND action NOT IN (any endpoint verified to lack other audit coverage — freeze list in preview) |
| Why unnecessary | Every business operation already has `activity_event` rows (payloads + diffs) or a semantic `audit_log` row; `http.*` rows carry only path+status. |
| Measured volume | ~2,400 non-heartbeat `http.*` rows / 36 days |
| Estimated recoverable storage | ~0.5 MB now |
| Application dependencies | Verify each endpoint group keeps ≥1 audit source before deleting (checklist in preview). |
| Cleanup preview | per-action counts + coverage matrix, pasted here |
| Backup | required |
| Approval | ☐ owner signature / date: __________ |

### CLN-003 · `activity_event` page-view rows older than 30 days · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `activity_event` WHERE `category='view'` AND `occurred_at < now()-30d` (matches `purge(retention_days_views=30)`) |
| Why unnecessary | Aggregated usage analytics; no business content. 30-day window documented in LOGGING_POLICY. |
| Measured volume | with current traffic ≈ 7,200 rows/30 d steady state |
| Estimated recoverable storage | ~2–3 MB rolling |
| Application dependencies | Logs → “Page views” tab filters default to recent ranges. |
| Cleanup preview | `purge-logs --views-days 30` dry-run count |
| Backup | required (or run inside the maintenance backup window) |
| Approval | ☐ owner signature / date: __________ |

### CLN-004 · `activity_event` non-view rows older than 365 days · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `activity_event` WHERE `category<>'view'` AND `occurred_at < now()-365d` |
| Why unnecessary | Year-old CRUD snapshots beyond the documented retention window; class A/B financial history lives in `accounting_audit_log` + business tables and is untouched. |
| Estimated recoverable storage | reaches ~35–45 MB/yr of flow before steady state |
| Application dependencies | Logs tabs (default views are recent). Older evidence remains in `audit_log` semantic rows + business rows. |
| Cleanup preview | counts by category before deletion; **owner confirms 365-day window** |
| Backup | required |
| Approval | ☐ owner signature / date: __________ |

### CLN-005 · ended `user_login_session` / `activity_session` rows older than 90 days · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `user_login_session` WHERE `ended_at IS NOT NULL AND ended_at < now()-90d` (plus stale-row marking per S-012); same for `activity_session` |
| Why unnecessary | Session diagnostics with a documented 90-day window; active sessions never touched. |
| Estimated recoverable storage | small (~KB scale) |
| Application dependencies | Sessions/Users pages show recent sessions only. |
| Cleanup preview | row counts + confirmation that `ended_at IS NULL` rows are excluded |
| Backup | required |
| Approval | ☐ owner signature / date: __________ |

### CLN-006 · derived-mirror `activity_event` update rows (S-004 class) · PROPOSED (2026-12-18)

| Field | Value |
|---|---|
| Exact records | `activity_event` WHERE `category='update'` AND `action IN ('update:Material','update:Account')` AND `changed_json` contains only derived fields (`total`, `balance`, `balance_minor`) — exact predicate frozen in preview |
| Why unnecessary | System-generated mirror updates, fully rebuildable (`_rebuild_material_totals`, ledger sums); authoritative money movement is in `account_transaction` + `accounting_audit_log`. |
| Measured volume | ~1,900 rows / 36 days (Material.total 1,438 + Account.balance 505) |
| Estimated recoverable storage | ~0.5 MB/36 d ≈ 5 MB/yr |
| Application dependencies | Logs “Entries edited” tab loses only noise rows. Predicate must spare any row that also changed a real field. |
| Cleanup preview | count + 20 sample rows printed for owner review |
| Backup | required |
| Approval | ☐ owner signature / date: __________ |

---

## Preview results — MEASURED 2026-12-20 (read-only)

Executed with `tools/cleanup_preview.py` (SELECT-only) against the production
snapshot `old data bases/AMS_FULL_20261216-080313.amsdb` (reference time =
the snapshot's own latest timestamp, 2026-12-16 13:02).  The same tool
re-measures the **live** database immediately before any approved execution.

| CLN | Predicate (frozen) | Rows to delete (measured) | Notes |
|---|---|---|---|
| CLN-001 | `audit_log WHERE action='http.post.system.activity_heartbeat'` | **16,480** (2026-11-19 → 2026-12-16) | 83.6% of `audit_log`; ~2.7 MB heap + share of its indexes |
| CLN-002 | `audit_log WHERE action LIKE 'http.%' AND action <> 'http.post.system.activity_heartbeat'` | **2,709** across 100+ actions (top: `http.post.sales.add_direct_sale` 1,022 · `add_transaction` 282 · `add_client` 218 · `add_booking` 187 · `auth.login` 40) | every listed endpoint is covered by `activity_event` create/update rows (S-002 coverage work, self-check 25/25); at execution the tool's per-action table is reviewed once more and any action with zero counterpart activity rows is frozen out |
| CLN-003 | `activity_event WHERE category='view' AND occurred_at < now-30d` | **0** at snapshot time | nothing older than 30 days yet; the rolling `purge-logs` (S-006) enforces this window from now on — CLN-003 executes as a no-op unless rows have aged |
| CLN-004 | `activity_event WHERE category<>'view' AND occurred_at < now-365d` | **0** at snapshot time | data span is only 27 days; same rolling-retention note |
| CLN-005 | ended sessions `WHERE ended_at IS NOT NULL AND ended_at < now-90d` (both session tables) | **0** deletable; 34 + 25 open rows **excluded by predicate** | the S-012 sweep ends the 25 + 15 silent-open rows at their real last activity; deletions follow only after they age 90 days past `ended_at` |
| CLN-006 | `activity_event` update rows whose `changed_json` fields ⊆ {`total`, `balance`, `balance_minor`} (JSON-subset rule; mixed rows spared) | **1,942** (1 mixed row kept) | ~0.5 MB heap; 20 sample rows printed by the tool for owner review |

**Total immediately recoverable at snapshot time: 21,131 rows ≈ 3.6 MB heap**
(CLN-001 + CLN-002 + CLN-006).  SQLite does not shrink the file on DELETE:
after an approved deletion run, `VACUUM` in a maintenance window reclaims the
freed pages (rebuilds the file; take the backup first — see below).

## Execution runbook (per approved CLN — nothing runs without the signature above)

1. **Backup:** `venv/bin/python tools/maintenance.py backup-now` (validated
   backup + name recorded in the approval row below).
2. **Re-preview:** `venv/bin/python tools/cleanup_preview.py` on the live DB;
   paste the numbers into the approval row.  If a count is unexpectedly 0 or
   wildly different from the table above, STOP and re-review.
3. **Delete** only the approved CLN's predicate (SQL below), inside one
   transaction, then re-run the preview and paste the after-counts.
4. **Reclaim space** once (after the approved set, not per CLN): `VACUUM;`
   in a maintenance window.
5. **Verify:** `tools/logs_selfcheck.py` 25/25 + `pytest tests/ -q`; record in
   `TEST_RESULTS.md` and append the Executed-cleanups row.

Frozen predicates:

```sql
-- CLN-001
DELETE FROM audit_log WHERE action = 'http.post.system.activity_heartbeat';

-- CLN-002 (after per-action coverage re-check; add NOT IN (freeze list))
DELETE FROM audit_log
 WHERE action LIKE 'http.%' AND action <> 'http.post.system.activity_heartbeat';

-- CLN-003 (rolling window; expect 0 unless rows aged)
DELETE FROM activity_event WHERE category = 'view'
 AND occurred_at < datetime('now', '-30 days');

-- CLN-004 (rolling window; expect 0 unless rows aged)
DELETE FROM activity_event WHERE category <> 'view'
 AND occurred_at < datetime('now', '-365 days');

-- CLN-005 (NEVER touches open sessions)
DELETE FROM user_login_session
 WHERE ended_at IS NOT NULL AND ended_at < datetime('now', '-90 days');
DELETE FROM activity_session
 WHERE ended_at IS NOT NULL AND ended_at < datetime('now', '-90 days');

-- CLN-006: id list produced by tools/cleanup_preview.py (JSON-subset rule),
-- deleted WHERE id IN (...); mixed rows are never in the list.
```

## Executed cleanups

*(one append per run: date, proposal ID, SQL/predicate, backup name, rows
deleted (vs preview), verification steps, tester.  The two PRG rows below are
task-sanctioned retention mechanics exercised on test databases only — no
production rows were deleted.  No CLN preview has been executed yet: those
fill this section only after explicit owner approval.)*

| Proposal | Date | SQL / predicate | Backup name | Rows deleted (vs preview) | Verification | Tester |
|---|---|---|---|---|---|---|
| PRG-01 (task-sanctioned retention, **not** a CLN preview) | 2026-12-20 | `purge()` S-012: DELETE ended `activity_session`/`user_login_session` rows older than 90 days + END silent-7-day sessions (opt-in schedule `AMS_LOG_PURGE_AUTO=1`, default OFF; run manually in tests only) | n/a — test databases only; **no production rows touched** | production: **0**; tests: verified deletes on fixtures only | `tests/test_logging_storage_policy.py::test_purge_ends_stale_open_sessions_and_deletes_long_ended` (13/13 policy suite), `tools/logs_selfcheck.py` 25/25 | AI agent (Arena), approved by owner task brief (session cleanup >90 days explicitly sanctioned) |
| PRG-02 (task-sanctioned bound, **not** a CLN preview) | 2026-12-20 | `_record()` S-016: DELETE `daily_db_backup_history` rows beyond newest 180 | n/a | production: **0** (feature lands with next deploy; trims on future backup runs) | `tests/test_logging_storage_policy.py::test_backup_history_is_capped_at_180_rows` | AI agent (Arena), approved by owner task brief |
| **CLN-001** | 2026-12-20 | `DELETE FROM audit_log WHERE action='http.post.system.activity_heartbeat'` | `backup_20261220_192120` (53,194,752 B, integrity ok, sha256 recorded) + `instance/*.bak-20261220` | **18,582** (preview 18,582 — exact match; span 2026-11-19 → 2026-12-20) | after-preview `rows: 0` | owner (PA account `mirzazain90`) via approved runbook |
| **CLN-002** | 2026-12-20 | `DELETE FROM audit_log WHERE action IN (...)` — the 22 verified-covered `http.*` actions only (freeze-list rule) | same | **2,577** (preview 2,874 total; 297-row tail kept by design: report runs, reminder posts, rare endpoints = only historical trace) | after-preview shows exactly the intended 297-row tail (reports 98+15, reminders 10, rare actions) | owner via runbook |
| **CLN-003** | 2026-12-20 | `DELETE FROM activity_event WHERE category='view' AND occurred_at < now-30d` | same | **434** (preview 444; the 10-row difference = SQLite UTC `datetime('now')` vs PKT-stored timestamps rounding window — those 10 were removed minutes later by the same day's `log_purge` run: `activity_event: 10`) | after-preview 10 → 0 after the daily purge | owner via runbook |
| **CLN-004** | 2026-12-20 | `DELETE FROM activity_event WHERE category<>'view' AND occurred_at < now-365d` | same | **0** (preview 0 — nothing old enough) | after-preview 0 | owner via runbook |
| **CLN-005** | 2026-12-20 | `DELETE … WHERE ended_at IS NOT NULL AND ended_at < now-90d` (both session tables) | same | **0 + 0** (preview 0 deletable; 42 + 33 open rows excluded by predicate) | after-preview unchanged; the 19:21 `log_purge` run's S-012 sweep ENDed 17 + 26 silent sessions at their real last activity (ending ≠ deleting) | owner via runbook |
| **CLN-006** | 2026-12-20 | JSON-subset rule: `update:Material`/`update:Account` rows whose `changed_json` fields ⊆ {`total`,`balance`,`balance_minor`} | same | **2,082** (preview 2,082; 4 mixed rows spared) | after-preview `rows: 0`, `kept_mixed_rows: 4` | owner via runbook |

**Production execution summary (2026-12-20, account `mirzazain90`):**
23,675 rows deleted in the approved run (+10 residue by the daily purge).
`VACUUM`: **53.0 MB → 44.1 MB** (−8.9 MB).  Post-run `storage-status`:
44.3 MB / 500 MB = **8.9% of the lifetime budget, level: ok**.  Business
counts verified unchanged before/after (users 7, clients 218, direct sales
1,042, payments 246, entries 2,232).  Post-cleanup daily run also created
validated backup `ams_db_2026-12-21_002215.db`.  Rollback remains available:
`maintenance.py restore backup_20261220_192120 --confirm` or the
`.bak-20261220` copies.

*All CLN-001…CLN-006 were **APPROVED by the owner on 2026-12-20** (chat:
“I WANT ALL UNNECCESSARY REMOVE DATA”) — see the Approvals section below —
and **EXECUTED on 2026-12-20** on the production server (account
`mirzazain90`) per [PRODUCTION_CLEANUP_RUNBOOK.md](PRODUCTION_CLEANUP_RUNBOOK.md).
Before/after counts are recorded in Executed cleanups.*

## Approvals — 2026-12-20 (owner, chat)

| Item | Approved | Scope | Execution path |
|---|---|---|---|
| CLN-001 … CLN-006 (all six) | ✅ owner, 2026-12-20 — “I WANT ALL UNNECCESSARY REMOVE DATA” | all unnecessary/telemetry rows per the frozen predicates; business + financial audit data excluded by predicate | server console per `PRODUCTION_CLEANUP_RUNBOOK.md`; daily purge `AMS_LOG_PURGE_AUTO=1` approved at the same time |

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Document created; CLN-001…CLN-006 previews registered (no deletions performed) · arena/62046501-amsv6 · (initial)
- 2026-12-20 · PRG-01/PRG-02 recorded: task-sanctioned retention mechanics landed in code (90-day ended-session retention, 180-row backup-history cap); zero production rows deleted · arena/62046501-amsv6 · commits `094399c`, `b74476b`
- 2026-12-20 · Phase-5 preview package completed: exact measured counts for CLN-001…CLN-006 (read-only `tools/cleanup_preview.py` against the 2026-12-16 snapshot — 16,480 + 2,709 + 1,942 = 21,131 rows ≈ 3.6 MB immediately recoverable; CLN-003/004/005 honest no-ops at snapshot time), frozen predicates + backup/re-preview/VACUUM execution runbook added · arena/62046501-amsv6 · (this commit)
- 2026-12-20 · **Owner APPROVED all six CLN items** (chat: “I WANT ALL UNNECCESSARY REMOVE DATA”) + daily purge `AMS_LOG_PURGE_AUTO=1`; server-side execution runbook written (`PRODUCTION_CLEANUP_RUNBOOK.md`, incl. CLN-002 verified-covered action list with the report/reminder tail kept as the only historical trace). Execution pending on the production server — before/after counts to be recorded in Executed cleanups · arena/0f6ca10a-amsv6 · (this commit)
- 2026-12-20 · **CLN-001…CLN-006 EXECUTED on production** (account `mirzazain90`, per the single-block runbook): 23,675 rows deleted (18,582 + 2,577 + 434 + 0 + 0 + 2,082) with backup `backup_20261220_192120` in hand; VACUUM 53.0 → 44.1 MB; storage-status 8.9% of budget, level ok; business counts unchanged; after-preview confirms zeros (297-row CLN-002 tail kept by design; 10-row time-rounding residue swept by the same day's log_purge). Full before/after evidence in the Executed cleanups table · arena/118a5b48-amsv6 · (this commit)
