"""Offline entry + Turso sync add-on for the AMS ERP.

Staff type entries on a phone even with no signal; the phone keeps them in a
waiting list and sends them to the ERP when the connection returns.  The
entries pass through one Turso table (``sync_inbox``) on their way into the ERP.

How it plugs in: ``utils/module_loader.py`` imports every package inside
``blueprints/`` and mounts the Blueprints it finds, so no core file needs an
edit to switch this on, and deleting this folder removes it.

Dormant until configured: with no Turso settings (see config.py) nothing here
does anything and the ERP behaves exactly as before.  Importing this package
never touches the network or the database (``blueprints/admin.py`` imports
every module just to list it).

Build status (6 planned steps): this is step 3 - settings, the Turso client and
the table definition.  The routes (``/api/sync`` ...) arrive in step 4 and the
pages / service worker in step 5; until then the blueprint below is empty.
"""
from flask import Blueprint

from .db import close_client

MODULE_CONFIG = {
    "name": "Offline Sync",
    "description": (
        "Offline entry on phones: queued entries sync through Turso (sync_inbox) "
        "and are posted into the ERP."
    ),
    "version": "0.1.0",
    # Empty prefix: the add-on's routes are written as full paths (/api/sync, /sw.js ...).
    "url_prefix": "",
    "enabled": True,
}

# The ONE blueprint of this add-on.  Its name must stay "offline_sync": the ERP's
# permission rules look blueprints up by name, and a name like "api" would get
# the ERP's own admin-only floor for /api/* by accident.
bp = Blueprint("offline_sync", __name__)

# Whatever request opened a Turso client (db.get_client), it is closed when that
# request ends - even if the view crashed.  Costs nothing for requests that did not.
bp.teardown_app_request(close_client)
