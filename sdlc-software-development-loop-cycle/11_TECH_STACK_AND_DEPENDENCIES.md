---
title: Tech Stack and Dependencies
doc_version: 1.0.1
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: dependency/version/stack change
---

# 11 · Tech Stack & Dependencies

## 1. Stack

| Layer | Choice | Version (measured) |
|-------|--------|--------------------|
| Language | Python | 3.11+ (docs claim tested 3.13; sandbox run = 3.11) |
| Web | Flask | 3.1.3 (`requirements-lock.txt`) |
| Auth | Flask-Login | 0.6.3 |
| ORM | Flask-SQLAlchemy 3 + SQLAlchemy 2 | 3.1.1 / 2.1.8 |
| DB | SQLite (file) | stdlib; WAL/DELETE journal |
| Templates | Jinja2 | 3.1.6 |
| Frontend | Bootstrap 5.3.0, flatpickr 4.6.13, Bootstrap Icons 1.10.0 | vendored in `static/vendor/` |
| QR | segno | 1.6.6 |
| HTTP client (add-on only) | requests (+ urllib3, certifi, idna, charset-normalizer) | 2.34.2 in lock (`requests>=2.31,<3`; about 3.5 MB (measured 2026-12-22 on Python 3.11) with its four dependencies) |
| Remote DB (add-on only) | Turso (libSQL) over https, `POST /v2/pipeline` | hosted service; one table `sync_inbox` |
| Excel | openpyxl | 3.1.5 |
| Tests | pytest | ≥8 (`requirements-dev.txt`) |
| Packaging | requirements files (no lock tool like poetry/pipenv) | see §2 |

No Node.js, no Docker, no CI config. `VERIFIED`

## 2. Requirements files (roles)

| File | Purpose |
|------|---------|
| `requirements.txt` | minimal core (ARM/Android-safe): Flask, Flask-Login, Flask-SQLAlchemy, Werkzeug, SQLAlchemy, openpyxl, segno, requests (offline-sync add-on) |
| `requirements-full.txt` | core + data + pdf |
| `requirements-data.txt` | pandas-style exports (optional) |
| `requirements-pdf.txt` | PDF receipt stack (optional) |
| `requirements-crypto.txt` | encrypted backups (optional) |
| `requirements-dev.txt` | full + pytest + pypdf + pymupdf |
| `requirements-lock.txt` | tested ceiling pins (generated 2026-11-16 from audit-verified runtime) |
| `requirements-migrate.txt` | migration helpers |

Ranges in `requirements.txt` = floor; `requirements-lock.txt` = tested ceiling. `VERIFIED`

## 3. Why-it-matters

- **SQLite file DB:** zero-ops on free tier; constrained by single-writer — hence
  busy-retry, WAL-vs-DELETE decision, single worker.
- **Vanilla JS + vendored Bootstrap:** no build chain ⇒ any agent can edit safely,
  but no type checking or bundling of assets.
- **Flask monolith with service layer:** easy to run/test; god-modules are the debt.
- **Optional extras split:** install must succeed on wheels-limited hosts
  (`requirements.txt` header comment).

## 4. License & risk notes

| Dependency | License (typical) | Risk note |
|------------|-------------------|-----------|
| Flask/ Werkzeug/ Jinja2 | BSD-3 | mature; version floor <4 |
| SQLAlchemy | MIT | 2.x API; legacy warnings filtered in pytest.ini |
| Bootstrap / Icons | MIT | vendored, static, no updates automation |
| flatpickr | MIT | vendored 4.6.13 |
| openpyxl | MIT | |
| segno | BSD-3 | |
| requests (+ urllib3, certifi, idna, charset-normalizer) | Apache-2.0 / MIT / MPL-2.0 / BSD-3 / MIT | add-on only; carries the Turso token, so keep it pinned in the lock |
| (opt) PDF stack | mixed | heavy; not installed by default |
| (opt) cryptography | Apache-2/BSD | for `.amsenc` backups |

Dependency-update process: none automated (`UNVERIFIED:` who reviews CVEs).
`INFERRED:` risk = stale vendored JS and unpinned floors drift from lock ceiling.

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | Stack + requirements files documented | AI agent (Arena) | CHG-0001 |
| 2026-12-22 | Added requests (+4 transitive) and hosted Turso for the offline-sync add-on | AI agent (Arena) | CHG-0019 |
