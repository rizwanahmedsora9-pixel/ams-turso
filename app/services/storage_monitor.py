"""Phase-6 storage control for the 500 MB lifetime database budget.

Read-only size probe + threshold classification + once-a-day file snapshot.
The strict rule from the storage program (SDLC/STORAGE_OPTIMIZATION_PLAN.md
§Phase 6): **never write a database row per check**.  Everything here is
either an ``os.stat``, a read-only SQL aggregate, or a small JSON file next to
the database — the monitoring itself must not grow the storage it watches.

Thresholds (SDLC/DATABASE_STORAGE_AUDIT.md §8), in decimal MB to match the
budget wording (1 MB = 1,000,000 B — the conservative reading of the
Supabase 500 MB limit):

    300 MB  warning          — plan an archive review
    350 MB  archive review   — run the CLN cleanup previews
    400 MB  high priority    — act now; growth is closing on the budget
    425 MB  critical         — within 75 MB of the lifetime limit

Only ever *recommends* a cleanup preview — this module never deletes anything.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta

LOG = logging.getLogger(__name__)

MB = 1_000_000
BUDGET_BYTES = 500 * MB

# (threshold bytes, level, message)
THRESHOLDS = (
    (425 * MB, 'critical',
     'CRITICAL: database storage is within 75 MB of the 500 MB lifetime '
     'budget. Run the approved cleanup previews (SDLC/DATABASE_CLEANUP_HISTORY.md) '
     'and archive before further imports.'),
    (400 * MB, 'high',
     'High priority: database storage has passed 400 MB of the 500 MB '
     'lifetime budget. Review the storage audit and start the cleanup preview '
     'approval process now.'),
    (350 * MB, 'review',
     'Archive review due: database storage has passed 350 MB of the 500 MB '
     'lifetime budget. Run the cleanup previews in '
     'SDLC/DATABASE_CLEANUP_HISTORY.md and get owner approval.'),
    (300 * MB, 'warning',
     'Warning: database storage has passed 300 MB of the 500 MB lifetime '
     'budget. Plan an archive review; log retention should be running daily.'),
)


def _db_paths():
    """Main + tracking database files (the two stores that share the budget)."""
    from app.services.constants import db_path

    paths = [db_path]
    tracking = os.environ.get('TRACKING_DB_PATH') or os.path.join(
        os.path.dirname(db_path), 'ams_tracking.db')
    if os.path.abspath(tracking) != os.path.abspath(db_path):
        paths.append(tracking)
    return paths


def _snapshot_path():
    from app.services.constants import db_path

    return os.path.join(os.path.dirname(db_path), 'storage_health_snapshot.json')


def current_size_bytes():
    """Live size of both database files.  A stat call — no database access."""
    total = 0
    for path in _db_paths():
        try:
            total += os.path.getsize(path)
        except OSError:
            continue
    return total


def level_for(size_bytes):
    """(level, message) for a size; ('ok', '') below the first threshold."""
    for threshold, level, message in THRESHOLDS:
        if size_bytes >= threshold:
            return level, message
    return 'ok', ''


def _read_snapshot():
    try:
        with open(_snapshot_path(), 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def _write_snapshot(data):
    try:
        tmp = _snapshot_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh)
        os.replace(tmp, _snapshot_path())
    except OSError:
        LOG.debug('storage_monitor: snapshot write failed', exc_info=True)


def _top_tables():
    """Top-5 tables of the main DB by page bytes (dbstat is optional)."""
    try:
        from models import db
        rows = db.session.execute(db.text(
            'SELECT name, SUM(pgsize) AS sz FROM dbstat '
            'GROUP BY name ORDER BY sz DESC LIMIT 5'
        )).fetchall()
        return [{'table': r[0], 'bytes': int(r[1] or 0)} for r in rows]
    except Exception:
        return []


def _maybe_refresh_snapshot(size_bytes):
    """At most one snapshot per day, stored in a FILE — never a DB row."""
    snap = _read_snapshot()
    today = datetime.utcnow().strftime('%Y-%m-%d')
    try:
        last = (snap.get('updated_at') or '')[:10]
    except Exception:
        last = ''
    if last == today:
        return snap
    history = [h for h in (snap.get('history') or []) if h.get('date') != today]
    history.append({'date': today, 'size_bytes': size_bytes})
    history = history[-400:]          # ~13 months of daily points
    snap = {
        'updated_at': datetime.utcnow().isoformat(timespec='seconds'),
        'size_bytes': size_bytes,
        'history': history,
        'top_tables': _top_tables(),
    }
    _write_snapshot(snap)
    return snap


def _growth(history):
    """Bytes added since the history point closest to 30 days ago."""
    if not history:
        return None
    target = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d')
    base = None
    for point in history:
        if point.get('date', '') <= target:
            base = point
    if base is None:
        base = history[0]
    return {
        'since': base.get('date'),
        'delta_bytes': max(0, history[-1].get('size_bytes', 0) - base.get('size_bytes', 0)),
    }


def storage_status(refresh=True):
    """Everything the dashboard badge needs.  Read-only.

    Returns ``level: ok|warning|review|high|critical``.  Safe to call on
    every page render — one ``os.stat`` per file; the daily JSON refresh only
    rewrites the snapshot file at most once per day.
    """
    size = current_size_bytes()
    level, message = level_for(size)
    snap = _maybe_refresh_snapshot(size) if refresh else _read_snapshot()
    return {
        'size_bytes': size,
        'size_mb': round(size / MB, 1),
        'budget_bytes': BUDGET_BYTES,
        'budget_mb': int(BUDGET_BYTES / MB),
        'pct': round(size * 100.0 / BUDGET_BYTES, 1),
        'level': level,
        'message': message,
        'thresholds': [
            {'mb': t // MB, 'level': lv, 'reached': size >= t}
            for t, lv, _ in THRESHOLDS
        ],
        'top_tables': snap.get('top_tables') or [],
        'growth': _growth(snap.get('history') or []),
        'snapshot_at': snap.get('updated_at'),
        'main_db_bytes': (os.path.getsize(_db_paths()[0])
                          if os.path.exists(_db_paths()[0]) else 0),
    }
