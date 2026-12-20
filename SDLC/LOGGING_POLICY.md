# LOGGING POLICY — AMS v6

> **LIVING DOCUMENT** — part of the Database Storage Optimization & Logging
> Elimination program. Companion to
> [DATABASE_STORAGE_AUDIT.md](DATABASE_STORAGE_AUDIT.md).
> Status: PHASE 1 (policy established; enforcement lands in Phase 3/6).
> 2026-12-18 · `arena/62046501-amsv6`

This policy is **binding for all future AMS modules** and for every change to
existing modules. It exists because the database operates under a **strict
500 MB lifetime storage budget** and because business/financial records are
the most valuable data the system holds.

---

## 1. Classification of every database write of logging nature

| Class | Meaning | Examples (real AMS tables) | Policy |
|---|---|---|---|
| **A — Financial audit** | Payments, accounts, cash, financial changes | `accounting_audit_log`, `cash_flow_entry_audit`, `cash_flow_reconciliation_audit`, `account_reconciliation` | **Permanent.** Never auto-pruned, never trimmed by automation, exempt from every cleanup. Written in the same transaction as the mutation. |
| **B — Business audit** | Sales, bookings, GRNs, inventory, master-data changes | `activity_event` create/update/delete rows, semantic `audit_log` rows (`account.transaction.*`, `grn.*`, `cash_flow.*`), `booking_allocation_repair_archive`, tracking-module events | **Permanent or justified retention ≥ 1 year.** Before/after snapshots kept where they are the only reconstruction source (hard-delete paths). |
| **C — Security audit** | Authentication, permission changes, security events | `activity_event` category `login`, `auth.login`/`auth.logout` audit rows, `user_login_session` | **Protected long-term retention (≥ 1 year; sessions ≥ 90 days after end).** |
| **D — Operational telemetry** | Heartbeats, page views, repeated read-only API calls, request timing | presence upserts, `activity_session`, page-view buckets, `http.*` technical rows | **Minimize or aggregate. No permanent per-event rows by default.** |
| **E — Temporary operational data** | Expired sessions, import state, backup history, drafts, locks, counters | `import_*`, `*_backup_history`, `direct_sale_draft`, `system_lock`, `bill_counter` | **Explicit lifecycle required** (see §4). Safe cleanup after expiry. |
| **F — Debug information** | Development diagnostics, exception detail | `500-errors.jsonl`, file logs, `activity_event` error rows | **Never permanently stored unbounded in the production DB.** File logs rotate; DB error rows are acceptable because errors must be rare. |

Every new logging write must declare its class in the PR description and in the
module’s SDLC doc entry.

---

## 2. The ten permanent logging rules

1. **Read-only page views do not create permanent audit rows by default.**
   Aggregated buckets (user+path+time window) are allowed where a documented
   business requirement exists; per-view rows are not.
2. **Heartbeats never create permanent audit rows.** They update an existing
   session/presence timestamp only (the `activity_session` upsert pattern).
3. **Financial operations always preserve audit history** — class A rows,
   written transactionally, with before/after values and amount mirrors.
4. **Business modifications always preserve appropriate before/after
   information** (field-level `changed_json` + snapshots where hard deletes
   exist). Derived-mirror columns (rebuildable aggregates) are excluded.
5. **Duplicate event generation is prohibited.** One business fact → one
   authoritative audit record per class. If both a hook and a listener would
   log the same operation, exactly one of them owns it.
6. **Temporary records must have an explicit lifecycle** — creation site,
   retention period, and the cleanup that removes them must be named before
   the feature merges.
7. **Every new table must have a documented storage purpose** (class + growth
   estimate + retention) in `04_DATABASE_DESIGN.md` and in the storage audit.
8. **Every recurring background operation must have a defined frequency and
   storage impact** (rows written per run, retained, cleaned).
9. **No logging feature may silently create unlimited database growth.** Any
   append-only table needs either a retention policy or an explicit
   “permanent” designation with a growth estimate.
10. **Storage impact must be considered during code review.** The reviewer
    checklist in [STORAGE_OPTIMIZATION_PLAN.md](STORAGE_OPTIMIZATION_PLAN.md)
    §Review checklist applies to every PR.

---

## 3. Specific rules per logging surface (as implemented in AMS)

| Surface | Rule |
|---|---|
| `activity_event` ORM capture | Keep for real create/update/delete of audited models. Do not log derived mirrors (`Material.total`, `Account.balance*`, identity-normalization rewrites). Cap per request (already 60) and JSON size (already 20 KB). |
| `activity_event` views | Bucketed per (user, path, minute) max; 30-day retention; skip asset/extension paths. |
| `audit_log` | Semantic actions only (`auth.*`, `account.*`, `grn.*`, `cash_flow.*`, `export.*`, `data.wipe.*`, `tenant.*`, `loan.*`, `supplier.*`). **No `http.*` rows for technical endpoints** (heartbeats, theme, acks, polls). |
| `accounting_audit_log` & cash-flow audits | Class A — every mutation must keep its row; failures must roll back with the mutation (current `record_accounting_audit` behaviour). |
| Presence (`activity_session`) | Upsert per session; UPDATE timestamps; `beat_count` increment; end on logout; never insert per beat. |
| `user_login_session` | One row per login; `last_seen_at` UPDATE only (≥ 300 s throttle); expire stale rows per S-012. |
| Tracking modules (Tasker / Promises / Follow Up) | Event rows on **transitions only** (status change, alarm flip) — never on reads/polls. |
| Imports/migrations | History rows per event with bounded snapshots; lifecycle per S-011. |
| Errors | One `activity_event` error row per distinct failure + bounded JSONL file; never per-retry. |

---

## 4. Retention table (target state — deletions only after Phase 5 approval)

| Table | Keep | Cleanup mechanism |
|---|---|---|
| `activity_event` (views) | 30 days | `activity_capture.purge` (`purge-logs`) |
| `activity_event` (create/update/delete, login, import_export, error) | 365 days | `activity_capture.purge` |
| `activity_event` (error) | 365 days | same |
| `activity_session` (ended) | 90 days after end | `activity_capture.purge` |
| `user_login_session` (ended/stale) | 90 days after end (S-012) | purge extension (Phase 3) |
| `audit_log` — `http.%` rows | 0 (stop writing them, Phase 3) | stop-ship + one-time cleanup (Phase 5) |
| `audit_log` — semantic rows | permanent | none |
| `accounting_audit_log`, `cash_flow_*_audit`, `account_reconciliation` | **permanent** | **none — class A** |
| `import_history_entry` | 90 days after job finish | Phase 3 purge extension |
| `migration_row` | until owner accepts migration | Phase 5 preview |
| `*_backup_history` | `root` capped 200 rows; `daily` 180 rows | Phase 3 cap |
| tracking events | life of parent item | delete with item |

---

## 5. Review checklist for future modules (paste into PR template)

- [ ] New table? Declared class (A–F), purpose, growth estimate, retention.
- [ ] New recurring job? Frequency + rows/run + retained rows quantified.
- [ ] No permanent row written for reads, views, heartbeats, polls.
- [ ] No duplicate logging (hook vs listener vs manual call) of one event.
- [ ] Financial mutation → class A audit row in the same transaction.
- [ ] Business mutation → before/after capture; derived mirrors excluded.
- [ ] Temporary rows have a named cleanup.
- [ ] Storage impact stated (rows/day worst case, MB/year).
- [ ] Tests assert both presence of required audit rows and absence of noise rows.

---

## Change log (append-only — never rewrite)

- 2026-12-18 · Policy created (classes A–F, ten permanent rules, retention targets) · arena/62046501-amsv6 · (initial)
