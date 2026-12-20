#!/usr/bin/env python3
"""Phase-5 cleanup preview for the storage program — READ-ONLY, never deletes.

Re-runs the exact CLN-001…CLN-006 preview predicates from
SDLC/DATABASE_CLEANUP_HISTORY.md and prints measured counts (plus sample rows
where the doc asks for them) so the owner can approve each cleanup against
current numbers.  Every statement in this file is a SELECT.

Usage:
    .venv/bin/python tools/cleanup_preview.py [--db PATH]

Defaults to the live APP_DB_PATH (or the app's configured database).  Pass
--db to preview against a copy/snapshot instead.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', help='database file to preview (default: live APP_DB_PATH)')
    args = parser.parse_args()

    db_path = args.db or os.environ.get('APP_DB_PATH')
    if not db_path:
        # Same default the app uses (app/services/constants.py).
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        db_path = os.path.join(root, 'instance', 'ahmed_cement_v44_fresh.db')
    if not os.path.exists(db_path):
        print(f'error: no database at {db_path}', file=sys.stderr)
        return 2

    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    out = {}
    try:
        out['database'] = os.path.abspath(db_path)
        out['size_bytes'] = os.path.getsize(db_path)
        ref = con.execute('SELECT MAX(occurred_at) FROM activity_event').fetchone()[0] \
            or con.execute('SELECT MAX(timestamp) FROM audit_log').fetchone()[0]
        out['reference_now'] = ref

        def one(sql, params=()):
            return con.execute(sql, params).fetchone()

        # CLN-001 — heartbeat telemetry rows
        cnt, lo, hi = one(
            "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM audit_log "
            "WHERE action = 'http.post.system.activity_heartbeat'")
        out['CLN-001'] = {'rows': cnt, 'min_timestamp': lo, 'max_timestamp': hi}

        # CLN-002 — generic non-heartbeat http.* rows, per action
        rows = con.execute(
            "SELECT action, COUNT(*) FROM audit_log "
            "WHERE action LIKE 'http.%' AND action <> 'http.post.system.activity_heartbeat' "
            "GROUP BY action ORDER BY 2 DESC").fetchall()
        out['CLN-002'] = {'rows': sum(n for _, n in rows),
                          'by_action': {a: n for a, n in rows}}

        # CLN-003 — page views older than 30 days
        out['CLN-003'] = {'rows': one(
            "SELECT COUNT(*) FROM activity_event WHERE category = 'view' "
            "AND occurred_at < datetime(?, '-30 days')", (ref,))[0]}

        # CLN-004 — non-view rows older than 365 days
        out['CLN-004'] = {'rows': one(
            "SELECT COUNT(*) FROM activity_event WHERE category <> 'view' "
            "AND occurred_at < datetime(?, '-365 days')", (ref,))[0]}

        # CLN-005 — ended sessions older than 90 days (open rows are NEVER touched)
        sess = {}
        for table, seen, ended in (('user_login_session', 'last_seen_at', 'ended_at'),
                                   ('activity_session', 'last_heartbeat_at', 'ended_at')):
            sess[table] = {
                'ended_older_than_90d': one(
                    f'SELECT COUNT(*) FROM {table} WHERE {ended} IS NOT NULL '
                    f"AND {ended} < datetime(?, '-90 days')", (ref,))[0],
                'open_rows': one(
                    f'SELECT COUNT(*) FROM {table} WHERE {ended} IS NULL')[0],
            }
        out['CLN-005'] = sess

        # CLN-006 — derived-mirror update rows (JSON subset rule; keep any mixed row)
        derived = {'total', 'balance', 'balance_minor'}
        kill = keep = 0
        samples = []
        for rid, action, cj in con.execute(
                "SELECT id, action, changed_json FROM activity_event "
                "WHERE category = 'update' AND action IN "
                "('update:Material', 'update:Account')"):
            try:
                fields = {e.get('field') for e in json.loads(cj or '[]')}
            except ValueError:
                fields = None
            if fields and fields <= derived:
                kill += 1
                if len(samples) < 20:
                    samples.append({'id': rid, 'action': action,
                                    'changed_json': (cj or '')[:200]})
            else:
                keep += 1
        out['CLN-006'] = {'rows': kill, 'kept_mixed_rows': keep,
                          'samples': samples}
    finally:
        con.close()

    print(json.dumps(out, indent=2, ensure_ascii=False))
    print('\n(READ-ONLY preview — nothing was deleted.  See '
          'SDLC/DATABASE_CLEANUP_HISTORY.md for the predicates and the '
          'approval + backup + VACUUM steps.)', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
