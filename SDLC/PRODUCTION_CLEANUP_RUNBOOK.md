# PRODUCTION CLEANUP RUNBOOK — owner-approved execution (2026-12-20)

> **Owner approval recorded 2026-12-20 (chat):** “I WANT ALL UNNECESSARY
> REMOVE DATA” — all six CLN items approved, execution on the production
> server via console commands, automatic daily purge enabled afterwards.
> Predicates and safety rules: [DATABASE_CLEANUP_HISTORY.md](DATABASE_CLEANUP_HISTORY.md).

**Target:** PythonAnywhere console — the project directory is wherever you
cloned the repo (example below: `~/ams`; on account `mirzazain90` the repo
lives at `/home/mirzazain90` and every `~/ams` prefix below simply becomes
that directory — the commands use relative `instance/...` paths on purpose).
Main database `<project>/instance/ahmed_cement_v44_fresh.db` (plus
`instance/ams_tracking.db`).  `wsgi.py` resolves the DB relative to its own
folder, so no path editing is needed wherever the project lives.
**When:** quiet hours — no one clicking in the app. Total downtime-free, but
keep it to a few minutes.

**Console environment note:** do **not** export `APP_DB_PATH` to a hardcoded
path that may not exist on your account (e.g. `~/ams/...` when the project is
actually at `~`).  With the variable unset, `wsgi.py`/`constants.py` resolve
`<project>/instance/...` automatically; a wrong export silently points the
tools at (or creates) an empty database.

---

## STEP 0 — Deploy the updated code first (stops the noise)

Upload/refresh the app from the latest `main` the same way you normally
deploy (DEPLOY_PA.md §1–2: zip upload + unzip over `~/ams/`, or `git pull`
if your PA project is a git clone), then **Reload** the web app.

This matters: the old code keeps writing heartbeat/duplicate rows every
minute. Deploy first → then delete once. (Migration 0019 and all fixes apply
automatically at boot.)

## STEP 1 — Console setup + backups

Open a **PA Bash console** in the project directory (where you cloned the
repo), and make sure the virtualenv exists (DEPLOY_PA.md §2 —
`python3 -m venv venv` + `venv/bin/pip install -r requirements.txt` if you
have not created it yet):

```bash
cd <project>          # e.g. cd ~/ams   — or just cd ~ if you cloned there
unset APP_DB_PATH     # let wsgi.py's folder-relative resolution take over
cp instance/ahmed_cement_v44_fresh.db instance/ahmed_cement_v44_fresh.db.bak-20261220
cp instance/ams_tracking.db instance/ams_tracking.db.bak-20261220
venv/bin/python tools/maintenance.py backup-now
venv/bin/python - <<'PY'
import sqlite3
con = sqlite3.connect('instance/ahmed_cement_v44_fresh.db')
for t in ('user','client','direct_sale','payment','audit_log','activity_event'):
    try: print(t, con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
    except Exception as e: print(t, 'ERR', e)
PY
```

The last block is a **safety check**: it must print your real row counts
(clients/sales/payments above zero) before any deletion.  If it prints
zeros/errors, STOP — you are pointing at the wrong file.

Note the backup path printed by the last command. Restore is always possible:

```bash
venv/bin/python tools/maintenance.py restore <printed-backup-path> --confirm
```

## STEP 2 — Preview (shows exactly what will be deleted)

```bash
venv/bin/python tools/cleanup_preview.py --db instance/ahmed_cement_v44_fresh.db
```

Expected order of magnitude (numbers grow with every day since 2026-12-16):
CLN-001 ≈ 18–19k rows · CLN-002 ≈ 2.7k rows · CLN-006 ≈ 2k rows ·
CLN-003/004/005 = 0 (nothing old enough yet — the daily purge covers them
later). **If a number is wildly different (e.g. 10×), STOP and ask before
deleting.**

## STEP 3 — Delete (approved predicates only)

```bash
venv/bin/python - <<'PY'
import sqlite3, json
DB = 'instance/ahmed_cement_v44_fresh.db'
con = sqlite3.connect(DB)
cur = con.cursor()

# CLN-001 — heartbeat telemetry (pure presence noise)
cur.execute("DELETE FROM audit_log WHERE action='http.post.system.activity_heartbeat'")
print('CLN-001 deleted:', cur.rowcount)

# CLN-002 — generic http.* rows for VERIFIED-COVERED endpoints only.
# Every action below has its own activity_event/semantic audit rows
# (verified in the S-002 coverage work + policy tests).
# The remaining tail (report runs, reminder posts, rare one-off endpoints)
# is intentionally KEPT — it is the only historical trace of those actions.
COVERED = (
  'http.post.sales.add_direct_sale', 'http.post.accounts.add_transaction',
  'http.post.masters.add_client', 'http.post.sales.add_booking',
  'http.post.sales.void_transaction', 'http.post.sales.edit_direct_sale',
  'http.post.masters.edit_client', 'http.post.sales.edit_booking',
  'http.post.misc.add_material', 'http.post.auth.login',
  'http.post.accounts.add_loan_movement', 'http.post.sales.add_material_return',
  'http.post.ledgers.client_booking_cancel', 'http.post.accounts.void_transaction',
  'http.post.sales.hold_direct_sale', 'http.post.sales.resume_direct_sale_draft',
  'http.post.masters.client_opening_balance', 'http.post.ops.grn',
  'http.post.masters.add_supplier', 'http.post.masters.add_delivery_person',
  'http.post.sales.delete_transaction', 'http.post.misc.add_material_category',
)
marks = ','.join('?' * len(COVERED))
cur.execute(f"DELETE FROM audit_log WHERE action IN ({marks})", COVERED)
print('CLN-002 deleted:', cur.rowcount)

# CLN-003 / CLN-004 — rolling age windows (expect 0 until rows age)
cur.execute("DELETE FROM activity_event WHERE category='view' "
            "AND occurred_at < datetime('now','-30 days')")
print('CLN-003 deleted:', cur.rowcount)
cur.execute("DELETE FROM activity_event WHERE category<>'view' "
            "AND occurred_at < datetime('now','-365 days')")
print('CLN-004 deleted:', cur.rowcount)

# CLN-005 — ended sessions only (NEVER touches open sessions)
cur.execute("DELETE FROM user_login_session "
            "WHERE ended_at IS NOT NULL AND ended_at < datetime('now','-90 days')")
print('CLN-005a deleted:', cur.rowcount)
cur.execute("DELETE FROM activity_session "
            "WHERE ended_at IS NOT NULL AND ended_at < datetime('now','-90 days')")
print('CLN-005b deleted:', cur.rowcount)

# CLN-006 — derived-mirror update rows (Material.total / Account.balance*).
# JSON-subset rule: any row that ALSO changed a real field is kept.
derived = {'total', 'balance', 'balance_minor'}
ids = []
for rid, cj in cur.execute(
    "SELECT id, changed_json FROM activity_event "
    "WHERE category='update' AND action IN ('update:Material','update:Account')").fetchall():
    try:
        fields = {e.get('field') for e in json.loads(cj or '[]')}
    except ValueError:
        fields = None
    if fields and fields <= derived:
        ids.append(rid)
cur.executemany("DELETE FROM activity_event WHERE id=?", [(i,) for i in ids])
print('CLN-006 deleted:', len(ids))

con.commit()
con.close()
print('DONE — business and financial audit tables were not touched.')
PY
```

## STEP 4 — Reclaim the disk space (SQLite keeps freed pages until VACUUM)

```bash
venv/bin/python - <<'PY'
import sqlite3, os
DB = 'instance/ahmed_cement_v44_fresh.db'
print('size before MB:', round(os.path.getsize(DB)/1e6, 1))
con = sqlite3.connect(DB)
con.execute('PRAGMA busy_timeout=60000')
con.execute('VACUUM')
con.close()
print('size after  MB:', round(os.path.getsize(DB)/1e6, 1))
PY
```

If VACUUM reports `database is locked`: Reload the web app and run it again.

## STEP 5 — Verify

```bash
venv/bin/python tools/cleanup_preview.py --db instance/ahmed_cement_v44_fresh.db
venv/bin/python tools/maintenance.py storage-status
```

Expected: CLN-001/002/006 counts ≈ 0 (only the intentionally-kept tail
remains in CLN-002), `storage-status` shows a smaller size and `level: ok`.

## STEP 6 — Enable the automatic daily purge (approved)

Edit the scheduled task (**Tasks** tab) to (adjust the directory to where
the project lives):

    cd <project> && AMS_LOG_PURGE_AUTO=1 venv/bin/python tools/maintenance.py backup-daily

From then on, aged page views (30 d), aged non-view rows (365 d) and ended
sessions (90 d) are removed automatically every day — business data and all
financial audit tables are never touched by it.

## STEP 7 — Record the run

Paste the STEP-3 “deleted:” numbers + STEP-4 before/after sizes back to the
agent (or into `SDLC/DATABASE_CLEANUP_HISTORY.md` → Executed cleanups) so the
audit history closes with real after-counts.

---

### Rollback (if anything looks wrong)

```bash
venv/bin/python tools/maintenance.py restore <printed-backup-path> --confirm
```

or simply copy the `.bak-20261220` files back over the originals while the
web app is reloaded.

---

## PA free-tier disk quota (`OSError: [Errno 122] Disk quota exceeded`)

The PythonAnywhere **account** file quota is smaller than
(repo + venv + database + backups + old artifacts) combined.  If
`backup-daily` fails with `Disk quota exceeded`, the database is fine — the
account disk is simply full.  Daily backups are the safety net for the
retention system, so free space immediately:

```bash
du -sh ~/backups ~/instance ~/venv ~/"old data bases" ~/* 2>/dev/null | sort -rh | head -15
venv/bin/python tools/maintenance.py verify backups/db/backup_<newest>   # confirm the kept backup is intact
rm -rf instance/storage/temp/.tmp-backup-* instance/storage/temp/.tmp-daily-db-*   # staging leftovers of finished/failed backup runs
rm -rf ~/"old data bases" ~/amsv6.zip ~/sdlc-software-development-loop-cycle.zip ~/_EXTRA_* ~/__pycache__ ~/deliverables ~/AMS_FULL_AUDIT_REPORT
rm -f instance/ahmed_cement_v44_fresh.db.bak-20261220 instance/ams_tracking.db.bak-20261220
```

The **largest** reclaim on a free-tier account is usually
`instance/storage/temp/.tmp-*` — every backup run stages a full database
copy there, and a failed run (e.g. disk quota) leaves the staged copy
behind.  Safe to delete: those staging dirs, the repo artifacts above (they
live in GitHub history) and the raw `.bak` copies **once** a validated
`backups/db/backup_*` folder of the same pre-cleanup state exists.  Keep
exactly one pre-cleanup backup plus the newest daily one — daily backups
self-prune to `keep_days` (default 1), but manual `backup-now` folders
accumulate and each is ≈ one database size.

**Further reserve, only if the quota bar gets tight again** (observed on the
production host: `instance/migration` ≈ 55 MB and `instance/logs` ≈ 25 MB):
old `instance/logs/*.log*` files can be trimmed, but keep the newest one;
`instance/migration` holds historical migration artifacts — treat it as
evidence and do not delete it without the owner's explicit decision.
Then re-run `backup-daily` and confirm `"ok": true`.
