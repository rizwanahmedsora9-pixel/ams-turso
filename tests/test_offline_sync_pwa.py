"""Offline sync, step 5: the installable app and the offline pages (server side) + the browser scripts' own tests.

What is checked here:

  * the six addresses (/sw.js, /manifest.json, /pwa/<file>, /offline, /offline/promise, /offline/outbox):
    what they answer, to whom, with which headers, and that nothing outside the whitelist can be read;
  * the two lines in templates/layout.html: the add-on's bits appear only when it is set up AND someone
    is signed in, the person's name can never break out of its attribute;
  * the pages are self-contained and every element the page script looks for really exists;
  * the browser scripts' own checks (tests/js/*.js, run with node; skipped when node is missing).

The same pages in a real browser: tests/test_offline_sync_browser.py.
"""
import json
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from blueprints.offline_sync.routes import pages

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "blueprints" / "offline_sync" / "static"
JS = REPO / "tests" / "js"
ENV_NAMES = ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "OFFLINE_SYNC_LOCAL_DB", "OFFLINE_SYNC_HTTP_TIMEOUT")
NOT_REAL_URL = "libsql://not-a-real-database.turso.io"  # nothing here ever connects: these pages never touch the database
NOT_REAL_TOKEN = "not-a-real-token-0123456789"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    from app import create_app
    from models import User, db

    tmp_path = tmp_path_factory.mktemp("offline_sync_pwa")
    patch = pytest.MonkeyPatch()
    try:
        for name in ENV_NAMES:
            patch.delenv(name, raising=False)
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-pwa-tests")
        patch.setenv("DEFAULT_ADMIN_USER", "PwaAdmin")
        patch.setenv("DEFAULT_ADMIN_PASSWORD", "pwa-admin-pass-1")
        flask_app = create_app(
            {
                "TESTING": True,
                "INSTANCE_PATH": tmp_path / "instance",
                "ENABLE_BACKGROUND_WORKERS": False,
                "DAILY_BACKUP_SCHEDULER": False,
                "SESSION_COOKIE_SECURE": False,
            }
        )
        assert not flask_app.config.get("AMS_BOOTSTRAP_ERROR")
        with flask_app.app_context():
            db.session.add(User(username="PwaClerk", password_hash=generate_password_hash("clerk-pass-1"), role="user", status="active"))
            db.session.commit()
        yield flask_app
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def dormant(monkeypatch):
    """Every test starts with the add-on NOT set up; the ones that need it call ``switch_on``."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", NOT_REAL_URL)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", NOT_REAL_TOKEN)


def signed_in(app, username="PwaAdmin", password="pwa-admin-pass-1"):
    web = app.test_client()
    assert web.post("/login", data={"username": username, "password": password}).status_code in (200, 302)
    return web


@pytest.fixture
def anonymous(app):
    return app.test_client()


@pytest.fixture
def admin(app):
    return signed_in(app)


def png_size(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


# ================================================ the add-on is NOT set up ====
def test_dormant_the_service_worker_url_answers_with_a_retire_script_and_nothing_else_exists(anonymous):
    response = anonymous.get("/sw.js")
    assert response.status_code == 200 and response.mimetype == "text/javascript"
    assert response.headers["Service-Worker-Allowed"] == "/" and response.headers["Cache-Control"] == "no-cache"
    body = response.get_data(as_text=True)
    assert "AMS_SW_CONFIG" not in body, "no offline pages are promised while the add-on is off"
    assert "unregister()" in body and 'startsWith("ams-shell-")' in body and "caches.delete" in body
    for url in ("/manifest.json", "/offline", "/offline/promise", "/offline/outbox", "/pwa/offline-queue.js", "/pwa/icons/icon-192.png"):
        assert anonymous.get(url).status_code == 404, url


def test_dormant_the_erp_pages_carry_nothing_of_the_add_on(admin):
    html = admin.get("/").get_data(as_text=True)
    assert "<html" in html
    for needle in ("manifest.json", "/pwa/", "pwa-boot", "offline-queue", "apple-touch-icon", "theme-color\" content=\"#1f4e78"):
        assert needle not in html, needle


def test_a_half_set_up_add_on_is_also_dormant(anonymous, monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", NOT_REAL_URL)  # no token
    assert anonymous.get("/offline").status_code == 404
    assert "AMS_SW_CONFIG" not in anonymous.get("/sw.js").get_data(as_text=True)


# ===================================================== the service worker ====
def test_the_service_worker_is_served_from_the_root_with_its_settings_on_the_first_line(anonymous, switch_on):
    response = anonymous.get("/sw.js")
    assert response.status_code == 200 and response.mimetype == "text/javascript"
    assert response.headers["Service-Worker-Allowed"] == "/" and response.headers["Cache-Control"] == "no-cache"
    text = response.get_data(as_text=True)
    first, rest = text.split("\n", 1)
    match = re.fullmatch(r"self\.AMS_SW_CONFIG = (\{.*\});", first)
    assert match, first[:100]
    config = json.loads(match.group(1))
    assert set(config) == {"build", "pages", "files", "fallback"}
    assert config["build"] == pages.build_id() and re.fullmatch(r"[0-9a-f]{12}", config["build"])
    assert config["pages"] == ["/offline", "/offline/promise", "/offline/outbox"] and config["fallback"] == "/offline"
    assert rest == (STATIC / "sw.js").read_text(encoding="utf-8"), "the worker itself is served unchanged"


def test_everything_the_service_worker_keeps_exists_and_can_really_be_fetched(anonymous, switch_on):
    config = json.loads(anonymous.get("/sw.js").get_data(as_text=True).split("\n", 1)[0].split(" = ", 1)[1].rstrip(";"))
    urls = config["pages"] + config["files"]
    assert len(urls) == len(set(urls)), "no address twice"
    assert "/manifest.json" in urls and "/offline" in urls
    for url in urls:
        response = anonymous.get(url)
        assert response.status_code == 200, f"{url} must answer 200 itself, not redirect (the worker refuses a redirected copy)"
        assert response.get_data() != b"", url
    # and the other way round: every file the pages ask for is in that list, or the offline pages would be missing something
    wanted = set()
    for name in ("offline", "promise", "outbox"):
        wanted |= set(re.findall(r'(?:src|href)="(/[^"#?]+)', (STATIC / "pages" / f"{name}.html").read_text(encoding="utf-8")))
    wanted -= {"/offline", "/offline/promise", "/offline/outbox"}  # links between the pages
    assert wanted <= set(urls), f"the offline pages use files that are not kept for offline use: {sorted(wanted - set(urls))}"


def test_the_build_id_follows_the_content_of_everything_the_worker_keeps(monkeypatch, tmp_path):
    original = pages.STATIC
    folder = tmp_path / "static"
    shutil.copytree(original, folder)
    monkeypatch.setattr(pages, "STATIC", folder)
    first = pages.build_id.__wrapped__()
    assert first == pages.build_id.__wrapped__(), "the same files give the same id"
    for name in ("offline-pages.js", "pages/promise.html", "offline.css", "manifest.json", "sw.js", "icons/icon-192.png"):
        target = folder / name
        saved = target.read_bytes()
        target.write_bytes(saved + b"\n ")
        assert pages.build_id.__wrapped__() != first, f"changing {name} must give a new build id, or browsers would keep the old copy"
        target.write_bytes(saved)
    assert pages.build_id.__wrapped__() == first


# ================================================================ manifest ====
def test_the_manifest_makes_the_app_installable_and_its_icons_are_real(anonymous, switch_on):
    response = anonymous.get("/manifest.json")
    assert response.status_code == 200 and response.mimetype == "application/manifest+json"
    manifest = response.get_json(force=True)
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/" and manifest["scope"] == "/"
    assert manifest["name"] and manifest["short_name"] and len(manifest["short_name"]) <= 12
    sizes = {}
    for icon in manifest["icons"]:
        image = anonymous.get(icon["src"])
        assert image.status_code == 200 and image.mimetype == "image/png", icon["src"]
        width, height = png_size(image.get_data())
        assert f"{width}x{height}" == icon["sizes"], icon["src"]
        sizes.setdefault(icon["purpose"], set()).add(width)
    assert 192 in sizes["any"] and 512 in sizes["any"], "Chrome wants a 192 and a 512 icon"
    assert 512 in sizes["maskable"]
    for shortcut in manifest.get("shortcuts", []):
        assert anonymous.get(shortcut["url"]).status_code == 200, shortcut["url"]
    # the same colour in the manifest and in the page header, so the title bar matches
    head = (REPO / "blueprints" / "offline_sync" / "templates" / "offline_sync" / "head.html").read_text(encoding="utf-8")
    assert f'content="{manifest["theme_color"]}"' in head


def test_the_apple_touch_icon_is_a_square_png_without_see_through_corners(anonymous, switch_on):
    data = anonymous.get("/pwa/icons/apple-touch-icon.png").get_data()
    assert png_size(data) == (180, 180)
    # colour type 6 = RGBA; an iPhone fills transparent corners with black, so the corner pixel must be opaque
    import zlib

    assert data[25] == 6
    idat = b""
    pos = 8
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        if kind == b"IDAT":
            idat += data[pos + 8 : pos + 8 + length]
        pos += 12 + length
    raw = zlib.decompress(idat)
    assert raw[0] == 0 and raw[4] == 255, "the top-left pixel's alpha is 255 (fully opaque)"


# ======================================================== the offline pages ====
def test_the_offline_pages_need_no_login_and_are_the_same_for_everyone(anonymous, admin, switch_on):
    for url, marker in (("/offline", 'data-page="hub"'), ("/offline/promise", 'data-page="promise"'), ("/offline/outbox", 'data-page="outbox"')):
        first = anonymous.get(url)
        assert first.status_code == 200 and first.mimetype == "text/html" and first.headers["Cache-Control"] == "no-cache", url
        html = first.get_data(as_text=True)
        assert marker in html
        assert html == admin.get(url).get_data(as_text=True), "no per-person content: the pages are safe to keep"
        for private in ("csrf", "PwaAdmin", "PwaClerk", "session", "password"):
            assert private.lower() not in html.lower(), f"{url} mentions {private}"


def test_the_offline_pages_are_self_contained_no_other_site_and_no_inline_script(switch_on, anonymous):
    for name in ("offline", "promise", "outbox"):
        html = (STATIC / "pages" / f"{name}.html").read_text(encoding="utf-8")
        assert not re.search(r"https?://", html), f"{name}.html must not depend on another site"
        assert "<script>" not in html and not re.search(r"\son[a-z]+=", html), f"{name}.html has inline script"
    assert not re.search(r"https?://|@import|url\(", (STATIC / "offline.css").read_text(encoding="utf-8")), "the style sheet must not load anything else"


def test_every_element_the_page_script_looks_for_exists_on_its_page():
    script = (STATIC / "offline-pages.js").read_text(encoding="utf-8")
    html = {name: (STATIC / "pages" / f"{name}.html").read_text(encoding="utf-8") for name in ("offline", "promise", "outbox")}
    ids = {name: set(re.findall(r'id="([^"]+)"', text)) for name, text in html.items()}
    # the script's three screens, cut at their function headers
    parts = {
        "offline": script.split("function hubPage()")[1].split("function promisePage()")[0],
        "promise": script.split("function promisePage()")[1].split("function outboxPage()")[0],
        "outbox": script.split("function outboxPage()")[1],
    }
    for name, source in parts.items():
        used = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', source))
        if name == "promise":
            used |= {f"{prefix}-{field}" for prefix in ("f", "e") for field in ("party_name", "party_type", "amount", "due_at", "note")} - {"f-note_", "e-"}
        missing = used - ids[name]
        assert not missing, f"offline-pages.js looks for {sorted(missing)} on the {name} page, which does not have them"
        assert used, name
    for name, text in html.items():
        assert f'<body data-page="{"hub" if name == "offline" else name}">' in text.replace("\n", ""), name


def test_the_error_lines_and_notices_start_hidden_so_an_empty_box_is_never_on_the_page():
    promise = (STATIC / "pages" / "promise.html").read_text(encoding="utf-8")
    for field in ("party_name", "party_type", "amount", "due_at", "note"):
        assert re.search(rf'<p class="err" id="e-{field}"[^>]*\bhidden\b', promise), field
    for name, ids in (("offline", ("hub-reason", "hub-count", "hub-retry", "hub-install", "hub-ios")), ("promise", ("form-blocked", "form-done", "form-more")), ("outbox", ("ob-count", "ob-empty", "ob-no-results", "ob-clear"))):
        text = (STATIC / "pages" / f"{name}.html").read_text(encoding="utf-8")
        for element in ids:
            assert re.search(rf'id="{element}"[^>]*\bhidden\b', text), f"{element} must start hidden"


def test_the_hidden_flag_always_wins_over_any_display_rule():
    """Found in the real-browser run: a rule like '.btn {display: inline-block}' quietly showed buttons the script had hidden."""
    css = (STATIC / "offline.css").read_text(encoding="utf-8")
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important", css)
    boot = (STATIC / "pwa-boot.js").read_text(encoding="utf-8")
    assert "#ams-sync-badge [hidden]{display:none!important}" in boot, "the badge lives on pages whose own CSS we do not control"


# ===================================================================== /pwa ====
def test_only_the_listed_files_can_be_fetched_and_no_path_can_climb_out(anonymous, switch_on):
    for name in pages.FILES:
        assert anonymous.get(f"/pwa/{name}").status_code == 200, name
    everything = [str(p.relative_to(STATIC)).replace(os.sep, "/") for p in STATIC.rglob("*") if p.is_file()]
    assert {"sw.js", "manifest.json", "pages/offline.html"} <= set(everything)
    for name in everything:
        if name not in pages.FILES:
            assert anonymous.get(f"/pwa/{name}").status_code == 404, f"{name} is not on the list but can be fetched"
    for bad in ("../__init__.py", "..%2f__init__.py", "%2e%2e/%2e%2e/app/__init__.py", "icons/", "icons", "offline-queue.js/", "OFFLINE-QUEUE.JS", "offline-queue.js%00.png", "/etc/passwd", "icons/../sw.js", "pages/offline.html", "sw.js", "manifest.json"):
        # (Flask may first merge a double slash with a redirect; what counts is where the request ends up)
        final = anonymous.get(f"/pwa/{bad}", follow_redirects=True)
        assert final.status_code == 404, f"/pwa/{bad} ended with {final.status_code}"
        assert b"root:" not in final.get_data() and b"def create_app" not in final.get_data(), bad


def test_file_types_and_caching(anonymous, switch_on):
    build = pages.build_id()
    for name, mimetype in (("offline-queue.js", "text/javascript"), ("offline.css", "text/css"), ("icons/icon-192.png", "image/png")):
        plain = anonymous.get(f"/pwa/{name}")
        assert plain.mimetype == mimetype and plain.headers["Cache-Control"] == "no-cache", name
        versioned = anonymous.get(f"/pwa/{name}?v={build}")
        assert versioned.headers["Cache-Control"] == "public, max-age=31536000, immutable", "this exact address never changes content"
        stale = anonymous.get(f"/pwa/{name}?v=someoldbuild0")
        assert stale.headers["Cache-Control"] == "no-cache", "a wrong version is never kept for a year"
    first = anonymous.get("/pwa/offline-queue.js")
    again = anonymous.get("/pwa/offline-queue.js", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304, "a browser that has the file is not sent it again"


def test_the_manifest_is_kept_for_an_hour_not_a_year(anonymous, switch_on):
    assert anonymous.get("/manifest.json").headers["Cache-Control"] == "public, max-age=3600"


# =========================================================== the layout bits ====
def test_set_up_and_signed_in_every_erp_page_gets_the_manifest_the_icon_and_the_two_scripts(admin, switch_on, app):
    html = admin.get("/").get_data(as_text=True)
    head, body = html.split("</head>", 1)
    assert '<link rel="manifest" href="/manifest.json">' in head
    assert '<meta name="theme-color" content="#1f4e78">' in head
    assert '<link rel="apple-touch-icon" href="/pwa/icons/apple-touch-icon.png">' in head
    build = pages.build_id()
    queue = body.index(f'<script src="/pwa/offline-queue.js?v={build}"></script>')
    boot = body.index(f'<script src="/pwa/pwa-boot.js?v={build}" data-ams-boot')
    assert queue < boot, "the queue has to take the browser's own fetch before the layout replaces it"
    assert body.rindex("</body>") > boot > body.index("<script") and "defer" not in body[queue:boot + 300] and "async" not in body[queue:boot + 300]
    from models import User

    with app.app_context():
        me = User.query.filter_by(username="PwaAdmin").first()
        expected = f'data-user-id="{me.id}" data-user-name="PwaAdmin" data-user-role="{me.role}"'
    assert expected in body
    # the layout's own fetch patch is written BEFORE our scripts in the page, but only runs at DOMContentLoaded,
    # after plain scripts: so the queue has taken the native fetch by then.  Pin both facts.
    assert html.index("window.fetch = function") < queue
    assert "DOMContentLoaded" in html[html.rindex("document.addEventListener", 0, html.index("window.fetch = function")) :][:80]


def test_the_layout_bits_do_not_show_for_nobody(app, switch_on):
    from flask import render_template
    from flask_login import AnonymousUserMixin

    with app.test_request_context("/"):
        from flask import g

        class Nobody(AnonymousUserMixin):
            pass

        for template in ("offline_sync/head.html", "offline_sync/boot.html"):
            assert render_template(template, current_user=Nobody(), offline_sync_pwa=True, offline_sync_build="x").strip() == ""


def test_a_hostile_name_can_never_break_out_of_its_attribute(app, switch_on):
    from flask import render_template

    class Someone:
        is_authenticated = True
        id = 7
        username = 'x" onload="alert(1)"><script>alert(2)</script>'
        role = "admin"

    with app.test_request_context("/"):
        html = render_template("offline_sync/boot.html", current_user=Someone(), offline_sync_pwa=True, offline_sync_build="abc")
    assert "<script>alert" not in html and 'onload="alert' not in html
    assert "&#34;" in html and "&lt;script&gt;" in html
    assert html.count("<script") == 2, "still exactly the two scripts"


def test_nothing_is_added_for_a_signed_out_visitor_of_the_login_page(anonymous, switch_on):
    html = anonymous.get("/login").get_data(as_text=True)
    assert "pwa-boot" not in html and "manifest.json" not in html


# ============================================================ the URL table ====
def test_the_addons_addresses_are_its_own_and_nothing_else_answers_them(app):
    wanted = {"/sw.js", "/manifest.json", "/offline", "/offline/promise", "/offline/outbox", "/pwa/<path:name>", "/api/sync", "/api/sync/hello"}
    for rule in app.url_map.iter_rules():
        if str(rule) in wanted:
            assert rule.endpoint.startswith("offline_sync."), f"{rule} is also claimed by {rule.endpoint}"
    found = {str(rule) for rule in app.url_map.iter_rules() if rule.endpoint.startswith("offline_sync.")}
    assert found == wanted, found ^ wanted
    assert all(set(rule.methods) - {"HEAD", "OPTIONS"} <= ({"GET"} if "api" not in str(rule) else {"GET", "POST"}) for rule in app.url_map.iter_rules() if rule.endpoint.startswith("offline_sync.")), "the page addresses take GET only"


# =================================================== the browser scripts ====
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run_node(script, **env):
    done = subprocess.run(["node", str(JS / script)], capture_output=True, text=True, timeout=180, env={**os.environ, **env}, cwd=REPO)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


@needs_node
@pytest.mark.parametrize("script", ["offline_queue_engine.js", "offline_kinds.js", "offline_sw.js"])
def test_browser_script_checks(script):
    code, output = run_node(script)
    assert code == 0, output
    assert re.search(r"(\d+)/\1 checks passed", output), output


@needs_node
def test_the_service_worker_checks_also_pass_against_the_text_the_erp_really_serves(anonymous, switch_on, tmp_path):
    served = tmp_path / "served-sw.js"
    served.write_bytes(anonymous.get("/sw.js").get_data())
    code, output = run_node("offline_sw.js", AMS_SW_SOURCE=str(served))
    assert code == 0, output
    assert "against the text the ERP serves" in output
