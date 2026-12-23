"""Pilot handler: a payment promise typed on a device becomes a real ERP promise.

It follows the ERP's OWN rules (``blueprints/payment_promises.py``): only an
admin may add a promise, the same limits on the name, the note and the amount,
the same "created" entry in the promise's history.  It does not change them.

What the device sends in ``payload``:

    party_name    text, 1-160 characters
    party_type    "Supplier" or "Party"
    amount_minor  a whole number of paisa, 1 to 10**15 - 1   (125050 = Rs 1,250.50)
    due_at        "2026-12-23T10:30"  Pakistan time, like the normal form
    note          text, up to 500 characters (may be empty)

One deliberate difference from the normal form.  The normal form refuses a due
time that is already past.  A promise typed offline can reach the server after
its due time has passed (typed at 10:00 for 10:30, synced at 11:00), and the
person's work must not be thrown away.  So the due time is judged against the
moment it was typed on the device, not against the moment it arrived; a promise
that is already late when it arrives is simply shown as overdue.

Sending twice never makes two promises: the device's entry id is written into the
promise's history in the SAME save, and is looked up first.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .base import Posted, Rejected

PARTY_TYPES = ("Supplier", "Party")
MAX_NAME = 160
MAX_NOTE = 500
# The most the add-on takes: Rs 9,999,999,999,999.99.  Up to here a paisa is exact everywhere it passes: the
# browser's JavaScript numbers, this check, and the ERP's own money column (a floating-point column, which is
# only exact up to 15 digits).  Beyond it one paisa could silently change, so such an amount is refused instead.
MAX_AMOUNT_MINOR = 10**15 - 1


def marker(client_uuid: str) -> str:
    """The text that ties an ERP promise to the device entry it came from."""
    return f"offline ref {client_uuid}"


def number(promise_id: int) -> str:
    return "PP-%06d" % promise_id


def _typed_at_pakistan(entry, now_pk, pk_tz):
    """When the person last edited the entry on the device, in Pakistan time, never later than 'now'."""
    typed = datetime.strptime(entry.updated_at, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    typed_pk = typed.astimezone(pk_tz).replace(tzinfo=None)
    return min(typed_pk, now_pk)


def post(entry, user):
    from decimal import Decimal

    from blueprints.payment_promises import admin, log
    from models import PaymentPromise, PaymentPromiseEvent, db, pk_model_now
    from models.__base import PK_TZ

    # 1. Already added by an earlier attempt?  Then answer with that promise (no second one).
    seen = PaymentPromiseEvent.query.filter(
        PaymentPromiseEvent.action == "CREATED",
        PaymentPromiseEvent.detail.contains(marker(entry.client_uuid), autoescape=True),
    ).first()
    if seen is not None:
        return Posted(number(seen.promise_id))

    # 2. The ERP's own rule: only an admin adds promises.
    if not admin():
        return Rejected("Only an admin can add payment promises.")

    # 3. The contents.
    data = entry.payload
    if not isinstance(data, dict):
        return Rejected("The contents of this entry are damaged.")
    name = data.get("party_name")
    kind = data.get("party_type")
    note = data.get("note", "")
    name = name.strip() if isinstance(name, str) else ""
    note = note.strip() if isinstance(note, str) else None
    if not name or len(name) > MAX_NAME:
        return Rejected(f"The name must be 1 to {MAX_NAME} characters.")
    if kind not in PARTY_TYPES:
        return Rejected("The type must be Supplier or Party.")
    if note is None or len(note) > MAX_NOTE:
        return Rejected(f"The note can be up to {MAX_NOTE} characters.")
    minor = data.get("amount_minor")
    if isinstance(minor, bool) or not isinstance(minor, int) or minor < 1:
        return Rejected("The amount must be more than zero, with at most 2 decimals.")
    if minor > MAX_AMOUNT_MINOR:
        return Rejected("The amount is too large (the most is Rs 9,999,999,999,999.99).")
    amount = (Decimal(minor) / Decimal(100)).quantize(Decimal("0.01"))

    due_text = data.get("due_at")
    try:
        due = datetime.fromisoformat(due_text) if isinstance(due_text, str) else None
    except ValueError:
        due = None
    if due is None or due.tzinfo is not None:
        return Rejected("The due date and time could not be read (Pakistan time).")

    # 4. The late-arrival rule: judge the due time as of when it was typed.
    now_pk = pk_model_now()
    typed_at = _typed_at_pakistan(entry, now_pk, PK_TZ)
    if due <= typed_at:
        return Rejected("The due time had already passed when this was typed. Type it again with a future time.")

    # 5. Save the promise and its history together.
    row = PaymentPromise(party_name=name, party_type=kind, amount=amount, due_at=due, note=note, created_by=user.username)
    db.session.add(row)
    log(
        row,
        "CREATED",
        f"Promised for {due.isoformat(timespec='minutes')}; typed on the device at "
        f"{typed_at.isoformat(sep=' ', timespec='minutes')}; {marker(entry.client_uuid)}",
    )
    db.session.commit()
    return Posted(number(row.id))
