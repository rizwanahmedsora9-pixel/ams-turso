"""Everything that reads or writes the Turso table ``sync_inbox`` (and nothing else does).

Four jobs, in plain words:

* ``validate_record``  checks ONE entry a device sent (shape, times, size) before
  anything is saved.  A damaged entry is refused with a clear reason; it never
  reaches the database.
* ``store_records``    saves a whole batch in ONE round trip to Turso, then reads
  every row back to see what really happened (saved? an older edit? already in
  the ERP?).  Sending the same entry twice, or three times, leaves one row.
* ``pending_for``      lists this user's entries that are still waiting to be
  added to the ERP.
* ``mark_results``     records the ERP's verdict: posted (with the ERP's own
  number) or rejected (with the reason).

Rules this file enforces (locked in Step 1, doc 08 section 3a):

* Edits are LAST WRITE WINS on ``updated_at``: an edit only replaces what is
  stored when it is strictly newer.
* An entry that is already ``posted`` is LOCKED: the device can no longer change it.
* An entry belongs to the user who first sent it (``created_by`` comes from the
  server's login, never from the device).  Nobody else can touch it.
* "Deleted" on the device only sets ``deleted_at``; the row is never erased.

This file knows nothing about Flask or the ERP, so it can be tested with a plain
database client.  Every statement that touches the table also carries the
"create the table if it is missing" statements at its front, so a database that
was emptied or re-created heals itself at no extra round trip.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional

from .schema import SCHEMA_STATEMENTS

log = logging.getLogger("offline_sync")

MAX_PAYLOAD_BYTES = 8 * 1024  # one entry is a few hundred bytes; this is a safety cap
MAX_DEVICE_ID = 64
MAX_NOTE = 500
CLOCK_TOLERANCE = timedelta(hours=24)  # a device clock may be a little off, not a day ahead
PENDING_BATCH = 25

_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", re.ASCII)
_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", re.ASCII)
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


# ------------------------------------------------------------------ times ----
def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_time(moment: datetime) -> str:
    """A moment as the text the table stores: ``2026-12-22T09:30:00.123Z`` (UTC, sorts correctly)."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def parse_time(text) -> datetime:
    """The stored text back to an aware UTC moment.  Raises ValueError for anything else."""
    if not isinstance(text, str) or not _TIME_RE.fullmatch(text):
        raise ValueError("not a UTC time like 2026-12-22T09:30:00.000Z")
    return datetime.strptime(text, _TIME_FORMAT).replace(tzinfo=timezone.utc)


def canonical_json(payload: dict) -> str:
    """The one way a payload is written down, so 'the same entry' is the same text every time."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------- records ----
class InvalidRecord(ValueError):
    """The device sent an entry that can never be saved as it is."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Record:
    """One checked entry from a device."""

    client_uuid: str
    entity_type: str
    payload: dict
    payload_text: str
    created_at: str
    updated_at: str
    deleted_at: Optional[str]


def validate_record(raw, known_types: Iterable[str], now: Optional[datetime] = None) -> Record:
    """Check one entry.  Raises InvalidRecord with a plain-words reason."""
    now = now or utc_now()
    if not isinstance(raw, dict):
        raise InvalidRecord("invalid_record", "This entry is damaged and cannot be sent.")
    uuid_text = raw.get("client_uuid")
    if not isinstance(uuid_text, str) or not _UUID_RE.fullmatch(uuid_text):
        raise InvalidRecord("invalid_record", "This entry has no valid id, so it cannot be sent.")
    entity_type = raw.get("entity_type")
    if not isinstance(entity_type, str) or entity_type not in set(known_types):
        raise InvalidRecord("unknown_type", "The server does not know this kind of entry.")
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        raise InvalidRecord("invalid_record", "This entry has no contents, so it cannot be sent.")
    try:
        payload_text = canonical_json(payload)
    except (TypeError, ValueError):
        raise InvalidRecord("invalid_record", "The contents of this entry are damaged and cannot be sent.") from None
    if len(payload_text.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise InvalidRecord("payload_too_large", "This entry is too large to send.")

    times = {}
    for name, required in (("created_at", True), ("updated_at", True), ("deleted_at", False)):
        value = raw.get(name)
        if value is None and not required:
            times[name] = None
            continue
        try:
            moment = parse_time(value)
        except ValueError:
            raise InvalidRecord("bad_time", "This entry has a date or time the server cannot read.") from None
        if moment > now + CLOCK_TOLERANCE:
            raise InvalidRecord(
                "clock_wrong",
                "The date or time on this device looks wrong (it is far ahead). "
                "Fix the device's clock, then save the entry again.",
            )
        times[name] = value
    return Record(
        client_uuid=uuid_text.lower(),
        entity_type=entity_type,
        payload=payload,
        payload_text=payload_text,
        created_at=times["created_at"],
        updated_at=times["updated_at"],
        deleted_at=times["deleted_at"],
    )


# ----------------------------------------------------------------- storing ----
UPSERT_SQL = """
INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, device_id, created_at, updated_at, deleted_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(client_uuid) DO UPDATE SET
    payload = excluded.payload,
    device_id = excluded.device_id,
    updated_at = excluded.updated_at,
    deleted_at = excluded.deleted_at,
    status = 'pending',
    status_note = NULL
WHERE excluded.updated_at > sync_inbox.updated_at
  AND sync_inbox.status IN ('pending', 'rejected')
  AND sync_inbox.created_by = excluded.created_by
  AND sync_inbox.entity_type = excluded.entity_type
"""

READ_BACK_SQL = """
SELECT created_by, entity_type, payload, updated_at, deleted_at, status, status_note, posted_ref
FROM sync_inbox WHERE client_uuid = ?
"""

PENDING_SQL = """
SELECT client_uuid, entity_type, payload, created_at, updated_at, deleted_at
FROM sync_inbox WHERE created_by = ? AND status = 'pending' ORDER BY id LIMIT ?
"""

MARK_POSTED_SQL = """
UPDATE sync_inbox
SET status = 'posted', posted_ref = ?, posted_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'), status_note = NULL
WHERE client_uuid = ? AND created_by = ? AND status = 'pending'
"""

MARK_REJECTED_SQL = """
UPDATE sync_inbox SET status = 'rejected', status_note = ?
WHERE client_uuid = ? AND created_by = ? AND status = 'pending'
"""


@dataclass(frozen=True)
class Stored:
    """What happened to one entry of a batch.

    kind     "synced" (safe in Turso) | "conflict" (the server's copy was kept) | "error"
    status   the row's status in Turso after the call: pending | posted | rejected
    retry    for errors: True = sending it again later may work
    detail   for errors: what Turso said, for the log and for tools/turso_check.py.  It is NEVER
             sent to a device (the route builds its answer from ``message``).
    """

    client_uuid: str
    kind: str
    code: str = ""
    message: str = ""
    status: str = ""
    posted_ref: Optional[str] = None
    note: Optional[str] = None
    retry: bool = False
    detail: str = field(default="", compare=False)


@dataclass(frozen=True)
class Entry:
    """An entry waiting to be added to the ERP."""

    client_uuid: str
    entity_type: str
    payload: Optional[dict]
    created_at: str
    updated_at: str
    deleted_at: Optional[str]


def _error(uuid: str, outcome_error, what: str) -> Stored:
    log.warning("offline sync: Turso refused %s for %s: %s", what, uuid, outcome_error)
    return Stored(
        uuid,
        "error",
        "turso_error",
        "The server could not save this entry right now. It will be tried again.",
        retry=True,
        detail=str(outcome_error),
    )


def _classify(record: Record, user_id: int, row) -> Stored:
    owner, entity_type, payload_text, updated_at, deleted_at, status, note, ref = row
    uuid = record.client_uuid
    if owner != user_id:
        return Stored(uuid, "conflict", "not_yours", "This entry belongs to another account and was not changed.")
    if entity_type != record.entity_type:
        return Stored(uuid, "conflict", "type_mismatch", "This entry id was already used for a different kind of entry.")
    if payload_text == record.payload_text and updated_at == record.updated_at and deleted_at == record.deleted_at:
        return Stored(uuid, "synced", status=status, posted_ref=ref, note=note)
    if status == "posted":
        where = f" ({ref})" if ref else ""
        return Stored(
            uuid,
            "conflict",
            "already_posted",
            f"This entry is already in the ERP{where}, so it cannot be changed from the device.",
            status=status,
            posted_ref=ref,
        )
    if updated_at > record.updated_at:
        return Stored(
            uuid,
            "conflict",
            "newer_on_server",
            "A newer version of this entry is already saved on the server, so the server's copy was kept.",
            status=status,
        )
    if updated_at == record.updated_at:
        return Stored(
            uuid,
            "conflict",
            "same_time_different",
            "Two different versions of this entry have the same time. The server's copy was kept.",
            status=status,
        )
    return Stored(
        uuid, "conflict", "not_applied", "The server did not accept this change. Please check the entry and try again.", status=status
    )


def store_records(client, user_id: int, device_id: Optional[str], records: List[Record]) -> List[Stored]:
    """Save a batch.  ONE round trip.  Returns one ``Stored`` per record, in the same order.

    Raises Turso*Error only when Turso cannot be reached at all; a refusal of one
    entry is reported on that entry and does not stop the others.
    """
    if not records:
        return []
    statements = list(SCHEMA_STATEMENTS)
    for r in records:
        statements.append(
            (UPSERT_SQL, [r.client_uuid, r.entity_type, r.payload_text, user_id, device_id, r.created_at, r.updated_at, r.deleted_at])
        )
        statements.append((READ_BACK_SQL, [r.client_uuid]))
    outcomes = client.execute_each(statements)[len(SCHEMA_STATEMENTS):]  # table-creation results: nothing to learn
    stored = []
    for index, record in enumerate(records):
        write, read = outcomes[2 * index], outcomes[2 * index + 1]
        if write.error is not None:
            stored.append(_error(record.client_uuid, write.error, "the write"))
        elif read.error is not None:
            stored.append(_error(record.client_uuid, read.error, "the read-back"))
        elif read.result.first() is None:  # cannot happen after a successful write; never guess
            stored.append(_error(record.client_uuid, "row missing after the write", "the read-back"))
        else:
            stored.append(_classify(record, user_id, read.result.first()))
    return stored


# --------------------------------------------------------------- the queue ----
def pending_for(client, user_id: int, limit: int = PENDING_BATCH) -> List[Entry]:
    """This user's entries still waiting for the ERP, oldest first."""
    outcomes = client.execute_each([*SCHEMA_STATEMENTS, (PENDING_SQL, [user_id, int(limit)])])
    final = outcomes[-1]
    if final.error is not None:
        raise final.error
    entries = []
    for client_uuid, entity_type, payload_text, created_at, updated_at, deleted_at in final.result.rows:
        try:
            payload = json.loads(payload_text)
            payload = payload if isinstance(payload, dict) else None
        except (TypeError, ValueError):  # the table's CHECK should make this impossible
            payload = None
        entries.append(Entry(client_uuid, entity_type, payload, created_at, updated_at, deleted_at))
    return entries


def mark_results(client, user_id: int, decided: Iterable[tuple]) -> int:
    """Write the ERP's verdicts.  ``decided`` = (client_uuid, "posted", ref) or (client_uuid, "rejected", note).

    Only an entry that is still ``pending`` and belongs to this user changes, so a
    verdict can never overwrite a different one.  One round trip.  Returns how many
    rows changed.
    """
    statements = []
    for client_uuid, status, text in decided:
        if status == "posted":
            statements.append((MARK_POSTED_SQL, [text, client_uuid, user_id]))
        else:
            statements.append((MARK_REJECTED_SQL, [(text or "")[:MAX_NOTE], client_uuid, user_id]))
    if not statements:
        return 0
    changed = 0
    for outcome in client.execute_each(statements):
        if outcome.error is not None:
            log.warning("offline sync: could not record a verdict in Turso: %s", outcome.error)
        else:
            changed += outcome.result.rows_affected
    return changed
