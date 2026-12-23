"""The pages and files that make the ERP installable and usable with no signal (build step 5).

    GET /sw.js            the service worker.  It must be served from the site root to cover every page.
    GET /manifest.json    "install this app": name, colours, icons.
    GET /pwa/<file>       the few scripts, the style sheet and the icons the offline pages need.
    GET /offline          what a person sees when a page cannot be reached (the "hub").
    GET /offline/promise  the offline form for a payment promise.
    GET /offline/outbox   the waiting list, and the answers the server gave.

Nothing served here holds anyone's data.  The pages are the same for every visitor, need no
login, never touch the database and carry no form token, so the browser may keep a copy for
use without signal.  Who the person is, and what is waiting to be sent, lives only in the
browser's own storage on that device (see static/offline-queue.js).

Dormant like the rest of the add-on: with no Turso settings, ``/sw.js`` is a "retire yourself"
script that removes the service worker and its copies from any browser that still has them,
every other address here answers 404, and ``templates/layout.html`` does not load the offline
scripts at all.  (Entries already waiting in a browser are never touched by that: they stay
until the add-on is set up again.)
"""
from __future__ import annotations

import functools
import hashlib
import json
from pathlib import Path

from flask import Response, abort, request, send_from_directory

from .. import bp
from ..config import ConfigError, load_settings

STATIC = Path(__file__).resolve().parent.parent / "static"

# URL -> the HTML file that is served there.
PAGES = {
    "/offline": "pages/offline.html",
    "/offline/promise": "pages/promise.html",
    "/offline/outbox": "pages/outbox.html",
}

# Served under /pwa/<name>.  Only names listed here can ever be fetched (no other file of
# static/ is reachable, and no path can climb out of the folder).
FILES = (
    "offline-queue.js",
    "offline-kinds.js",
    "pwa-boot.js",
    "offline-pages.js",
    "offline.css",
    "icons/icon-192.png",
    "icons/icon-512.png",
    "icons/icon-maskable-512.png",
    "icons/apple-touch-icon.png",
)

MANIFEST_URL = "/manifest.json"
FALLBACK_URL = "/offline"
_TYPES = {".js": "text/javascript", ".css": "text/css", ".png": "image/png"}


def file_url(name: str) -> str:
    return f"/pwa/{name}"


def shell_urls() -> list:
    """Every address the service worker keeps a copy of (the "shell")."""
    return [*PAGES, *(file_url(name) for name in FILES), MANIFEST_URL]


@functools.lru_cache(maxsize=1)
def build_id() -> str:
    """A short fingerprint of everything the service worker keeps.

    It changes whenever any of those files (or the list itself) changes, so browsers notice
    a new version of /sw.js, fetch the new files and throw the old copies away.  Worked out
    once per server process: the files only change when a new version is uploaded, and that
    restarts the process (Reload on PythonAnywhere's Web tab).
    """
    digest = hashlib.sha256()
    names = sorted({"sw.js", "manifest.json", *PAGES.values(), *FILES})
    for name in names:
        digest.update(name.encode("utf-8") + b"\0" + (STATIC / name).read_bytes() + b"\0")
    digest.update(json.dumps(shell_urls()).encode("utf-8"))
    return digest.hexdigest()[:12]


def _enabled() -> bool:
    try:
        return load_settings().enabled
    except ConfigError:
        return False


def _require_enabled() -> None:
    if not _enabled():
        abort(404)


def _no_cache(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-cache"
    return response


def _keep_for_a_year(response: Response) -> Response:
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


# One short script that makes a browser forget this add-on completely.
RETIRE_SCRIPT = """\
// The offline add-on is switched off on this server: remove it from this browser.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(names.filter((n) => n.startsWith("ams-shell-")).map((n) => caches.delete(n))))
      .then(() => self.registration.unregister())
  );
});
"""


@bp.route("/sw.js", methods=["GET"])
def offline_service_worker():
    if not _enabled():
        body = RETIRE_SCRIPT
    else:
        config = {"build": build_id(), "pages": list(PAGES), "files": shell_urls()[len(PAGES):], "fallback": FALLBACK_URL}
        body = "self.AMS_SW_CONFIG = " + json.dumps(config) + ";\n" + (STATIC / "sw.js").read_text(encoding="utf-8")
    response = Response(body, mimetype="text/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    return _no_cache(response)


@bp.route(MANIFEST_URL, methods=["GET"])
def offline_manifest():
    _require_enabled()
    response = Response((STATIC / "manifest.json").read_bytes(), mimetype="application/manifest+json")
    response.headers["Cache-Control"] = "public, max-age=3600"  # it hardly ever changes; one look an hour is plenty
    return response


@bp.route("/pwa/<path:name>", methods=["GET"])
def offline_file(name):
    _require_enabled()
    if name not in FILES:
        abort(404)
    mimetype = _TYPES[Path(name).suffix]
    response = send_from_directory(STATIC, name, mimetype=mimetype, conditional=True)
    # templates/offline_sync/boot.html asks for "?v=<build>": that exact address never changes
    # its content, so the browser may keep it for a year and stop asking the (single) server.
    # Any other way of asking (the service worker, a bare address) is always checked.
    if request.args.get("v") == build_id():
        return _keep_for_a_year(response)
    return _no_cache(response)


def _page(url: str) -> Response:
    _require_enabled()
    html = (STATIC / PAGES[url]).read_text(encoding="utf-8")
    return _no_cache(Response(html, mimetype="text/html"))


@bp.route("/offline", methods=["GET"])
def offline_hub():
    return _page("/offline")


@bp.route("/offline/promise", methods=["GET"])
def offline_promise_page():
    return _page("/offline/promise")


@bp.route("/offline/outbox", methods=["GET"])
def offline_outbox_page():
    return _page("/offline/outbox")
