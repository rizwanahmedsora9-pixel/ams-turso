"""The two web addresses the device talks to.

    POST /api/sync        hand over the entries waiting on the device
    GET  /api/sync/hello  "am I still signed in?  what is my fresh form token?"

POST /api/sync - what the device sends (JSON):

    {"device_id": "web-3f2a9c1b",
     "records": [{"client_uuid": "...", "entity_type": "payment_promise",
                  "payload": {...}, "created_at": "...Z", "updated_at": "...Z", "deleted_at": null}]}

and what it gets back (HTTP 200 whenever the batch was looked at):

    {"ok": true, "server_time": "...Z",
     "synced_uuids": [...],   safe in Turso: the device may remove them from its waiting list
     "conflicts":    [...],   the server's copy was kept: {client_uuid, code, message}
     "errors":       [...],   not saved: {client_uuid, code, message, retry}; retry=false means "fix the entry first"
     "results":      [...]    the ERP's verdict per entry: {client_uuid, status, posted_ref, note}
                             status = posted | rejected | pending (received, will be added on the next sync)}

When Turso cannot be reached (or the add-on is not set up) the answer is HTTP 503 with the same
keys; every entry is in ``errors`` with retry=true, so the device keeps them and tries again.

The session login and the CSRF form token are checked by the ERP itself (the token comes from
``hello``).  Nothing here ever puts a Turso address or token into an answer.
"""
from __future__ import annotations

import logging

from flask import jsonify, request, session

from .. import bp, inbox, posting
from ..config import ConfigError, load_settings
from ..db import TursoError, get_client
from ..handlers import HANDLERS

log = logging.getLogger("offline_sync")

MAX_RECORDS = 25  # per request: keeps one request short on a single-worker server
MAX_BODY_BYTES = 256 * 1024


# ---------------------------------------------------------------- helpers ----
def _signed_in():
    """The logged-in ERP user, or None.  (Imported here so the add-on loads without flask-login.)"""
    from flask_login import current_user

    return current_user if getattr(current_user, "is_authenticated", False) else None


def _reply(status: int, **body):
    response = jsonify(body)
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return response


def _failure(status: int, code: str, message: str, retry_uuids=()):
    """A whole-request failure, in the same shape as a success so the device has one parser."""
    return _reply(
        status,
        ok=False,
        code=code,
        error=message,
        server_time=inbox.format_time(inbox.utc_now()),
        synced_uuids=[],
        conflicts=[],
        errors=[{"client_uuid": u, "code": code, "message": message, "retry": True} for u in retry_uuids],
        results=[],
    )


def _device_id(value):
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()[: inbox.MAX_DEVICE_ID]
    return cleaned or None


def _uuid_hint(raw):
    """The entry's id for an error message, if it has a sane one (never echo arbitrary text)."""
    value = raw.get("client_uuid") if isinstance(raw, dict) else None
    if isinstance(value, str) and len(value) <= 36 and all(ch in "0123456789abcdefABCDEF-" for ch in value):
        return value.lower()
    return None


# -------------------------------------------------------------------- hello ----
@bp.route("/api/sync/hello", methods=["GET"])
def offline_sync_hello():
    user = _signed_in()
    if user is None:
        return _failure(401, "not_signed_in", "Please sign in again, then press Sync Now.")
    try:
        enabled = load_settings().enabled
    except ConfigError:
        enabled = False
    return _reply(
        200,
        ok=True,
        user={"id": user.id, "username": user.username, "role": getattr(user, "role", "")},
        csrf_token=session.get("_csrf_token"),
        server_time=inbox.format_time(inbox.utc_now()),
        sync_enabled=enabled,
    )


# --------------------------------------------------------------------- sync ----
@bp.route("/api/sync", methods=["POST"])
def offline_sync_receive():
    user = _signed_in()
    if user is None:
        return _failure(401, "not_signed_in", "Please sign in again, then press Sync Now.")

    if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
        return _failure(413, "too_large", "That is too much to send at once.")
    raw_body = request.get_data(cache=True)
    if len(raw_body) > MAX_BODY_BYTES:
        return _failure(413, "too_large", "That is too much to send at once.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return _failure(400, "bad_request", "The entries must be sent as JSON with a list called records.")
    if len(data["records"]) > MAX_RECORDS:
        return _failure(400, "too_many_records", f"Send at most {MAX_RECORDS} entries at a time.")
    device_id = _device_id(data.get("device_id"))

    # 1. Check every entry.  A damaged one is refused alone; the rest carry on.
    now = inbox.utc_now()
    errors = []
    checked = {}  # client_uuid -> Record; a later copy of the same id in one request replaces the earlier one
    for raw in data["records"]:
        try:
            record = inbox.validate_record(raw, HANDLERS, now)
        except inbox.InvalidRecord as bad:
            errors.append({"client_uuid": _uuid_hint(raw), "code": bad.code, "message": bad.message, "retry": False})
            continue
        checked.pop(record.client_uuid, None)
        checked[record.client_uuid] = record
    records = list(checked.values())

    # 2. Save them in Turso (one round trip).
    try:
        client = get_client()
        stored = inbox.store_records(client, user.id, device_id, records)
    except ConfigError:
        return _failure(
            503,
            "sync_not_configured",
            "Offline sync is not set up on the server yet. Your entries are safe on this device.",
            [r.client_uuid for r in records],
        )
    except TursoError as exc:
        log.warning("offline sync: Turso could not be used for a sync (%s: %s)", type(exc).__name__, exc)
        return _failure(
            503,
            "turso_unavailable",
            "The sync service is not reachable right now. Your entries are safe on this device.",
            [r.client_uuid for r in records],
        )

    # 3. Add what is waiting (these entries and any leftovers) to the ERP.
    try:
        report = posting.post_pending(client, user)
    except TursoError as exc:  # the entries ARE saved in Turso; they are added on the next sync
        log.warning("offline sync: could not read the waiting list from Turso (%s)", exc)
        report = posting.PostReport()

    # 4. The answer.
    synced, conflicts, results = [], [], {}
    for item in stored:
        if item.kind == "synced":
            if item.client_uuid not in synced:
                synced.append(item.client_uuid)
            if item.status in ("posted", "rejected"):
                results[item.client_uuid] = posting.result_dict(item.client_uuid, item.status, item.posted_ref, item.note)
            else:
                results[item.client_uuid] = posting.result_dict(
                    item.client_uuid, "pending", note="Received. It will be added to the ERP on the next sync."
                )
        elif item.kind == "conflict":
            conflicts.append({"client_uuid": item.client_uuid, "code": item.code, "message": item.message})
        else:
            errors.append({"client_uuid": item.client_uuid, "code": item.code, "message": item.message, "retry": item.retry})
    for verdict in report.results:  # the post step knows better than the read-back
        results[verdict["client_uuid"]] = verdict
    return _reply(
        200,
        ok=True,
        server_time=inbox.format_time(inbox.utc_now()),
        synced_uuids=synced,
        conflicts=conflicts,
        errors=errors,
        results=list(results.values()),
    )
