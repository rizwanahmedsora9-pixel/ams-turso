"""Storage & logging policy regressions (Database Storage Optimization program).

Each test pins one rule from ``SDLC/LOGGING_POLICY.md``:

* technical telemetry (presence heartbeat, theme, alarm acks) never writes a
  permanent ``audit_log`` row (S-001);
* one business fact -> one authoritative audit record per class (S-002/S-003);
* genuine business changes still produce their audit rows (never weaken
  accountability while removing noise);
* derived-mirror updates and identity-normalization rewrites write no noise
  rows (S-004), while real field edits still log.

The suite boots a throw-away app per test (tmp APP_DB_PATH) — it never touches
a real instance database.
"""
import pytest

from app import create_app
from models import (
    Account,
    ActivityEvent,
    ActivitySession,
    AuditLog,
    ClientCategory,
    Entry,
    Material,
    db,
)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DB_PATH', str(tmp_path / 'main.db'))
    monkeypatch.setenv('AMS_SCHEMA_VERSION', 'v44')
    monkeypatch.setenv('DB_HEALTH_SNAPSHOT_PATH', str(tmp_path / 'health.json'))
    monkeypatch.setenv('SECRET_KEY', 'logging-policy-tests')
    monkeypatch.setenv('DEFAULT_ADMIN_USER', 'LogAdmin')
    monkeypatch.setenv('DEFAULT_ADMIN_PASSWORD', 'log-admin-pass-123')
    monkeypatch.setenv('AMS_LOGIN_THROTTLE', '0')
    monkeypatch.delenv('TRACKING_DB_PATH', raising=False)
    app = create_app({
        'TESTING': True,
        'INSTANCE_PATH': tmp_path / 'instance',
        'ENABLE_BACKGROUND_WORKERS': False,
        'DAILY_BACKUP_SCHEDULER': False,
        'SESSION_COOKIE_SECURE': False,
        'BACKUP_DIR': str(tmp_path / 'backups'),
        'MAINTENANCE_TEMP_DIR': str(tmp_path / 'maint-temp'),
    })
    assert not app.config.get('AMS_BOOTSTRAP_ERROR')
    client = app.test_client()
    assert client.post('/login', data={
        'username': 'LogAdmin',
        'password': 'log-admin-pass-123',
    }).status_code == 302
    return app, client, tmp_path


def _count(app, model, **filters):
    with app.app_context():
        q = model.query.filter_by(**filters) if filters else model.query
        return q.count()


def _audit_actions(app):
    with app.app_context():
        return [r.action for r in AuditLog.query.order_by(AuditLog.id.asc()).all()]


# ---------------------------------------------------------------------------
# S-001 — heartbeats must not create permanent audit rows
# ---------------------------------------------------------------------------

def test_heartbeats_write_no_audit_log_rows(desk):
    app, client, _ = desk
    before = _count(app, AuditLog)
    for i in range(3):
        resp = client.post('/api/activity/heartbeat', json={
            'path': '/dashboard', 'title': 'Dashboard', 'visible': True,
            'idle_sec': 5,
        })
        assert resp.status_code in (200, 204)
    # Not a single permanent audit row for the three beats …
    assert _count(app, AuditLog) == before
    # … and the presence row is still maintained (online-user feature intact).
    with app.app_context():
        beats = ActivitySession.query.all()
        assert beats, 'heartbeat must upsert the presence row'
        assert sum(int(b.beat_count or 0) for b in beats) >= 3
        assert beats[0].last_heartbeat_at is not None


def test_theme_preference_and_due_ack_write_no_audit_rows(desk):
    app, client, _ = desk
    before = _count(app, AuditLog)
    resp = client.post('/api/ui/theme', json={'theme': 'dark_navy'})
    assert resp.status_code in (200, 204, 302, 400, 404)  # route exists; state optional
    resp = client.post('/api/notifications/due/ack', json={'ids': []})
    assert resp.status_code in (200, 204, 400)
    assert _count(app, AuditLog) == before


# ---------------------------------------------------------------------------
# S-002/S-003 — one business fact, one authoritative record per class
# ---------------------------------------------------------------------------

def test_login_writes_one_audit_row_and_one_activity_row(desk):
    app, client, tmp_path = desk
    client.post('/logout')
    with app.app_context():
        AuditLog.query.delete()
        ActivityEvent.query.delete()
        db.session.commit()
    resp = client.post('/login', data={
        'username': 'LogAdmin', 'password': 'log-admin-pass-123',
    })
    assert resp.status_code == 302
    actions = _audit_actions(app)
    login_audits = [a for a in actions if 'login' in a]
    assert login_audits == ['auth.login'], (
        'one login must produce exactly one semantic audit row, '
        f'got {actions}'
    )
    with app.app_context():
        logins = ActivityEvent.query.filter_by(category='login').all()
        assert len(logins) == 1
        assert logins[0].result == 'success'


def test_logout_writes_one_audit_row_one_activity_row_and_ends_presence(desk):
    app, client, _ = desk
    # A beat first, so an open presence row exists for this session.
    client.post('/api/activity/heartbeat', json={
        'path': '/', 'title': 'Home', 'visible': True, 'idle_sec': 0})
    with app.app_context():
        AuditLog.query.delete()
        ActivityEvent.query.delete()
        db.session.commit()
        open_before = ActivitySession.query.filter_by(ended_at=None).count()
        assert open_before >= 1
    resp = client.post('/logout')
    assert resp.status_code == 302
    actions = _audit_actions(app)
    assert actions == ['auth.logout'], f'logout must log once, got {actions}'
    with app.app_context():
        outs = ActivityEvent.query.filter_by(category='login').all()
        assert len(outs) == 1
        assert outs[0].result in ('logout', 'session_end')
        # The presence row must be CLOSED by the logout (S-003 fix): the old
        # hook closed it from an already-popped sid, so rows stayed open for
        # ever (measured 25/25 unended on the 2026-12-16 snapshot).
        still_open = ActivitySession.query.filter_by(ended_at=None).count()
        assert still_open < open_before, 'logout must end the presence row'


# ---------------------------------------------------------------------------
# S-004 — derived mirrors and identity normalization are not audit events
# ---------------------------------------------------------------------------

def test_derived_mirror_updates_write_no_activity_rows(desk):
    app, client, _ = desk
    with app.app_context():
        mat = Material(code='PT-M1', name='POLICY TEST MATERIAL')
        acc = Account(name='POLICY TEST ACC', category='cash',
                      account_type='cash', is_active=True, balance=100.0)
        db.session.add_all([mat, acc])
        db.session.commit()
        mat_id, acc_id = mat.id, acc.id
        ActivityEvent.query.delete()
        db.session.commit()
    # ORM capture only stages inside a request context — wrap the mutation.
    with app.test_request_context():
        mat = db.session.get(Material, mat_id)
        mat.total = 42.5
        acc = db.session.get(Account, acc_id)
        acc.balance = 55.0
        acc.balance_minor = 5500
        db.session.commit()
    assert _count(app, ActivityEvent) == 0, (
        'Material.total / Account.balance are derived mirrors — no audit rows'
    )


def test_real_field_edit_still_writes_activity_row(desk):
    app, client, _ = desk
    with app.app_context():
        mat = Material(code='PT-M2', name='POLICY TEST MATERIAL 2')
        db.session.add(mat)
        db.session.commit()
        mat_id = mat.id
        ActivityEvent.query.delete()
        db.session.commit()
    with app.test_request_context():
        mat = db.session.get(Material, mat_id)
        mat.name = 'POLICY TEST MATERIAL 2 RENAMED'
        # A derived flip in the same flush must not swallow the real edit.
        mat.total = 7.5
        db.session.commit()
        rows = ActivityEvent.query.filter_by(action='update:Material').all()
        assert len(rows) == 1
        assert 'name' in (rows[0].changed_json or '')


def test_identity_normalization_rewrite_writes_no_activity_row(desk):
    app, client, _ = desk
    with app.app_context():
        e = Entry(bill_no='INV-20260101120000', source_bill_no='INV-20260101120000',
                  client='POLICY TEST', material='Cement', qty=1,
                  transaction_type='SALE')
        db.session.add(e)
        db.session.commit()
        e_id = e.id
        ActivityEvent.query.delete()
        db.session.commit()
    with app.test_request_context():
        # The system re-stamps a temporary invoice number to the final bill
        # number — the relink step of the same sale, not a user edit.
        e = db.session.get(Entry, e_id)
        e.bill_no = 'SB-SL-9001'
        e.source_bill_no = 'SB-SL-9001'
        db.session.commit()
    assert _count(app, ActivityEvent) == 0, (
        'temp-invoice -> final-bill normalization is not a business edit'
    )


def test_genuine_bill_renumber_still_writes_activity_row(desk):
    app, client, _ = desk
    with app.app_context():
        e = Entry(bill_no='SB-SL-100', source_bill_no='SB-SL-100',
                  client='POLICY TEST', material='Cement', qty=1,
                  transaction_type='SALE')
        db.session.add(e)
        db.session.commit()
        e_id = e.id
        ActivityEvent.query.delete()
        db.session.commit()
    with app.test_request_context():
        # A real renumber between two permanent bill numbers stays audited.
        e = db.session.get(Entry, e_id)
        e.bill_no = 'SB-SL-101'
        e.source_bill_no = 'SB-SL-101'
        db.session.commit()
        rows = ActivityEvent.query.filter_by(action='update:Entry').all()
        assert len(rows) == 1, 'genuine renumbering must stay audited'


# ---------------------------------------------------------------------------
# S-012 — session sweep: end the never-closed, delete the long-ended
# ---------------------------------------------------------------------------

def test_purge_ends_stale_open_sessions_and_deletes_long_ended(desk):
    app, client, _ = desk
    from datetime import timedelta

    from app.services.activity_capture import purge
    from models import UserLoginSession, pk_model_now

    with app.app_context():
        now = pk_model_now()
        ancient = now - timedelta(days=400)
        stale = now - timedelta(days=30)
        db.session.add_all([
            # Silent 30 days: must be ENDED by the sweep, not deleted.
            ActivitySession(activity_sid='s012-stale-act', user_id=1, username='u',
                            first_seen_at=stale, last_heartbeat_at=stale),
            UserLoginSession(sid='s012-stale-login', user_id=1, username='u',
                             created_at=stale, last_seen_at=stale),
            # Fresh: must stay open.
            ActivitySession(activity_sid='s012-fresh-act', user_id=1, username='u',
                            first_seen_at=now, last_heartbeat_at=now),
            # Ended 400 days ago: past the 90-day session retention.
            ActivitySession(activity_sid='s012-old-act', user_id=1, username='u',
                            first_seen_at=ancient, last_heartbeat_at=ancient,
                            ended_at=ancient),
            UserLoginSession(sid='s012-old-login', user_id=1, username='u',
                             created_at=ancient, last_seen_at=ancient, ended_at=ancient),
        ])
        db.session.commit()
        removed = purge()
        stale_act = ActivitySession.query.filter_by(activity_sid='s012-stale-act').one()
        assert stale_act.ended_at is not None, 'stale open session must be ended'
        assert stale_act.ended_at == stale_act.last_heartbeat_at
        fresh_act = ActivitySession.query.filter_by(activity_sid='s012-fresh-act').one()
        assert fresh_act.ended_at is None, 'fresh session must stay open'
        assert removed['stale_ended']['activity_session'] >= 1
        assert removed['stale_ended']['user_login_session'] >= 1
        assert ActivitySession.query.filter_by(activity_sid='s012-old-act').count() == 0
        assert UserLoginSession.query.filter_by(sid='s012-old-login').count() == 0
        assert UserLoginSession.query.filter_by(sid='s012-stale-login').one().ended_at is not None


# ---------------------------------------------------------------------------
# S-010 — page-view buckets: assets are not views, document downloads are
# ---------------------------------------------------------------------------

def test_page_views_skip_assets_but_keep_document_downloads(desk):
    app, client, _ = desk
    from app.services.activity_capture import log_page_view

    with app.test_request_context('/assets/logo.png'):
        assert log_page_view('/assets/logo.png', 'logo') is False
    with app.test_request_context('/fonts/naskh.woff2'):
        assert log_page_view('/fonts/naskh.woff2', 'font') is False
    with app.test_request_context('/reports/daily.pdf'):
        assert log_page_view('/reports/daily.pdf', 'report') is True
    with app.test_request_context('/export/ledger.csv'):
        assert log_page_view('/export/ledger.csv', 'ledger export') is True
    with app.app_context():
        buckets = ActivityEvent.query.filter_by(category='view').count()
    assert buckets == 2, (
        'asset fetches must not create buckets; pdf/csv hits must'
    )


# ---------------------------------------------------------------------------
# S-009 — every activity row carries the request correlation id
# ---------------------------------------------------------------------------

def test_activity_rows_carry_request_id(desk):
    app, client, _ = desk
    with app.app_context():
        if not ClientCategory.query.filter_by(name='General').first():
            db.session.add(ClientCategory(name='General'))
            db.session.commit()
        ActivityEvent.query.delete()
        db.session.commit()
    client.post('/add_client', data={
        'name': 'S009 CLIENT', 'code': 'S009C',
        'category': 'General', 'opening_balance': '0',
    }, follow_redirects=True)
    with app.app_context():
        row = ActivityEvent.query.filter_by(action='create:Client').one()
        assert row.request_id, 'activity rows must be linkable to their request'
        assert len(row.request_id) == 12


# ---------------------------------------------------------------------------
# S-016 — daily backup history is bounded
# ---------------------------------------------------------------------------

def test_backup_history_is_capped_at_180_rows(desk):
    app, client, _ = desk
    from app.services.daily_backup import _record
    from models import DailyDbBackupHistory, pk_model_now

    with app.app_context():
        now = pk_model_now()
        for _ in range(200):
            db.session.add(DailyDbBackupHistory(trigger_type='auto', status='success',
                                                started_at=now, finished_at=now))
        db.session.commit()
        assert DailyDbBackupHistory.query.count() == 200
        _record(None, now, {'path': '/x', 'name': 'x', 'size_bytes': 1},
                status='success', message='newest run', email_status='skipped')
        assert DailyDbBackupHistory.query.count() == 180
        newest = DailyDbBackupHistory.query.order_by(DailyDbBackupHistory.id.desc()).first()
        assert newest.message == 'newest run', 'the just-recorded run must survive the trim'


def test_business_create_still_writes_activity_row(desk):
    app, client, _ = desk
    with app.app_context():
        if not ClientCategory.query.filter_by(name='General').first():
            db.session.add(ClientCategory(name='General'))
            db.session.commit()
        ActivityEvent.query.delete()
        AuditLog.query.delete()
        db.session.commit()
    resp = client.post('/add_client', data={
        'name': 'POLICY TEST CLIENT', 'code': 'PTC1',
        'category': 'General', 'opening_balance': '0',
    }, follow_redirects=True)
    assert resp.status_code == 200
    with app.app_context():
        created = ActivityEvent.query.filter_by(category='create').all()
        assert any(e.entity_type == 'Client' for e in created), (
            'a new client must still produce its create audit row'
        )
        # The http.* mirror row must be gone: the activity row is the record.
        assert not AuditLog.query.filter(AuditLog.action.like('http.%')).all()
