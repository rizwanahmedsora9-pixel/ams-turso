"""Offline entry + Turso sync add-on for the AMS ERP.

Staff type entries on any device (computer, tablet or phone) even with no signal; the
device keeps them in a waiting list and sends them to the ERP when the connection returns.  The
entries pass through one Turso table (``sync_inbox``) on their way into the ERP.

How it plugs in: ``utils/module_loader.py`` imports every package inside
``blueprints/`` and mounts the Blueprints it finds, so no core file needs an
edit to switch this on, and deleting this folder removes it.

Dormant until configured: with no Turso settings (see config.py) nothing here
does anything and the ERP behaves exactly as before.  Importing this package
never touches the network or the database (``blueprints/admin.py`` imports
every module just to list it).

Build status (6 planned steps): this is step 5 - settings, the Turso client, the
table definition, the receiving side (``POST /api/sync``, see routes/sync_api.py; the
Turso table code in inbox.py; the step that turns a waiting entry into an ERP record in
posting.py + handlers/) and now the device side: the pages, the service worker, the
install manifest (routes/pages.py) and the browser queue (static/).  Step 6 is the
PythonAnywhere checklist.

Without Turso settings the sync route answers "not set up yet" (HTTP 503), ``/sw.js``
retires the service worker, the layout loads none of the offline scripts, and nothing
else changes in the ERP.
"""
from flask import Blueprint

from .config import ConfigError, load_settings
from .db import close_client

MODULE_CONFIG = {
    "name": "Offline Sync",
    "description": (
        "Offline entry on any device: queued entries sync through Turso (sync_inbox) "
        "and are posted into the ERP."
    ),
    "version": "0.3.0",
    # Empty prefix: the add-on's routes are written as full paths (/api/sync, /sw.js ...).
    "url_prefix": "",
    "enabled": True,
}

# The ONE blueprint of this add-on.  Its name must stay "offline_sync": the ERP's
# permission rules look blueprints up by name, and a name like "api" would get
# the ERP's own admin-only floor for /api/* by accident.
bp = Blueprint("offline_sync", __name__, template_folder="templates")

# Whatever request opened a Turso client (db.get_client), it is closed when that
# request ends - even if the view crashed.  Costs nothing for requests that did not.
bp.teardown_app_request(close_client)


@bp.app_context_processor
def offline_sync_template_flag():
    """Tell templates/layout.html whether to load the offline scripts (only once Turso is set up)."""
    try:
        enabled = load_settings().enabled
    except ConfigError:
        enabled = False
    if not enabled:
        return {"offline_sync_pwa": False}
    from .routes.pages import build_id

    return {"offline_sync_pwa": True, "offline_sync_build": build_id()}


# Attach the routes.  Keep this LAST: the route modules import ``bp`` from here.
from . import routes  # noqa: E402,F401
