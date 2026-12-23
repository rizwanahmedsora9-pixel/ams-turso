---
title: Observability and Operations
doc_version: 1.0.1
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: logging/metrics/alert/runbook change
---

# 16 · Observability & Operations

## 1. Logging

| Stream | Where | Config |
|--------|-------|--------|
| App log | `instance/` rotating file via `_configure_logging` (`app/__init__.py`) | `AMS_LOG_MAX_BYTES`, `AMS_LOG_BACKUP_COUNT` |
| Error log (bounded, reference codes) | `errors.py` listener | `ERROR_LOG_MAX_BYTES`, `ERROR_LOG_BACKUP_COUNT` |
| Request summary | `hooks.py::_log_request_summary` (after_request) | one line per request: IP, method, path, status, ms |
| Server log browser | `/logs/server/download/<filename>` (admin) | `system/logs.py:344` |
| Security log | `logging.getLogger('security')` — CSRF rejections | `hooks.py:391` |

## 2. In-app observability surfaces

- **`/logs` center** (7 routes): tabs for entries, errors, users, import/export, server,
  activity summary (`templates/logs/*`, `system/logs.py`).
- **Activity log**: `activity_event` (category/result/module/action/entity/amount/JSON
  before-after) + `activity_session` presence (`activity_capture.py`, `/settings/activity`).
- **Audit**: `audit_log` (generic), `accounting_audit_log` (money with before/after minor
  amounts), `future_account_audit_log`.
- **Health**: `health.py` — pre/post bootstrap guard, drop-ratio baseline in
  `health_snapshot.json`, exposed at `/api/health` and `/debug/db` (admin).
- **System report** `/system_report`: integrity detectors (missing receivable, orphan
  receipt, paid-without-receipt, stock) — the shop's "is my data OK" page.
- **Import jobs**: live progress endpoints.

## 3. Metrics, alerts, SLOs

- **No external metrics/alerting** (no Prometheus/Sentry). `VERIFIED`
- **De-facto alerts:** browser-side alarm polling (Tasker/Promises/FollowUp siren),
  notification due-bills page, backup email failure statuses (`daily_db_backup_history`).
- **SLOs:** `UNVERIFIED` — none defined. Recommendation: backup-success check weekly,
  disk floor alert via `MIN_FREE_DISK_BYTES` guard (exists as code, alerting `INFERRED`).

## 4. Incident runbooks (condensed from repo docs)

| Symptom | Runbook |
|---------|---------|
| HTTP 500 everywhere | `TROUBLESHOOT_500.md`; check `/debug/recent_errors`, startup traceback served by `wsgi.py`; DB health snapshot |
| "database is locked" | `PATCH-DB-LOCKED-FIX.md`; busy-retry budget envs; ensure only 1 worker (`DEPLOY_PA.md` §6) |
| Data suspected lost | `DATA-LOSS-AUDIT.md`, `/system_report` detectors, `DATA_RESET.md` (dangerous) |
| Backup failed | `/settings/daily-backup` history; `daily_db_backup_history.email_status`; cron check |
| Need to restore | `tools/restore_drill.py` (test), PA file replace per `DEPLOY_PA.md` |
| Upload/import failing | `MAX_UPLOAD_MB`, PA free-tier limits (`DEPLOY_PA.md` §6a) |
| QR links wrong | `Settings.public_base_url` / `PUBLIC_BASE_URL`, `DEPLOY_QR_DOWNLOADS.md` |

## 5. Daily/weekly ops checklist

- Daily: backup history green (`last_status`), recon board cleared, notifications triaged.
- Weekly: `tools/data_status.py`, spot `/system_report` (Sync Issues 0), restore drill monthly.
- After deploy: login smoke, suite run, manifest verify.

## 6. Offline-sync add-on (ADR-0007, ADR-0008)

Logger `offline_sync` (the normal app log). The token is never written. Lines about Turso name the database host (the address without the secret) and what Turso answered; an ERP-step ERROR carries a traceback that can show the data of that one entry, like any other ERP error. Do not paste log lines into public places.

| Level | Message (shortened) | What it means / what to do |
|-------|---------------------|----------------------------|
| WARNING | `Turso could not be used for a sync (<error type>: <plain text>)` | the device got HTTP 503 `turso_unavailable` and keeps its queue; run `python tools/turso_check.py` |
| WARNING | `could not read the waiting list from Turso` | the entries are saved in Turso and are added on the next sync |
| WARNING | `Turso refused the write / the read-back for <id>` | that one entry got `retry: true`; the others were saved |
| WARNING | `could not record a verdict in Turso: ...` | one verdict could not be written (the others were); that entry stays `pending` in Turso and the next sync finds the ERP record again (no second record is made) |
| WARNING | `could not record the verdicts in Turso (...); they will be redone` | the whole verdict write failed; the ERP records exist; the next sync fixes Turso (no second record is made) |
| ERROR (with traceback) | `the ERP step failed for <id> (<kind>); it stays pending` | a bug or a data problem for ONE entry; it is retried on every sync (KI-020): fix the cause, nothing needs resending |
| ERROR | `handler for <kind> gave an unusable answer` | a programming error in a handler |

Finding things: a promise added from a device has `offline ref <client_uuid>` and `typed on the device at <time>` in the detail of its `CREATED` history row. A sync request that added nothing to the ERP leaves the generic audit row `http.post.offline_sync.offline_sync_receive`; one that added a promise leaves the promise's own history row instead.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Observability + runbooks documented | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added section 6: offline-sync log lines and how to find an entry | AI agent (Arena) | CHG-0021 |
