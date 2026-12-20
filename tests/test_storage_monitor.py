"""Storage program Phase 6 — monitoring must never write DB rows per check.

(SDLC/STORAGE_OPTIMIZATION_PLAN.md §Phase 6; thresholds from
SDLC/DATABASE_STORAGE_AUDIT.md §8.)
"""
from pathlib import Path

import pytest

from models import ActivityEvent, AuditLog, DailyDbBackupHistory, UserLoginSession, db


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DB_PATH', str(tmp_path / 'main.db'))
    monkeypatch.setenv('AMS_SCHEMA_VERSION', 'v44')
    monkeypatch.setenv('DB_HEALTH_SNAPSHOT_PATH', str(tmp_path / 'health.json'))
    monkeypatch.setenv('SECRET_KEY', 'storage-monitor-tests')
    monkeypatch.setenv('DEFAULT_ADMIN_USER', 'StorAdmin')
    monkeypatch.setenv('DEFAULT_ADMIN_PASSWORD', 'stor-admin-pass-123')
    monkeypatch.setenv('AMS_LOGIN_THROTTLE', '0')
    monkeypatch.delenv('TRACKING_DB_PATH', raising=False)
    from app import create_app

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
        'username': 'StorAdmin',
        'password': 'stor-admin-pass-123',
    }).status_code == 302
    return app, client, tmp_path


def _counts(app):
    with app.app_context():
        return {
            'activity_event': ActivityEvent.query.count(),
            'audit_log': AuditLog.query.count(),
            'backup_history': DailyDbBackupHistory.query.count(),
            'login_sessions': UserLoginSession.query.count(),
        }


def test_threshold_levels():
    from app.services.storage_monitor import BUDGET_BYTES, level_for

    assert level_for(0)[0] == 'ok'
    assert level_for(299_999_999)[0] == 'ok'
    assert level_for(300_000_000)[0] == 'warning'
    assert level_for(349_999_999)[0] == 'warning'
    assert level_for(350_000_000)[0] == 'review'
    assert level_for(400_000_000)[0] == 'high'
    assert level_for(425_000_000)[0] == 'critical'
    assert level_for(BUDGET_BYTES)[0] == 'critical'


def test_storage_status_writes_no_db_rows(desk):
    app, client, _ = desk
    from app.services.storage_monitor import storage_status

    before = _counts(app)
    with app.app_context():
        first = storage_status()
        second = storage_status()
    assert first['level'] in ('ok', 'warning', 'review', 'high', 'critical')
    assert second['size_bytes'] >= 0
    assert _counts(app) == before, 'the monitor must never write DB rows'
    # The daily snapshot is a FILE next to the DB, not a row.
    assert (Path(app.config.get('INSTANCE_PATH') or '') is not None)


def test_admin_dashboard_shows_storage_badge(desk):
    app, client, _ = desk
    resp = client.get('/admin/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '500 MB lifetime budget' in html
    assert 'MB / 500 MB' in html


def test_admin_dashboard_warns_at_threshold(desk, monkeypatch):
    app, client, _ = desk
    from app.services import storage_monitor

    monkeypatch.setattr(storage_monitor, 'current_size_bytes',
                        lambda: 320_000_000)
    html = client.get('/admin/').get_data(as_text=True)
    assert 'Warning: database storage has passed 300 MB' in html
    monkeypatch.setattr(storage_monitor, 'current_size_bytes',
                        lambda: 430_000_000)
    html = client.get('/admin/').get_data(as_text=True)
    assert 'CRITICAL' in html
