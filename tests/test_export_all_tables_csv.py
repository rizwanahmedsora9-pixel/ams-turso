"""Export All Tables — list → select/select-all → one ZIP of per-table CSVs.

Pins the owner-requested workflow end to end:

* the page lists EVERY table of both databases (main + tracking) with
  live row counts;
* a POST downloads exactly one ``.zip`` holding one ``.csv`` per selected
  table (tracking tables under ``tracking/``) plus ``_manifest.csv``;
* empty selection and unknown/malicious table names are refused without
  touching data (user input never reaches SQL as an identifier).
"""
import csv
import io
import zipfile

import pytest

from app import create_app
from models import Client, TaskerTask, db


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DB_PATH', str(tmp_path / 'main.db'))
    monkeypatch.setenv('AMS_SCHEMA_VERSION', 'v44')
    monkeypatch.setenv('DB_HEALTH_SNAPSHOT_PATH', str(tmp_path / 'health.json'))
    monkeypatch.setenv('SECRET_KEY', 'csv-zip-tests')
    monkeypatch.setenv('DEFAULT_ADMIN_USER', 'CsvZipAdmin')
    monkeypatch.setenv('DEFAULT_ADMIN_PASSWORD', 'csv-zip-admin-pass-1')
    monkeypatch.delenv('TRACKING_DB_PATH', raising=False)
    app = create_app({
        'TESTING': True,
        'INSTANCE_PATH': tmp_path / 'instance',
        'ENABLE_BACKGROUND_WORKERS': False,
        'DAILY_BACKUP_SCHEDULER': False,
        'SESSION_COOKIE_SECURE': False,
    })
    assert not app.config.get('AMS_BOOTSTRAP_ERROR')
    client = app.test_client()
    assert client.post('/login', data={
        'username': 'CsvZipAdmin',
        'password': 'csv-zip-admin-pass-1',
    }).status_code == 302
    return app, client


def _csrf(client):
    with client.session_transaction() as sess:
        return sess.get('_csrf_token')


def _seed(app):
    with app.app_context():
        client_row = Client(code='C-ZIP', name='ZIP Test Client', phone='0300-1112223')
        task = TaskerTask(task_no='T-ZIP', client_name='ZIP Test Client', created_by='CsvZipAdmin')
        db.session.add_all([client_row, task])
        db.session.commit()


def test_page_lists_every_table_of_both_databases(desk):
    app, client = desk
    page = client.get('/import_export/export_all_tables')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    # The entry card on the Import/Export Center links here.
    center = client.get('/import_export/')
    assert 'export_all_tables' in center.get_data(as_text=True)
    # Every declared table of both binds is on the page.
    with app.app_context():
        expected = set()
        for metadata in db.metadatas.values():
            expected |= set(metadata.tables)
    assert expected, 'app metadata must declare tables'
    for name in expected:
        assert f'value="{name}"' in html, f'{name} missing from the table list'
    assert 'Select all' in html
    assert 'tracking' in html  # tracking-database tables are labelled


def test_zip_contains_one_csv_per_selected_table(desk):
    app, client = desk
    _seed(app)
    response = client.post('/import_export/export_all_tables', data={
        '_csrf_token': _csrf(client),
        'tables': ['client', 'settings', 'tasker_task'],
    })
    assert response.status_code == 200
    assert response.mimetype == 'application/zip'
    assert 'attachment' in response.headers.get('Content-Disposition', '')
    assert '.zip' in response.headers.get('Content-Disposition', '')

    zf = zipfile.ZipFile(io.BytesIO(response.data))
    names = set(zf.namelist())
    # Main-database tables at the root, tracking table in its own folder,
    # plus the manifest index.
    assert {'client.csv', 'settings.csv',
            'tracking/tasker_task.csv', '_manifest.csv'} <= names

    rows = list(csv.DictReader(
        io.TextIOWrapper(zf.open('client.csv'), encoding='utf-8-sig')))
    assert {'code', 'name', 'phone'} <= set(rows[0])
    assert any(r['code'] == 'C-ZIP' and r['name'] == 'ZIP Test Client' for r in rows)

    task_rows = list(csv.DictReader(
        io.TextIOWrapper(zf.open('tracking/tasker_task.csv'), encoding='utf-8-sig')))
    assert any(r['task_no'] == 'T-ZIP' for r in task_rows)

    manifest = list(csv.DictReader(
        io.TextIOWrapper(zf.open('_manifest.csv'), encoding='utf-8-sig')))
    by_table = {r['table']: r for r in manifest}
    assert by_table['client']['database'] == 'main'
    assert by_table['tasker_task']['database'] == 'tracking'
    assert int(by_table['client']['rows']) == 1


def test_empty_selection_is_refused(desk):
    app, client = desk
    response = client.post('/import_export/export_all_tables', data={
        '_csrf_token': _csrf(client),
    })
    assert response.status_code == 302
    assert response.location.endswith('/import_export/export_all_tables')
    assert 'at least one table' in client.get(
        '/import_export/export_all_tables').get_data(as_text=True)


def test_unknown_table_names_never_reach_sql(desk):
    app, client = desk
    _seed(app)
    response = client.post('/import_export/export_all_tables', data={
        '_csrf_token': _csrf(client),
        'tables': ['sqlite_master', 'client"; DROP TABLE client; --'],
    })
    assert response.status_code == 302  # refused with a flash, no ZIP
    assert 'refused' in client.get(
        '/import_export/export_all_tables').get_data(as_text=True)
    # Data intact.
    with app.app_context():
        assert Client.query.filter_by(code='C-ZIP').count() == 1
