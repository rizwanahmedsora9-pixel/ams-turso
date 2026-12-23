"""Offline add-on, step 5: the whole offline story in a REAL browser.

A headless Chromium opens the real ERP (real login, real form tokens, real permissions), with a fake
Turso behind it.  The browser loses its signal, a payment promise is typed and kept on the device, the
signal returns, the promise is sent by itself, the device copy disappears, and the ERP has exactly one
promise - even when the server's answer is lost on the way.  The script that drives the browser is
tests/js/offline_browser_e2e.js; this file builds the world around it:

    browser -> ToggleProxy (can be switched off: "no signal") -> the ERP (werkzeug) -> FakeTurso

It needs a Chrome/Chromium and the node package ``puppeteer-core``, so it is SKIPPED unless
AMS_TEST_CHROME points at a browser program (and, if puppeteer-core is not installed next to the
repository, AMS_TEST_NODE_MODULES at the folder that holds it).  Example, on a machine with Chrome:

    npm install puppeteer-core
    AMS_TEST_CHROME=/usr/bin/google-chrome pytest tests/test_offline_sync_browser.py
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
from werkzeug.serving import make_server

from offline_sync_fake_turso import FakeTurso
from offline_sync_toggle_proxy import ToggleProxy, backend_handler

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "tests" / "js" / "offline_browser_e2e.js"
USER = "BrowserAdmin"
PASSWORD = "browser-admin-pass-1"
TOKEN = "fake-turso-token-for-browser-tests-0123456789"
ENV_NAMES = ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "OFFLINE_SYNC_LOCAL_DB", "OFFLINE_SYNC_HTTP_TIMEOUT")


def _node_env():
    env = os.environ.copy()
    modules = os.environ.get("AMS_TEST_NODE_MODULES")
    if modules:
        env["NODE_PATH"] = modules + os.pathsep + env.get("NODE_PATH", "")
    env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
    return env


def _why_not():
    chrome = os.environ.get("AMS_TEST_CHROME")
    if not chrome:
        return "AMS_TEST_CHROME is not set (path to a Chrome/Chromium program)"
    if not Path(chrome).exists():
        return f"AMS_TEST_CHROME points at {chrome}, which does not exist"
    node = shutil.which("node")
    if not node:
        return "node is not installed"
    probe = subprocess.run([node, "-e", "require.resolve('puppeteer-core')"], cwd=REPO, capture_output=True, text=True, env=_node_env())
    if probe.returncode != 0:
        return "puppeteer-core is not installed (npm install puppeteer-core, or set AMS_TEST_NODE_MODULES)"
    return None


pytestmark = pytest.mark.skipif(_why_not() is not None, reason=_why_not() or "")


class Live:
    """Everything the browser meets, running on this machine."""


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    from app import create_app
    from models import PaymentPromise, db  # noqa: F401  (db: the ERP's tables must exist before the first request)

    tmp_path = tmp_path_factory.mktemp("offline_sync_browser")
    patch = pytest.MonkeyPatch()
    fake = backend = proxy = control = None
    try:
        for name in ENV_NAMES:
            patch.delenv(name, raising=False)
        patch.setenv("NO_PROXY", "127.0.0.1,localhost")
        patch.setenv("no_proxy", "127.0.0.1,localhost")
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-browser-tests")
        patch.setenv("DEFAULT_ADMIN_USER", USER)
        patch.setenv("DEFAULT_ADMIN_PASSWORD", PASSWORD)
        flask_app = create_app(
            {
                "TESTING": True,
                "AMS_CSRF_ALWAYS": True,  # the real form-token check, exactly as in production
                "INSTANCE_PATH": tmp_path / "instance",
                "ENABLE_BACKGROUND_WORKERS": False,
                "DAILY_BACKUP_SCHEDULER": False,
                "SESSION_COOKIE_SECURE": False,
            }
        )
        assert not flask_app.config.get("AMS_BOOTSTRAP_ERROR")

        fake = FakeTurso(tmp_path / "turso.db", token=TOKEN)
        fake.start()
        patch.setenv("TURSO_DATABASE_URL", fake.url)
        patch.setenv("TURSO_AUTH_TOKEN", TOKEN)

        backend = make_server("127.0.0.1", 0, flask_app, threaded=True, request_handler=backend_handler())
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        proxy = ToggleProxy(backend.server_port)

        world = Live()
        world.app, world.fake, world.proxy = flask_app, fake, proxy

        def snapshot():
            inbox = []
            with closing(fake.db()) as con:
                try:
                    rows = con.execute("SELECT client_uuid, status, posted_ref, created_by, payload FROM sync_inbox ORDER BY id").fetchall()
                except sqlite3.OperationalError:  # nothing was ever sent: the table is not even there yet
                    rows = []
            for uuid, status, ref, created_by, payload in rows:
                inbox.append({"client_uuid": uuid, "status": status, "posted_ref": ref, "created_by": created_by, "payload": json.loads(payload)})
            promises = []
            with flask_app.app_context():
                for row in PaymentPromise.query.order_by(PaymentPromise.id).all():
                    promises.append(
                        {
                            "id": row.id,
                            "party_name": row.party_name,
                            "party_type": row.party_type,
                            "amount": str(row.amount),
                            "due_at": row.due_at.isoformat(),
                            "note": row.note,
                            "created_by": row.created_by,
                            "created_events": sum(1 for event in row.events if event.action == "CREATED"),
                        }
                    )
            return {"inbox": inbox, "promises": promises, "requests": list(proxy.requests_seen), "dropped": list(proxy.dropped)}

        world.snapshot = snapshot

        class Control(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/down":
                    proxy.down()
                elif path == "/up":
                    proxy.up()
                elif path == "/drop-next-answer":
                    proxy.drop_next_answer("POST /api/sync")
                elif path == "/turso-fail-next":
                    fake.queue_response(502, b"Bad gateway", content_type="text/plain")
                elif path != "/state":
                    self.send_error(404)
                    return
                body = json.dumps(snapshot()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        control = ThreadingHTTPServer(("127.0.0.1", 0), Control)
        threading.Thread(target=control.serve_forever, daemon=True).start()
        world.control_url = f"http://127.0.0.1:{control.server_port}"
        yield world
    finally:
        for server in (control, backend):
            if server is not None:
                server.shutdown()
                server.server_close()
        if proxy is not None:
            proxy.stop()
        if fake is not None:
            fake.stop()
        patch.undo()


def test_the_whole_offline_story_works_in_a_real_browser(live, tmp_path):
    env = _node_env()
    env.update(
        E2E_BASE=live.proxy.url,
        E2E_CONTROL=live.control_url,
        E2E_CHROME=os.environ["AMS_TEST_CHROME"],
        E2E_USER=USER,
        E2E_PASS=PASSWORD,
    )
    shots = os.environ.get("AMS_TEST_SCREENSHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        env["E2E_SHOTS"] = shots
    result = subprocess.run(["node", str(SCRIPT)], cwd=REPO, capture_output=True, text=True, timeout=420, env=env)
    output = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, output
    counted = re.search(r"(\d+)/\1 checks passed", output)
    assert counted and int(counted.group(1)) >= 24, output

    # The server's own books, checked again here - not taking the browser script's word for it.
    state = live.snapshot()
    uuids = [row["client_uuid"] for row in state["inbox"]]
    assert len(uuids) == len(set(uuids)) == 5, "one inbox row per entry, never two"
    assert all(row["status"] == "posted" and row["posted_ref"].startswith("PP-") for row in state["inbox"])
    assert len(state["promises"]) == 5
    assert {p["party_name"] for p in state["promises"]} == {
        "Falcon Traders", "Indus Steel", "Lost Answer Ltd", "Second Chance Co", "Opened Page Co"
    }
    assert all(p["created_events"] == 1 and p["created_by"] == USER for p in state["promises"])
    assert state["dropped"] == ["POST /api/sync"], "the lost answer really happened"
    sends = [r for r in state["requests"] if r == "POST /api/sync"]
    assert len(sends) >= 5, "the lost entry and the entry met by the failing sync service were each sent twice"
    # no secret ever left the server
    assert TOKEN not in output
