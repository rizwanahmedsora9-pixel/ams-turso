"""Turn the entries waiting in Turso into ERP records (the "post" step).

``post_pending`` looks at THIS user's entries that are still ``pending`` in
Turso, hands each one to the handler for its kind (``handlers/``), and writes
the verdict back to Turso: ``posted`` with the ERP's number, or ``rejected``
with the reason.

It runs inside the same web request as the sync, so an entry typed offline is a
real ERP record seconds after the device gets its signal back.  It also picks up
anything left over from an earlier request (Turso was unreachable at the wrong
moment, the ERP database was busy) - nothing is ever stuck for good.

Safe to repeat: every handler recognises an entry it has already added and
answers with the same ERP number instead of adding it twice.

If the ERP database is busy, the error is NOT handled here: it goes up so the
ERP's own "database busy, try again" wrapper (``app/services/db_busy.py``) can
re-run the request.  Re-running is safe for the same reason.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from . import inbox
from .db import TursoError
from .handlers import HANDLERS, Posted, Rejected

log = logging.getLogger("offline_sync")


@dataclass
class PostReport:
    """What the post step did.

    results      one dict per entry looked at: client_uuid, status (posted | rejected | pending), posted_ref, note
    status_saved False if Turso could not be told the verdicts (the ERP records exist; the next sync fixes Turso)
    """

    results: List[dict] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)  # entries whose ERP step crashed: still pending
    status_saved: bool = True


def result_dict(client_uuid: str, status: str, posted_ref: Optional[str] = None, note: Optional[str] = None) -> dict:
    return {"client_uuid": client_uuid, "status": status, "posted_ref": posted_ref, "note": note}


def _rollback() -> None:
    try:
        from models import db

        db.session.rollback()
    except Exception:  # never hide the real problem behind a rollback problem
        log.debug("offline sync: rollback failed", exc_info=True)


def _is_busy(exc: Exception) -> bool:
    try:
        from app.services.db_busy import is_busy_error

        return bool(is_busy_error(exc))
    except Exception:
        return False


def _decide(entry: inbox.Entry, user, handlers):
    """Posted | Rejected, or None when the ERP step failed (entry stays pending)."""
    if entry.deleted_at:
        return Rejected("Deleted on the device before it was added to the ERP.")
    handler = handlers.get(entry.entity_type)
    if handler is None:
        return Rejected("The server cannot add this kind of entry yet.")
    try:
        verdict = handler(entry, user)
    except Exception as exc:
        _rollback()
        if _is_busy(exc):
            raise  # the ERP's busy-retry wrapper re-runs the whole request
        log.exception("offline sync: the ERP step failed for %s (%s); it stays pending", entry.client_uuid, entry.entity_type)
        return None
    if not isinstance(verdict, (Posted, Rejected)):
        log.error("offline sync: handler for %s gave an unusable answer %r; it stays pending", entry.entity_type, verdict)
        return None
    return verdict


def post_pending(client, user, *, limit: int = inbox.PENDING_BATCH, handlers=None) -> PostReport:
    """Post this user's waiting entries.  Raises Turso*Error only if Turso cannot even be asked."""
    handlers = HANDLERS if handlers is None else handlers
    report = PostReport()
    decided = []
    for entry in inbox.pending_for(client, user.id, limit):
        verdict = _decide(entry, user, handlers)
        if verdict is None:
            report.failed.append(entry.client_uuid)
            report.results.append(result_dict(entry.client_uuid, "pending", note="Received. It will be added to the ERP on the next sync."))
        elif isinstance(verdict, Posted):
            decided.append((entry.client_uuid, "posted", verdict.ref))
            report.results.append(result_dict(entry.client_uuid, "posted", posted_ref=verdict.ref))
        else:
            decided.append((entry.client_uuid, "rejected", verdict.note))
            report.results.append(result_dict(entry.client_uuid, "rejected", note=verdict.note))
    if decided:
        try:
            inbox.mark_results(client, user.id, decided)
        except TursoError as exc:  # the ERP records exist; Turso hears about them on the next sync
            report.status_saved = False
            log.warning("offline sync: could not record the verdicts in Turso (%s); they will be redone", exc)
    return report
