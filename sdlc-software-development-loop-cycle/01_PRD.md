---
title: Product Requirements Document (reverse-engineered)
doc_version: 1.0.4
last_updated: 2026-12-23
owner: UNVERIFIED (shop owner = de facto product owner, INFERRED)
status: living
update_triggers: feature/requirement/scope change
---

# 01 · PRD — AMS v6 (reverse-engineered)

> Reverse-engineered from code on 2026-12-10. Confidence tags on claims:
> `VERIFIED` (in code/config), `INFERRED` (reasoned from evidence), `UNVERIFIED` (needs a human).
> Older narrative PRD: [`../SDLC/01_PRD.md`](../SDLC/01_PRD.md).

## 1. Overview

AMS ("AHMED SYSTEM FOR EASE") **v6** is a single-store building-materials trading ERP for
FAZAL BUILDING MATERIALS (Jalal Pur Sobtian, Gujrat, PK — `models/core.py:107` company
defaults). It runs the whole counter: bookings (advance orders), direct cash/credit sales,
GRN purchasing with landed-cost accounting, stock & cement conversion, client/supplier/
delivery-person ledgers, accounts & cash-flow bookkeeping, P&L reporting, and three
conversation-tracking boards (Tasker, Payment Promises, Follow Up). Flask 3 + SQLite
(schema v44), server-rendered UI, deployed on PythonAnywhere free tier. `VERIFIED`

## 2. Problem & goals

- **Problem** (`INFERRED` from scope): a building-materials shop must track money and
  material across bookings, credit sales, deliveries and supplier lots without an
  accountant; spreadsheets lose receivables and stock.
- **Goals** (`INFERRED`, evidence = features built):
  - G1: every rupee owed/paid is visible per client & supplier (ledgers, pending bills).
  - G2: stock always matches physical reality (GRN, dispatch, lost ledger, integrity audit `/system_report`).
  - G3: counter speed (POS-like direct sales, hold/resume drafts, auto bill numbers, Urdu receipts).
  - G4: owner can close the day and trust the numbers (daily reconciliation, cash-day locks, P&L).
  - G5: data safety on a cheap host (auto backups, wipe guards, health snapshot, restore drill).

## 3. Target users (`INFERRED` personas — details in 03_USER_PERSONAS_AND_JOURNEYS.md`)

| Persona | Needs |
|---------|-------|
| Shop owner/admin | reports, cash flow, integrity audit, backups, permissions |
| Counter salesman | fast sales, bookings, receipts, client search |
| Accountant/staff | ledgers, payments, GRN costs, reconciliations (often read-only: `access_mode`) |
| Follow-up staff | due bills, reminders, promises, Tasker |

## 4. Scope

**In (current code):** masters (clients/suppliers/materials/services/delivery persons);
bookings + FIFO allocation (partial, §Open Q); direct sales w/ drafts & holds; payments,
waive-offs, returns (incl. booked returns); pending-bill receivables; GRN w/ landed cost
charges & supplier payables; stock summary, dispatch/receiving, cement conversion, lost
ledger; client/supplier/financial/decision/material/delivery-person ledgers + QR public
ledger; accounts module (transfers, expenditures, loans, reconciliations); cash flow +
daily reconciliation + financial tracker; P&L & exports; notifications; Tasker/Promises/
FollowUp (separate DB); XLSX & full-DB import/export; legacy migration; backups; logs/
activity; sidebar customization; Urdu bilingual receipts/ledgers. `VERIFIED`

**Out / disabled:** multi-tenant management (`require_root()`→404, `permissions.py:78`);
Google OAuth columns exist in `settings` but no active flow (`UNVERIFIED:` intent);
module_template feature pack disabled (`utils/module_loader.py:52`).

**In progress (add-on, built but not switched on yet):** offline entry on devices with a Turso delivery inbox; pilot = payment promise (ADR-0007, F-134). Build steps 3-5 of 6 are done: the connection layer (its live check on PythonAnywhere passed on 2026-12-22), the table definition, the receiving side (`POST /api/sync` adds waiting entries to the ERP as real payment promises) and the device side (offline pages, service worker, install manifest, the queue in the browser, the status badge). Nothing is visible to staff until the owner sets the Turso variables on PythonAnywhere and tries it (step 6, the checklist).

## 5. Features (summary — full catalog in 04_FEATURE_CATALOG.md)

Key user stories with acceptance criteria:

| ID | User story | Acceptance criteria (tested where noted) |
|----|-----------|------------------------------------------|
| US-001 | As a salesman, I create a direct sale so the customer leaves with a bill | sale saves with auto/manual bill no, allocates booked qty FIFO, creates pending bill if credit, prints Urdu receipt; `tests/test_sales_date_filter.py`, `test_transaction_chronology.py` |
| US-002 | As an owner, I book material for a client at an agreed rate | booking + items save; allocation earliest-date-first; status API shows balances (`/api/client_booking_status`) |
| US-003 | As a purchaser, I receive a GRN and it costs my stock | items + charges land on `grn_item.landed_unit_cost_minor`; sales consuming the lot re-cost on GRN edit (`grn_edit.py`) |
| US-004 | As an accountant, I see exactly what a client owes | `/client_ledger` lists rows in order, shows pending amounts; `tests/test_client_ledger_*` |
| US-005 | As an owner, I close the day and lock cash | daily reconciliation board, difference resolve, cash-day lock (`cash_day_*` tables) |
| US-006 | As staff with follow-up duty, I get reminded of due bills | notifications due API + severity + contact log (`notifications.py`) |
| US-007 | As admin, I back up daily and can restore | scheduled `tools/maintenance.py backup-daily`, email attachment, restore drill (`tools/restore_drill.py`) |
| US-008 | As operator, my held sale survives a break | draft payload resume: `/direct_sales/hold` → `/hold/<id>/resume` |
| US-009 | As auditor, I detect vanished money | `/system_report` detects deleted receivable, orphan receipt, paid-without-receipt (`CHANGELOG_AMSV6.md` §AMS-2026-1119-01) |
| US-010 | As mobile user, I scan a QR to view my ledger | `/c/<token>` public page w/ signed token, no login (`_client_ledger_qr.py:362`) |
| US-011 | As counter or field staff with weak signal, I enter a payment promise on my device while offline and it reaches the ERP when the connection returns | **IN PROGRESS** (steps 1-5 built and step 6, the go-live checklist, written; not yet run live; ADR-0007, ADR-0008): entry is queued on the device with a client-generated tag; syncs on the browser `online` event and a Sync Now button; resending never duplicates (`client_uuid` UNIQUE); badges `Online` / `Offline (Queued: N)` / `Syncing...`. Built so far (steps 3-5): Turso connection layer + `sync_inbox` (live check passed), `POST /api/sync` + `GET /api/sync/hello`, the step that adds waiting promises to the ERP (a promise that arrives after its due time is accepted and shown overdue), and the device side: the form at `/offline/promise`, the waiting list at `/offline/outbox`, the queue (an entry leaves the device only when the server lists it in `synced_uuids`), the service worker, the badge; still to do: the PythonAnywhere checklist and the owner's live run (step 6); `tests/test_offline_sync_*.py` |
| US-012 | As staff on a phone, a tablet or a computer, I install the app so it opens like an app and, with no signal, shows its own offline page where I can add a payment promise and see what is waiting | **IN PROGRESS** (step 5 built; ADR-0007): Android Chrome menu > Install app; iPhone/iPad Safari Share > Add to Home Screen; computer Chrome/Edge: the install icon in the address bar. After one visit with a signal and a sign-in, `/offline`, `/offline/promise` and `/offline/outbox` open with no signal; every other ERP page still needs a connection (ledgers, reports and the rest stay online-only by decision); on iPhone/iPad entries are sent only while the app is open (KI-025) |
| US-013 | As the owner, I can see on PythonAnywhere where my live site is and what is waiting in Turso, without any secret appearing on the screen, so I can follow the go-live checklist step by step | **IN PROGRESS** (step 6 written; ADR-0007): `python3 tools/pa_where.py` and `python tools/turso_peek.py` (both read-only), the checklist in `SDLC/09_OPERATIONS_RUNBOOK.md`; the owner's first run is still to do (KI-027) |

## 6. Functional requirements (pointer)

Detailed FR/NFR with IDs: [05_SRS_FUNCTIONAL_AND_NFR.md](05_SRS_FUNCTIONAL_AND_NFR.md);
traceability: [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md).

## 7. Non-functional requirements (summary)

- NFR-001 Reliability: FK enforcement, busy-retry, health drop-guard — `VERIFIED`.
- NFR-002 Data safety: scheduled backups, wipe registry, restore drill — `VERIFIED`.
- NFR-003 Security: CSRF, login throttle, permission floor, hashed passwords — `VERIFIED` (see 13).
- NFR-004 Performance: template bytecode cache, warm-up, indexes migration 0013 — `VERIFIED`.
- NFR-005 Compatibility: runs on ARM/Android-constrained hosts (core `requirements.txt`) — `VERIFIED` (file comments).
- NFR-006 Localization: Urdu receipts/ledgers (`bill_label` filter, `urdu_receipt.py`) — `VERIFIED`.

## 8. Assumptions & constraints

- Single store, single company, PKR currency (`settings.currency` default PKR).
- Host constraint: PythonAnywhere free tier = 1 worker, network filesystem (journal DELETE) — `DEPLOY_PA.md`.
- Offline add-on constraints: no background threads in the web process, outbound internet only to allow-listed hosts (`*.turso.io` is allowed on free accounts), one web app only (so the add-on lives inside this app) - ADR-0007.
- No CI: releases are zips verified by `MANIFEST_SHA256.txt` — `BUILD_INFO.txt`.
- Default admin credentials `Admin / Admin@fbm12345` documented for first boot and must be changed — `LOCAL_RUN.md`, `app/services/schema.py:1292`.

## 9. Success metrics

- `RELEASE_METADATA.json`: business chain 86/86, integrity sweep 20/20, fault detection 7/7, security probes 8/8 (v6 build).
- Test suite: 269 passed / 2 failed (missing fixture) / 7 skipped (2026-12-10 run).
- `UNVERIFIED:` real-world uptime, user counts, backup success rate (no telemetry in repo).

## 10. Dependencies

Flask 3 / Flask-Login / Flask-SQLAlchemy / SQLAlchemy 2 / Werkzeug / openpyxl / segno core;
optional PDF (weasyprint stack), pandas, cryptography — see [11_TECH_STACK](11_TECH_STACK_AND_DEPENDENCIES.md).
Offline-sync add-on: `requests` + Turso (hosted, https) - [ADR-0007](adr/0007-offline-sync-turso-inbox-addon.md).

## 11. Open Questions (for a human)

1. `UNVERIFIED:` Is multi-tenant mode permanently retired or temporarily disabled?
2. `UNVERIFIED:` Google OAuth columns in `settings` — planned feature or dead schema?
3. `INFERRED:` Booking FIFO exact-rate display — when will `booking_fifo.py` be wired in? (plan says "partially implemented, not integrated").
4. `UNVERIFIED:` Intended owner/roles per doc (no CODEOWNERS).
5. `UNVERIFIED:` Should legacy `SDLC/` folder be retired in favor of this folder?
6. `UNVERIFIED:` Where is the production DB backed up beyond email attachment?
7. `UNVERIFIED:` Is `fbm_rental` (FBM rental module) an active product line or abandoned?
8. `UNVERIFIED:` Test fixture `AMS_FULL_20261116-044312.amsdb` — removed intentionally?
9. `INFERRED:` What is the target for the 2 failing full-DB import tests — fix tests or restore fixture?
10. `UNVERIFIED:` Any planned mobile/offline use beyond ARM install notes?
11. ANSWERED 2026-12-22 (ADR-0008; also answers item 10 in part): entries are added to the ERP automatically inside `/api/sync` (no "Post pending" button); a promise whose due time has passed by the time it syncs is accepted and shown overdue (judged by the time typed on the device); the audit row comes from the promise's own history helper, so `app/hooks.py` was not edited.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | PRD reverse-engineered from code, release metadata, plans | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added in-progress offline-entry add-on: scope paragraph, US-011, constraints, dependency, open question 11 | AI agent (Arena) | CHG-0019 |
| 2026-12-22 | Offline add-on: step 4 of 6 done, US-011 in progress, open question 11 answered | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Offline add-on: step 5 of 6 built (device side), US-012 added (install), US-011 status | AI agent (Arena) | CHG-0023 |
| 2026-12-23 | Offline add-on: step 6 written (go-live checklist), US-013 added, US-011 status | AI agent (Arena) | CHG-0024 |
