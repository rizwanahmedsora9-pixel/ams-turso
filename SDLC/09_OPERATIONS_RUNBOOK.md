# 09 · Operations Runbook

> **LIVING DOCUMENT** — see [README THE RULE](README.md).
> New env var / backup surface / recovery step → update here.

## 1. Run modes

* Dev: `python main.py` (see `LOCAL_RUN.md`).
* Prod: WSGI (`wsgi.py`) — e.g. PythonAnywhere; set `AMS_HTTPS=1` behind TLS.
* Background work is **off by default** in web workers:
  `AMS_ENABLE_BACKGROUND_WORKERS=1` turns on hourly/daily backups and
  auto-reconcile.

## 2. Data files

| File | Purpose |
|---|---|
| `instance/ahmed_cement_v44_fresh.db` | main database |
| `instance/ams_tracking.db` | tracking modules (Tasker/Promises/Follow Up) |
| `instance/ams_tracking.archived-<ts>.db` | archive created when a migration replaces a populated tracking file |
| `instance/secret_key`, `instance/logs/`, `instance/storage/` | secrets, logs, temp |
| `backups/db/` (`BACKUP_DIR`) | maintenance backups (`backup_<ts>/`) |
| `backups/db/` daily files | `ams_db_<ts>.db` (email/download) |

## 3. Backup surfaces (all carry the tracking data inside)

| Surface | Trigger | Artifact |
|---|---|---|
| Daily DB backup | scheduler / Settings → run-now / download | single `ams_db_<ts>.db` (merged tracking tables), optional email + `AMSENC1` encryption |
| Maintenance backup | hourly worker / tools | `backup_<ts>/{database.sqlite3 (merged), uploads/, manifest.json}` |
| Root hourly zip | root backup settings | zip of a maintenance backup |
| `.amsdb` snapshot | Import/Export page or `python -m full_db_sync export` | one portable SQLite file (merged) |

Retention: `BACKUP_RETENTION` (maintenance), `keep_days` (daily),
`keep_history_count` (root zip).

## 4. Restore procedures

1. **Maintenance backup → live** (`tools/maintenance.py restore <dir> --confirm`,
   or app maintenance UI): validates manifest+hashes → pre-restore safety
   backup → restores DB+uploads → **splits tracking tables back into
   `ams_tracking.db`** → rollback path also re-splits from the safety backup.
2. **`.amsdb` snapshot → live** (Import/Export → Full DB import): automatic
   pre-import backup of main **and** tracking files → clean_replace (or
   append) → tracking rows land in `ams_tracking.db`, main file stays free of
   tracking tables.
3. **Old single-file backup copied over the main DB by hand**: next boot
   auto-migrates the embedded tracking tables into `ams_tracking.db`
   (archiving a populated tracking file first). No manual step needed.
4. **Encrypted daily backup**: decrypt with `tools/restore_drill.py` + the
   out-of-band passphrase; the drill verifies the restored view.

## 5. Wipes (data reset)

* Settings → Data Wipe: tick datasets (live preview), type `DELETE SELECTED`
  (or `DELETE ALL DATA` with hard-delete override). Full wipe clears business
  tables **and the tracking database** in one transaction; identity, config
  and system history survive (`PRESERVED_TABLES`).
* Selective "Tasker · Payment Promises · Client Follow Up" target wipes only
  the tracking store.
* Accounts-domain wipe (admin page) resets financial domains only.
* `python -m full_db_sync clean --db … --confirm` clears a database file
  including its tracking store.

## 6. Health & monitoring

* `instance/health_snapshot.json` — boot-time baseline; row-count drops warn
  (`DB_HEALTH_DROP_*`).
* Logs in `instance/logs/` (`AMS_LOG_MAX_BYTES`, `AMS_LOG_BACKUP_COUNT`).
* `/system_report`, `/activity_log`, `/api/audit/financial-integrity` for
  in-app diagnostics; `tools/data_status.py` counts every table.
* Busy contention: retry budget `AMS_BUSY_RETRY_BUDGET_SECONDS`; wipe runs
  set `state.WIPE_IN_PROGRESS` so workers stand down.

## 7. Key environment variables (full list in code: `os.environ.get(...)`)

| Var | Default | Meaning |
|---|---|---|
| `APP_DB_PATH` | `instance/ahmed_cement_v44_fresh.db` | main DB file |
| `TRACKING_DB_PATH` | `<main dir>/ams_tracking.db` | tracking DB file |
| `AMS_SCHEMA_VERSION` | `v44` | schema generation |
| `BACKUP_DIR` | `backups/db` | backup root |
| `AMS_ENABLE_BACKGROUND_WORKERS` | off | backup/reconcile workers |
| `AMS_DAILY_BACKUP_SCHEDULER` | on | daily backup scheduler |
| `AMS_BACKUP_ENCRYPTION_ENABLED` / `_PASSWORD` | off | AMSENC1 email encryption |
| `AMS_BACKUP_SMTP_PASSWORD` | — | SMTP secret (env only) |
| `AMS_HTTPS` | off | secure cookies |
| `PUBLIC_BASE_URL` | — | QR link origin behind proxies |
| `FULL_DB_SYNC_ENABLED` | on | snapshot import/export UI |
| `MAX_UPLOAD_MB` | 64 | upload cap |
| `MIN_FREE_DISK_BYTES` | 100 MB | backup disk floor |
| `DEFAULT_ADMIN_USER` / `_PASSWORD` | Admin | first-run bootstrap only |
| `SQLITE_JOURNAL_MODE` | auto WAL/DELETE | override journal mode |
| `AMS_LOG_PURGE_AUTO` | **off** | end-of-day log retention in `maintenance.py backup-daily` (S-006; enable only after the Phase-5 cleanup approval — `DATABASE_CLEANUP_HISTORY.md`) |
| `AMS_LOG_RETENTION_DAYS` | 365 | `activity_event` non-view retention (`purge-logs`) |
| `AMS_LOG_VIEW_RETENTION_DAYS` | 30 | `activity_event` page-view bucket retention |
| `AMS_LOG_SESSION_RETENTION_DAYS` | 90 | ended `activity_session` rows retention |
| `TURSO_DATABASE_URL` | unset | Turso address (`libsql://...turso.io`); with the token it switches the offline-sync add-on on |
| `TURSO_AUTH_TOKEN` | unset | Turso access token (**secret**: WSGI file or console only, never in git or docs) |
| `OFFLINE_SYNC_LOCAL_DB` | unset | SQLite file standing in for Turso: tests and laptops only |
| `OFFLINE_SYNC_HTTP_TIMEOUT` | 20 | seconds to wait for Turso's answer (2 to 120) |

## 8. Storage monitoring (500 MB lifetime budget)

* **Dashboard:** `/admin/` shows a storage badge (size / 500 MB, ~30-day
  growth) and an automatic warning banner at 300 MB (warning) / 350 MB
  (archive review) / 400 MB (high) / 425 MB (critical).
* **CLI:** `venv/bin/python tools/maintenance.py storage-status` prints the
  same report as JSON (read-only; safe to run any time).
* **Snapshot:** `storage_health_snapshot.json` next to the DB file records at
  most one size sample per day plus top-5 tables — a FILE, never DB rows.
* Thresholds and growth methodology: `SDLC/DATABASE_STORAGE_AUDIT.md` §8.
  Crossing a threshold only *recommends* the cleanup previews in
  `SDLC/DATABASE_CLEANUP_HISTORY.md` — nothing is ever deleted automatically.

## 9. Incident quick refs

* **"database is locked"** → `TROUBLESHOOT_500.md`, `PATCH-DB-LOCKED-FIX.md`;
  wait out busy budget; avoid manual file copies while workers run.
* **500 on boot** → `TROUBLESHOOT_500.md`; check `AMS_BOOTSTRAP_ERROR` and logs.
* **Tracking rows "missing"** → check `ams_tracking.db` exists beside the main
  DB; look for `ams_tracking.archived-*.db`; boot logs mention migrations.

---

## 10. Turso connectivity check (offline-sync add-on)

Run after the add-on's Turso database exists, and any time sync seems stuck. It touches only the table `sync_inbox` (created if missing) and a few marked `_selfcheck` test rows (owner number 0, so no real sync can ever see them) that it deletes again.

```bash
cd <the folder with the project>          # the folder you cloned or unzipped
source <your virtualenv>/bin/activate     # a virtualenv with flask and requests installed
python tools/turso_check.py
```

It asks for two things, one after the other, in **hidden prompts** (what you paste shows nowhere, is not kept in the console history and is not saved): the database **address** (starts with `libsql://`) and the **token**. If `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are already set in the console it asks for nothing and says so (clear old ones with `unset TURSO_DATABASE_URL TURSO_AUTH_TOKEN`). It has six steps: settings, connection, the table, one written and read-back test row, **the commands the device sync uses** (save, send twice, newer edit, older edit, "already in the ERP" lock, 25 entries in one request; since build step 4), and removing the test rows. It ends with `PASS` (exit code 0) or `FAIL - stopped at step N of 6` with the reason in plain words. A stop at step 5 means one of the sync commands did not work on that Turso database: it is a fault in the code, not in your account, and the output says what Turso answered. The token is never printed (only its length). For the web app the same two variables are set in the PythonAnywhere WSGI file.

### If the token was shown or pasted somewhere

Never type a token into a command line (the screen and the console history keep it). Turso cannot cancel one token; there are two ways out:

* **Only while the database is still empty (the simplest way):** create a NEW database with a different name on the Turso website and make a token for that one database (if Turso offers a token for a whole group, do not use it: a group token opens every database of the group, the new one included). Run `python tools/turso_check.py` with the new address and token and, only when it passes, delete the old database (first make sure it holds nothing you still need: the add-on only ever puts the table `sync_inbox` there); a token made for one database stops working when that database is deleted. Do not re-create a database with the old name: the address would be the same again. An old token may still sit in the console history of the machine where it was typed: `history -c && history -w` clears it, and once the old database is gone it is harmless.
* **Any time:** invalidate all tokens of that database (`turso db tokens invalidate <database-name>` with Turso's command-line tool, or the platform API "Invalidate All Database Auth Tokens"). Every token of that database then has to be replaced, including the one in the live app's WSGI file.

Then run the check again.

### What a sync does, and what to check when it seems stuck (build step 4)

A device sends its waiting entries to `POST /api/sync`. In ONE request the server checks them, saves them in Turso, adds them to the ERP (a payment promise becomes a real promise) and answers with what happened to each one. Nothing runs in the background, so an entry only moves when some device syncs.

* **HTTP 503 `sync_not_configured`:** the web app has no `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` (set them in the PythonAnywhere WSGI file, then Reload on the Web tab).
* **HTTP 503 `turso_unavailable`:** Turso could not be reached or refused the token. Run the check above; the devices keep their entries meanwhile.
* **An entry shows "received, will be added on the next sync":** the ERP step failed for that entry (the error and its id are in the app log, logger `offline_sync`); nothing needs resending, it is retried on every sync.
* **Find the promise a device entry became:** open the promise's history; the `CREATED` row says `offline ref <id>` and `typed on the device at <time>`.
* **A promise shows as overdue the moment it appears:** expected, if it reached the server after its due time (business rule BR-021).
* More log lines and meanings: `sdlc-software-development-loop-cycle/16_OBSERVABILITY_AND_OPERATIONS.md` section 6.

### The device side (build step 5): what staff see, and how to look inside

Only when the Turso settings are set (otherwise the pages answer 404 and nothing is loaded). A person signs in to the ERP once **with a signal**; from then on that device knows who they are and the add-on's pages open with no signal.

* `/offline` (the hub), `/offline/promise` (add a payment promise: name, type, amount in rupees, due time in Pakistan time, note) and `/offline/outbox` (what waits on this device, what needs fixing, the server's last 20 answers, **Sync Now**). A small badge at the bottom-right of every ERP page says `Online`, `Offline (Queued: N)` or `Syncing...`; tapping its words opens the hub.
* **Install:** Android Chrome menu > Install app; iPhone/iPad Safari Share > Add to Home Screen; computer Chrome/Edge: the install icon in the address bar (the hub also has an install button where the browser allows it).
* **Try it on a computer (Chrome):** sign in; open `/offline`; press F12 > Application > Service workers (it should say activated); tick **Offline** and reload: the hub still opens; add a promise at `/offline/promise`: the badge reads `Offline (Queued: 1)`; untick Offline: the badge shows `Syncing...` and then `Online`, and the outbox lists `Added to the ERP as PP-000123.` under the server's answers (the promise exists in the Payment Promises board). Open the promise's history to see `offline ref <id>`.
* **An entry says "Needs fixing":** the server kept its own copy (a conflict) or refused the entry's form; open it in the outbox, change it and save: it is queued again. A promise the ERP refuses (for example an amount above the limit) is kept with its reason so it can be corrected.
* **Start a device from scratch:** clear the site's data in the browser. **This deletes entries that have not been sent**, so look at the badge first.
* **New version:** after an upload and Reload on the Web tab, each device fetches the changed files on its next visit (the build fingerprint on the first line of `/sw.js` changes); the hub shows the build number.
* **iPhone/iPad:** entries leave only while the app is open (no background sync on iOS; KI-025). Tell staff to open the app after they regain a signal.

### Going live on PythonAnywhere (build step 6): the checklist

Do the parts in order. Each part ends with something you can SEE, so you know it worked before you go on. Nothing here deletes data: the ERP keeps using its own database file, and the add-on only adds entries to a separate Turso database. (`DEPLOY_PA.md` describes a zip-upload set-up in `~/ams`; the owner's account is different, KI-019, so follow this checklist instead.)

**What you need first (once)**

* A NEW, EMPTY Turso database just for the offline entries (any name, for example `ams-inbox`) and a token for that one database (read and write). Do not reuse a database or a token that was ever shown in a chat or a screenshot (see "If the token was shown or pasted somewhere" above). If the Turso website offers a location, choose AWS US East (N. Virginia, `aws-us-east-1`): PythonAnywhere is reported to run there, so it is the closest. Keep the address and the token in a private note.
* The check folder on PythonAnywhere (`~/ams-check`, with its own `.venv`), as in the check above.
* An **admin** login of the ERP (the pilot form is for admins).

**Part A - find your live site and bring the new code into it**

```bash
cd ~/ams-check
git pull
python3 tools/pa_where.py
```

`tools/pa_where.py` only **looks**: it changes nothing, uses no network and never prints a token, an address or a password. It shows (1) the web app's start-up file (on the Web tab: "WSGI configuration file"), the folder it starts the app from, and whether the two Turso lines are in that file (it says set / not set, never the values); (2) that live folder: the GitHub project it pulls from, its latest change, whether `git pull` can run, whether the offline add-on is already there, the database file and the biggest parts of the disk; (3) the virtualenvs and which of them hold Flask and `requests`. Then it prints **What is still to do** with the exact commands for your real paths. Normally two:

```bash
cd <your live folder> && git pull
<your live virtualenv>/bin/pip install 'requests>=2.31,<3'
```

(The second line is shown only when `requests` is missing from the live virtualenv. It installs that one package and changes nothing else in it.)

Run `python3 tools/pa_where.py` again: it must say `Offline add-on: there (version 0.3.0; the page layout loads it)`, and the live virtualenv must show a `requests` version. A `git pull` changes the files only: the running site uses the new code after the **Reload** in Part C.

* `git pull` prints an error (`local changes would be overwritten`, `not a git repository`, `refusing to merge unrelated histories`, `no such ref was fetched`)? Change nothing and send the message. Never force it (`--force`, `reset --hard` and `checkout .` throw work away).
* The tool says the live folder is **not a git clone**, or **pulls from another GitHub project** than your check folder: do not pull; send the whole screen.
* The tool cannot see the live folder (it says so): run it again with the folder the Web tab shows under "Source code": `python3 tools/pa_where.py --folder <that folder>`.

**Part B - the six-step check on the new database**

```bash
cd ~/ams-check
source .venv/bin/activate
unset TURSO_DATABASE_URL TURSO_AUTH_TOKEN
python tools/turso_check.py
```

Paste the address, then the token, when asked (the prompts are hidden). It must end with `PASS - Turso is ready for the offline-sync add-on.` Step 2 shows how long one round trip from PythonAnywhere to Turso takes (`answered in N ms`). If it ends with `FAIL - stopped at step N of 6`, send the whole screen (the address is not on it).

**Part C - switch the add-on on**

1. Web tab, line "WSGI configuration file": click the file name (an editor opens). The file needs `import os` near the top (the example in `DEPLOY_PA.md` starts with `import sys, os`; if yours has only `import sys`, add `import os`). Add these two lines **above** the line that loads the app (the one that ends with `import application`):

```python
os.environ["TURSO_DATABASE_URL"] = "paste the database address here, between the quotes"
os.environ["TURSO_AUTH_TOKEN"] = "paste the token here, between the quotes"
```

   Save. This file belongs to your account and is not part of the project, so the secrets never reach git. Type them nowhere else: not in a chat, not in a command line.
2. In `~/ams-check` run `python3 tools/pa_where.py` again: both Turso lines must say `set` (the token with its number of characters).
3. Web tab: the big green **Reload** button.
4. In a browser open `https://<your-user>.pythonanywhere.com/offline`. You must see **AMS works without internet** with three cards (Add a payment promise, Waiting entries, Open the ERP). "Not Found" means the add-on is still off: see the table at the end of this section.

**Part D - let each device learn the site (needs a signal, once per device)**

Sign in to the ERP as usual and open a few pages. At the bottom-right a small badge shows `Online`. Open `/offline`: it says "The offline pages are ready on this device: they open with no connection." iPhone/iPad: Share, then Add to Home Screen, and open AMS from there (a page kept only as a Safari tab can lose its stored data after about a week unused, KI-025). Android Chrome: menu, Install app. Computer Chrome/Edge: the install icon in the address bar (optional).

**Part E - the offline test (easiest on a computer with Chrome, signed in as an admin)**

1. Press F12, open Application, then Service workers: the status must say "activated and is running". Tick **Offline**. (On a phone or tablet switch on airplane mode instead.)
2. Reload the `/offline` page: it still opens.
3. Open the card "Add a payment promise" (`/offline/promise`) and fill in: Name of the supplier or party `Test Supplier A`, Type, Amount (Rs) `1250.50`, Promised for a time in the future, Note `step 6 test`. Press **Save on this device**. Expected: "Saved on this device. It is sent automatically when the connection is back. You do not need to do anything else." The badge reads `Offline (Queued: 1)`.
4. Add a second one (`Test Supplier B`, amount `500`): the badge reads `Offline (Queued: 2)`.
5. Untick **Offline** (airplane mode off). Within a few seconds the badge shows `Syncing...` and then `Online`. Open "Waiting entries" (`/offline/outbox`): under "On this device" nothing is left, and "Answers from the server" says "Added to the ERP as PP-......" twice.
6. Open the ERP's Payment Promises page (`/payment-promises/`): both test promises are there, once each.
7. When you are done, delete the two test promises with the board's delete button: they are real records in the ERP's database.

**Part F - look inside Turso (read only)**

```bash
cd ~/ams-check
source .venv/bin/activate
python tools/turso_peek.py
```

It asks for the address and the token again in hidden prompts (unless both are already set in the console). Expected: `Table sync_inbox: 2 entries  (2 posted)` and, for each entry, a line like `#2     posted    payment_promise   ERP number: PP-......`. What was typed stays hidden unless you add `--show-text` (for your own eyes: it is business data, so do not paste that screen anywhere). `--limit 30` shows more entries (at most 200) and `--status pending` only the ones not yet added to the ERP. It only reads: it creates, changes and deletes nothing, not even the table; and it never shows the address or the token.

What Parts E and F prove together: the device kept the entries while it had no signal, the server received each entry once (Turso holds one row per entry, however often it was sent), added it to the ERP, and told the device to delete its copy (the waiting list is empty).

**If something is wrong**

| You see | Most likely | What to do |
|---|---|---|
| `/offline` answers "Not Found" | The add-on is off. | `python3 tools/pa_where.py` says whether the code arrived, whether the two lines are in the file and whether `requests` is installed; then Reload. The Web tab's **Error log** shows `Error loading module 'offline_sync'` and the reason when the add-on could not start (for example `No module named 'requests'`). |
| No badge on the ERP pages | You are not signed in, or the old page layout is still loaded. | Sign in; Reload on the Web tab; refresh the browser page with Ctrl+F5. |
| The badge says `Offline (Queued: N)` while you are online | The browser cannot reach the site, or the site is switched off. | Open the site in another tab; see "Every month" below. |
| Entries stay waiting after the connection is back | The server cannot reach Turso, or the sign-in ended. | Sign in again and press **Sync Now**; read the message in the waiting list; run Part B and Part F. |
| An entry says "Needs fixing" | The ERP refused it (for example an amount above the limit) or the server kept a newer copy. | Open it in the waiting list, correct it and save: it is queued again. |
| Part B or F fails with a message from Turso | The database is asleep or blocked, or the token is wrong. | Read the message. Turso's free plan is reported to put a database to sleep after about 10 idle days and to block one that goes over its monthly limits: wake it on the Turso website. The entries are safe on the devices meanwhile. |

**Every month (free plan):** PythonAnywhere's free web app expires unless you press the extend button on the Web tab (as its pages state, about once a month). Devices keep their entries until the site is back.

**Switch it off again (two minutes, nothing is lost):** in the WSGI file put `#` in front of the two Turso lines (or delete them), Save, Reload. The add-on sleeps: its pages answer "Not Found", the layout loads nothing, and each device's next visit tells its browser to forget the offline pages. Entries still waiting on a device stay there until you switch the add-on on again.

### Copy an old backup into Turso (`tools/turso_import.py`)

Stage 1 of the owner's choice (2026-12-22) to make Turso the ERP's main database. It only **copies**: the ERP keeps using its own SQLite file and nothing in the running app changes. Run it once, in a console with the virtualenv on (PythonAnywhere, which reaches Turso, or any computer).

1. On the Turso website make a **new, empty database** for everything - the business data and the add-on's `sync_inbox` share it (one database, ADR-0009) - in region **AWS us-east-1** (PythonAnywhere's US servers are reported to run there; a far region makes every later request slower) and a token for that one database only (Read & Write). The tool refuses a database that already holds other tables.
2. Look first (nothing is sent, nothing is asked): `python tools/turso_import.py "old data bases/<the file>.amsdb" --dry-run`
3. Copy: `python tools/turso_import.py "old data bases/<the file>.amsdb"` - it asks for the **address** and then the **token** in hidden prompts (nothing you paste shows).
4. It ends with `PASS - the copy in Turso matches your file.` (exit code 0) or `FAIL - stopped at step N of 6.` (exit code 1, with what to do next).

What the six steps do: 1 reads the file (read-only, the file is never changed); 2 connects; 3 looks at the Turso database (refuses tables other than `sync_inbox`, or a table with more rows than the file); 4 rehearses the exact commands on two test tables, removed afterwards (it also notices whether the server checks links between tables by itself; the copy switches that check off for each group of rows); 5 copies the tables, the rows (in all-or-nothing groups of up to 100 rows / 200 KB), then indexes, views, triggers and id counters; 6 proves the copy: names, counts, kinds of values, lengths and totals are compared first as a shortcut - a difference in the sums alone does not fail it, a NOTE shows what answered differently - then EVERY row is read back and compared with the file value by value, and the rows are the proof (`--quick` skips that last part, so with a sum difference `--quick` fails and tells you to run without it).

* **Stopped half way** (bad connection, console closed, FAIL at step 5): run the same command again. It carries on where it stopped, never doubles a row and never deletes anything.
* **FAIL at step 3** ("already holds other tables" - anything besides `sync_inbox` - / "more rows than your file"): make another new, empty database.
* **FAIL at step 4** ("would not switch that off", "Turso refused one of the commands the copy uses"): nothing was copied; send the whole output (the fix is in the tool, KI-023).
* **FAIL at step 6 "NOT identical":** a row (or an id counter) differs - do not use that database; send the whole output. A `NOTE: every row is identical ...` line before PASS is fine: the sums answered differently, the rows did not (CHG-0026). If a row differs on a decimal number, that database holds the old 15-digit float copy (CHG-0027): rows already sent are never rewritten - add `--reset` to the same command instead: it drops this file's tables and views first (step 3 prints what it dropped; `sync_inbox` is kept) and copies everything again, on the SAME address and token (CHG-0028).
* `--only a,b` / `--skip a,b` copy chosen tables only (views and triggers are then left out).
* About 530 requests for the rows plus the checks: a few minutes, and a few seconds of PythonAnywhere's 100 CPU-seconds a day.
* The token of this database opens **all** the business data: keep it in a private note, never in a chat, a command line or git.
* On a normal computer (not PythonAnywhere's free plan, which cannot run it) Turso's own command does the same: `turso db create <new-name> --from-file <a copy of the file>` (the file must be in WAL mode and checkpointed; see Turso's import guide).

---

## Change log (append-only — never rewrite)

- 2026-12-10 · Document created; tracking-database procedures included · arena/cad15de0-amsv6 · (initial)
- 2026-12-22 · Offline-entry add-on step 3 of 6: Turso connection layer, sync_inbox definition (external Turso table, not an ERP table), tools/turso_check.py, requests dependency; no ERP table, route or page added · CHG-0019 / ADR-0007 / arena/f2b27980-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 3 follow-up: tools/turso_check.py asks for the Turso address and token in hidden prompts instead of export/read command lines (a token pasted into the wrong place was shown outside the console); plainer settings messages; test inventory 191 -> 227; runbook section 10 rewritten with a token-leak procedure; no ERP table, route or page added · CHG-0020 / ADR-0007 / arena/5136e26e-ams-turso · 07_TESTING_QA.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on step 4 of 6: POST /api/sync and GET /api/sync/hello, and the step that adds waiting entries to the ERP inside the same request (pilot: payment promise; a promise that arrives after its due time is accepted and shown overdue); 422 offline-sync tests (the Turso check tool gained a sixth step that tries the sync commands); no ERP table and no core file changed · CHG-0021 / ADR-0008 / arena/5136e26e-ams-turso · 03_ARCHITECTURE_DESIGN.md, 04_DATABASE_DESIGN.md, 05_API_ROUTES.md, 07_TESTING_QA.md, 08_SECURITY_ACCESS.md, 09_OPERATIONS_RUNBOOK.md
- 2026-12-22 · Offline-entry add-on, stage 1 of the owner's choice to make Turso the ERP's main database: tools/turso_import.py copies an SQLite backup into a NEW, EMPTY Turso database (hidden prompts for the address and token; reads the file read-only; rehearses its commands on test tables; copies tables, rows, indexes, views, triggers and id counters; then proves the copy by reading every row back and comparing it value by value); TursoClient.batch() gained an optional setup list; the ERP itself is unchanged and still uses its own SQLite file (ADR-0007 stands) · CHG-0022 / BL-022 / arena/5136e26e-ams-turso; runbook section 10 gained "Copy an old backup into Turso"
- 2026-12-22 · Offline-entry add-on step 5 of 6: runbook gained "The device side" (what staff see, installing, trying it with the browser's offline switch, an entry that needs fixing, starting a device from scratch, new versions) · CHG-0023 / arena/5136e26e-ams-turso · 09_OPERATIONS_RUNBOOK.md
- 2026-12-23 · Offline-entry add-on step 6 of 6: the go-live checklist ("Going live on PythonAnywhere": find the live site, the six-step Turso check on a new database, the two Turso lines in the WSGI file, each device learns the site, the offline test offline -> queue -> reconnect -> promises on the ERP board, looking inside Turso, what to do if, the monthly extend button, switching the add-on off); tools/pa_where.py and tools/turso_peek.py (read-only; neither prints a token or an address); no add-on file, ERP table, route or page changed · CHG-0024 / arena/5136e26e-ams-turso
- 2026-12-24 · First real run fixes (CHG-0026): import step 6 - reading every row back is the proof (a sums difference only NOTEs; `--quick` still fails on one), sync_inbox may share the business database (one database, ADR-0009); pa_where finds a project that lives in the home folder; no add-on file, ERP table, route or page changed · CHG-0026 / arena/5136e26e-ams-turso
- 2026-12-24 · Float fix (CHG-0027): hosted Turso read JSON-number floats as 15 significant digits; floats now travel as text (every digit kept), CAST for untyped columns; a copy already sent keeps its digits, ; no add-on file, ERP table, route or page changed · CHG-0027 / arena/5136e26e-ams-turso
- 2026-12-24 · --reset (CHG-0028): the owner keeps the same address and token; the flag drops this file's tables and views (sync_inbox kept, foreign tables still refuse) and copies everything again · CHG-0028 / arena/5136e26e-ams-turso
