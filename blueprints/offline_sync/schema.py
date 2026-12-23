"""The one Turso table: ``sync_inbox`` (locked in Step 1).

Every entry a device sends lands here first, whatever its kind.  Later steps add
new kinds of entry (``entity_type``) without ever adding a table.

What each column is for, in plain words:

    id           the server's own counter (the device never sets it)
    client_uuid  the device's unique tag for this entry.  UNIQUE: sending the same
                 entry twice, or three times, still leaves exactly one row
    entity_type  what kind of entry it is, e.g. "payment_promise"
    payload      the entry itself as JSON text (CHECK makes broken JSON impossible)
    created_by   the ERP user id.  Filled in by the SERVER from the login,
                 never taken from the device
    device_id    which device/browser sent it (for troubleshooting)
    created_at   when it was typed on the device (UTC text)
    updated_at   when it was last edited (UTC text): the newest edit wins
    deleted_at   set = "deleted by the user"; the row is kept, never erased
    received_at  when the server got it (filled in by the database)
    status       pending (waiting) | posted (landed in the ERP) | rejected (refused)
    status_note  why it was rejected, or other remarks
    posted_ref   the ERP's own number once posted, e.g. "PP-000123"
    posted_at    when it landed in the ERP

Times are UTC text like 2026-12-22T09:30:00.000Z, which sorts correctly as text.
"""
from __future__ import annotations

SYNC_INBOX_TABLE = """
CREATE TABLE IF NOT EXISTS sync_inbox (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_uuid  TEXT NOT NULL UNIQUE,
    entity_type  TEXT NOT NULL,
    payload      TEXT NOT NULL CHECK (json_valid(payload)),
    created_by   INTEGER NOT NULL,
    device_id    TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    deleted_at   TEXT,
    received_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','posted','rejected')),
    status_note  TEXT,
    posted_ref   TEXT,
    posted_at    TEXT
)
"""

SYNC_INBOX_INDEX = "CREATE INDEX IF NOT EXISTS idx_sync_inbox_status ON sync_inbox (status, entity_type, id)"

SCHEMA_STATEMENTS = (SYNC_INBOX_TABLE, SYNC_INBOX_INDEX)

EXPECTED_COLUMNS = (
    "id", "client_uuid", "entity_type", "payload", "created_by", "device_id", "created_at",
    "updated_at", "deleted_at", "received_at", "status", "status_note", "posted_ref", "posted_at",
)  # fmt: skip


def ensure_schema(client) -> None:
    """Create the table and index if they are missing.  Safe to run any number of times."""
    client.batch(SCHEMA_STATEMENTS)


def schema_status(client) -> dict:
    """Look (read-only) at what is in the database right now.

    ``{"table_exists": bool, "columns_ok": bool, "columns": [...],
    "rows_by_status": {"pending": 3, ...}}``

    If a table called ``sync_inbox`` exists but with other columns (an old
    experiment, say) ``columns_ok`` is False, ``columns`` shows what is there,
    and no rows are read or changed.
    """
    tables = {row[0] for row in client.execute("SELECT name FROM sqlite_master WHERE type = 'table'").rows}
    if "sync_inbox" not in tables:
        return {"table_exists": False, "columns_ok": False, "columns": [], "rows_by_status": {}}
    columns = tuple(row[1] for row in client.execute("PRAGMA table_info(sync_inbox)").rows)
    columns_ok = columns == EXPECTED_COLUMNS
    counts = dict(client.execute("SELECT status, COUNT(*) FROM sync_inbox GROUP BY status").rows) if columns_ok else {}
    return {"table_exists": True, "columns_ok": columns_ok, "columns": list(columns), "rows_by_status": counts}
