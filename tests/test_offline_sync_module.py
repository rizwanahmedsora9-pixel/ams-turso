"""Offline sync, step 3: the add-on plugs into the real ERP and stays quiet.

The module loader only LOGS a failed import, so without these tests a typo in
the add-on would silently mean "no add-on".  Also pinned here: with nothing
configured the add-on is dormant (no network, its routes answer "not set up yet",
no effect on the rest of the ERP), and merely importing it never needs the network,
the ``requests`` package or any part of the ERP.
"""
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from flask import Flask

import blueprints.offline_sync as addon
from blueprints.offline_sync import db
from utils.module_loader import get_modules_info, load_modules

REPO = Path(__file__).resolve().parent.parent
ENV_NAMES = ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "OFFLINE_SYNC_LOCAL_DB", "OFFLINE_SYNC_HTTP_TIMEOUT")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


# ------------------------------------------------------- what we declare ----
def test_module_declaration_matches_what_the_design_relies_on():
    cfg = addon.MODULE_CONFIG
    assert cfg["enabled"] is True
    # The key must be PRESENT and empty: if it were missing the loader would mount
    # everything under /offline_sync and /api/sync and /sw.js would not exist.
    assert "url_prefix" in cfg and cfg["url_prefix"] == ""
    assert addon.bp.name == "offline_sync"  # never "api": see the comment in __init__.py


def test_the_loader_mounts_an_empty_prefix_blueprint_at_the_site_root(tmp_path, monkeypatch):
    """Design assumption (step 2): ``url_prefix=''`` means '/api/sync' is really '/api/sync'."""
    package = tmp_path / "probe_blueprints_a"
    (package / "root_probe").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "root_probe" / "__init__.py").write_text(
        textwrap.dedent(
            '''
            from flask import Blueprint
            MODULE_CONFIG = {"url_prefix": "", "enabled": True}
            bp = Blueprint("root_probe", __name__)

            @bp.route("/api/probe")
            def hello():
                return "hello"
            '''
        )
    )
    app = Flask(__name__)
    try:
        load_modules(app, str(package))
        assert app.test_client().get("/api/probe").data == b"hello"
        assert {rule.rule for rule in app.url_map.iter_rules()} >= {"/api/probe"}
    finally:
        for name in [n for n in sys.modules if n.startswith("probe_blueprints_a")]:
            del sys.modules[name]
        sys.path[:] = [p for p in sys.path if p != str(tmp_path)]


def test_the_blueprint_closes_the_requests_database_client_even_when_the_view_crashes(monkeypatch, tmp_path):
    monkeypatch.setenv("OFFLINE_SYNC_LOCAL_DB", str(tmp_path / "t.db"))
    app = Flask(__name__)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.register_blueprint(addon.bp, url_prefix=addon.MODULE_CONFIG["url_prefix"])
    handed_out = []

    @app.route("/fine")
    def fine():
        handed_out.append(db.get_client())
        return "ok"

    @app.route("/crash")
    def crash():
        handed_out.append(db.get_client())
        raise RuntimeError("view crashed")

    web = app.test_client()
    assert web.get("/fine").status_code == 200
    assert web.get("/crash").status_code == 500
    assert len(handed_out) == 2 and all(client.closed for client in handed_out)


# ------------------------------------------------------- import is safe ----
def test_importing_the_add_on_needs_no_network_not_requests_and_none_of_the_erp():
    """tools/turso_check.py imports the add-on on a PythonAnywhere console that has only Flask and requests."""
    code = textwrap.dedent(
        """
        import socket, sys

        def refuse(*args, **kwargs):
            raise AssertionError("network used while importing")

        socket.socket.connect = refuse
        socket.getaddrinfo = refuse
        for name in ("requests", "flask_login", "flask_sqlalchemy", "sqlalchemy", "models", "app"):
            sys.modules[name] = None   # make 'import <name>' fail, as if it were not installed
        import blueprints.offline_sync as addon
        from blueprints.offline_sync import config, db, local_db, schema, inbox, posting
        from blueprints.offline_sync.handlers import HANDLERS
        assert addon.bp.name == "offline_sync" and list(HANDLERS) == ["payment_promise"]
        print("import-ok")
        """
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "import-ok" in done.stdout


def test_requests_is_declared_as_a_dependency_so_a_fresh_install_has_it():
    for name in ("requirements.txt", "requirements-lock.txt"):
        lines = [ln.strip().lower() for ln in (REPO / name).read_text().splitlines()]
        assert any(ln.startswith("requests") for ln in lines), f"{name} must list requests"


# ------------------------------------------- inside the real ERP ----
@pytest.fixture(scope="module")
def erp(tmp_path_factory):
    """The real ERP app, built with NO Turso settings, and with the network blocked while it boots."""
    from app import create_app

    tmp_path = tmp_path_factory.mktemp("offline_sync_erp")
    patch = pytest.MonkeyPatch()
    try:
        for name in ENV_NAMES:
            patch.delenv(name, raising=False)
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-module-tests")
        patch.setenv("DEFAULT_ADMIN_USER", "SyncAdmin")
        patch.setenv("DEFAULT_ADMIN_PASSWORD", "sync-admin-pass-1")

        def no_network(*args, **kwargs):
            raise AssertionError("something tried to use the network while the add-on is not configured")

        patch.setattr(socket.socket, "connect", no_network)
        patch.setattr(socket, "getaddrinfo", no_network)
        app = create_app(
            {
                "TESTING": True,
                "INSTANCE_PATH": tmp_path / "instance",
                "ENABLE_BACKGROUND_WORKERS": False,
                "DAILY_BACKUP_SCHEDULER": False,
                "SESSION_COOKIE_SECURE": False,
            }
        )
        assert not app.config.get("AMS_BOOTSTRAP_ERROR")
        yield app
    finally:
        patch.undo()


def test_the_erp_registers_the_add_on_through_the_module_loader(erp):
    assert "offline_sync" in erp.blueprints
    assert erp.blueprints["offline_sync"] is addon.bp


def test_the_add_on_is_listed_in_the_admin_module_list(erp):
    assert ("offline_sync", ["offline_sync"]) in get_modules_info("blueprints")


def test_the_add_on_is_off_until_configured_and_the_erp_serves_pages_without_the_network(erp):
    from blueprints.offline_sync.config import load_settings

    assert load_settings().mode == "off"
    web = erp.test_client()
    # No exception, and the guard in the fixture would have failed the test on any socket use.
    assert web.get("/login").status_code == 200


def test_the_sync_routes_are_mounted_at_the_site_root(erp):
    rules = {rule.rule: rule.endpoint for rule in erp.url_map.iter_rules()}
    assert rules["/api/sync"] == "offline_sync.offline_sync_receive"
    assert rules["/api/sync/hello"] == "offline_sync.offline_sync_hello"


def test_without_settings_the_sync_route_says_not_set_up_and_never_uses_the_network(erp):
    web = erp.test_client()
    assert web.post("/login", data={"username": "SyncAdmin", "password": "sync-admin-pass-1"}).status_code in (200, 302)
    hello = web.get("/api/sync/hello").get_json()
    assert hello["ok"] is True and hello["sync_enabled"] is False
    response = web.post("/api/sync", json={"records": []})  # the fixture would fail the test on any socket use
    assert response.status_code == 503 and response.get_json()["code"] == "sync_not_configured"
