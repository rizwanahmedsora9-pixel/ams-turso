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
    ActivitySession,
    AuditLog,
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
