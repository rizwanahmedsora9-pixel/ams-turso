"""Offline sync, step 3: the one Turso table (schema.py).

Every test runs on the local SQLite stand-in; the last ones also run the real
https client against the fake Turso server, to prove the table is created the
same way over the wire (one round trip, all-or-nothing).
"""
import re
import sqlite3

import pytest

from blueprints.offline_sync import schema
from blueprints.offline_sync.db import TursoClient, TursoQueryError
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso

# The table exactly as locked with the user in step 1 (whitespace aside).  If this
# test fails, the schema was changed after it was approved: ask first.
LOCKED_TABLE = (
    "CREATE TABLE IF NOT EXISTS sync_inbox ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "client_uuid TEXT NOT NULL UNIQUE, "
    "entity_type TEXT NOT NULL, "
    "payload TEXT NOT NULL CHECK (json_valid(payload)), "
    "created_by INTEGER NOT NULL, "
    "device_id TEXT, "
    "created_at TEXT NOT NULL, "
    "updated_at TEXT NOT NULL, "
    "deleted_at TEXT, "
    "received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), "
    "status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','posted','rejected')), "
    "status_note TEXT, "
    "posted_ref TEXT, "
    "posted_at TEXT)"
)
LOCKED_INDEX = "CREATE INDEX IF NOT EXISTS idx_sync_inbox_status ON sync_inbox (status, entity_type, id)"

NOW = "2026-12-22T09:30:00.000Z"
GOOD = {
    "client_uuid": "11111111-2222-3333-4444-555555555555",
    "entity_type": "payment_promise",
    "payload": '{"party_name": "Ali Traders"}',
    "created_by": 7,
    "created_at": NOW,
    "updated_at": NOW,
}


def squash(sql: str) -> str:
    """Whitespace-insensitive form (also ignores the space after a comma or before a bracket)."""
    return re.sub(r"\s+", " ", sql).strip().replace("( ", "(").replace(" )", ")")


def insert(client, **overrides):
    row = {**GOOD, **overrides}
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    return client.execute(f"INSERT INTO sync_inbox ({columns}) VALUES ({marks})", list(row.values()))


@pytest.fixture
def client(tmp_path):
    c = LocalClient(tmp_path / "t.db")
    schema.ensure_schema(c)
    yield c
    c.close()


# ------------------------------------------------------ what was locked ----
def test_the_table_and_index_are_exactly_what_was_locked_with_the_user():
    assert squash(schema.SYNC_INBOX_TABLE) == squash(LOCKED_TABLE)
    assert squash(schema.SYNC_INBOX_INDEX) == squash(LOCKED_INDEX)
    assert schema.SCHEMA_STATEMENTS == (schema.SYNC_INBOX_TABLE, schema.SYNC_INBOX_INDEX)


def test_each_statement_is_a_single_statement():
    # Turso accepts ONE statement per request item, so no ';' chains.
    for sql in schema.SCHEMA_STATEMENTS:
        assert sqlite3.complete_statement(sql + ";")
        assert ";" not in sql


def test_there_are_exactly_the_14_planned_columns_in_order(client):
    columns = [row[1] for row in client.execute("PRAGMA table_info(sync_inbox)").rows]
    assert len(columns) == 14
    assert tuple(columns) == schema.EXPECTED_COLUMNS


def test_the_index_exists_and_serves_the_pending_queue_query(client):
    index = client.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_sync_inbox_status'")
    assert index.scalar() == "idx_sync_inbox_status"
    plan = client.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM sync_inbox WHERE status = 'pending' AND entity_type = 'payment_promise' ORDER BY id"
    )
    assert "idx_sync_inbox_status" in " ".join(str(row[-1]) for row in plan.rows)


# -------------------------------------------------------- creating it ----
def test_running_ensure_schema_again_is_harmless_and_keeps_the_data(client):
    insert(client)
    schema.ensure_schema(client)
    schema.ensure_schema(client)
    assert client.execute("SELECT COUNT(*) FROM sync_inbox").scalar() == 1
    tables = client.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE '%sync_inbox%'").scalar()
    assert tables == 3  # the table, its index, and its automatic uniqueness index on client_uuid


# ------------------------------------------------------ what it enforces ----
def test_a_new_row_gets_status_pending_and_a_utc_received_at(client):
    insert(client)
    status, received_at, note, ref, posted_at, deleted_at, device = client.execute(
        "SELECT status, received_at, status_note, posted_ref, posted_at, deleted_at, device_id FROM sync_inbox"
    ).first()
    assert status == "pending"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", received_at)
    assert (note, ref, posted_at, deleted_at, device) == (None,) * 5


def test_the_phones_tag_is_unique_so_a_repeat_can_never_make_a_second_row(client):
    insert(client)
    with pytest.raises(TursoQueryError, match="UNIQUE"):
        insert(client, payload='{"party_name": "someone else"}')
    client.execute(  # the "send it again" case: ignored quietly
        "INSERT OR IGNORE INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [GOOD["client_uuid"], "payment_promise", "{}", 7, NOW, NOW],
    )
    assert client.execute("SELECT COUNT(*) FROM sync_inbox").scalar() == 1
    assert client.execute("SELECT payload FROM sync_inbox").scalar() == GOOD["payload"]


@pytest.mark.parametrize("bad", ["not json", "{broken", "", "{'single': 'quotes'}", '{"a": 1,}'])
def test_a_payload_that_is_not_valid_json_is_refused(client, bad):
    with pytest.raises(TursoQueryError, match="CHECK"):
        insert(client, payload=bad)
    assert client.execute("SELECT COUNT(*) FROM sync_inbox").scalar() == 0


@pytest.mark.parametrize("good", ['{}', '[]', '{"n": 1}', '"text"', '{"party": "ادائیگی کا وعدہ", "emoji": "😀"}'])
def test_any_valid_json_including_urdu_is_accepted_and_comes_back_unchanged(client, good):
    insert(client, payload=good)
    assert client.execute("SELECT payload FROM sync_inbox").scalar() == good


@pytest.mark.parametrize("bad", ["done", "PENDING", "", "approved"])
def test_status_can_only_be_pending_posted_or_rejected(client, bad):
    insert(client)
    with pytest.raises(TursoQueryError, match="CHECK"):
        client.execute("UPDATE sync_inbox SET status = ?", [bad])


@pytest.mark.parametrize("good", ["pending", "posted", "rejected"])
def test_the_three_allowed_statuses_work(client, good):
    insert(client)
    client.execute("UPDATE sync_inbox SET status = ?", [good])
    assert client.execute("SELECT status FROM sync_inbox").scalar() == good


@pytest.mark.parametrize("column", ["client_uuid", "entity_type", "payload", "created_by", "created_at", "updated_at"])
def test_the_required_columns_cannot_be_left_empty(client, column):
    with pytest.raises(TursoQueryError, match="NOT NULL"):
        insert(client, **{column: None})


@pytest.mark.parametrize("column", ["device_id", "deleted_at", "status_note", "posted_ref", "posted_at"])
def test_the_optional_columns_may_be_left_empty_or_filled(client, column):
    insert(client, **{column: None})
    insert(client, client_uuid="second", **{column: "x"})
    assert client.execute("SELECT COUNT(*) FROM sync_inbox").scalar() == 2


def test_ids_count_up_and_are_never_reused_after_a_delete(client):
    for number in range(3):
        insert(client, client_uuid=f"u{number}")
    client.execute("DELETE FROM sync_inbox WHERE client_uuid = 'u2'")
    insert(client, client_uuid="u3")
    assert client.execute("SELECT id FROM sync_inbox ORDER BY id").rows == [(1,), (2,), (4,)]


def test_the_phone_time_sorts_correctly_as_text(client):
    """The reason times are stored as fixed-width UTC text: newer text is a later moment."""
    older, newer = "2026-12-22T09:30:00.000Z", "2026-12-22T09:30:00.001Z"
    assert older < newer < "2026-12-22T10:00:00.000Z" < "2027-01-01T00:00:00.000Z"


# ------------------------------------------------------------ looking ----
def test_status_report_for_an_empty_database(tmp_path):
    with LocalClient(tmp_path / "empty.db") as empty:
        report = schema.schema_status(empty)
    assert report == {"table_exists": False, "columns_ok": False, "columns": [], "rows_by_status": {}}


def test_status_report_counts_rows_by_status(client):
    insert(client, client_uuid="a")
    insert(client, client_uuid="b")
    insert(client, client_uuid="c")
    client.execute("UPDATE sync_inbox SET status = 'posted' WHERE client_uuid = 'c'")
    report = schema.schema_status(client)
    assert report["table_exists"] and report["columns_ok"]
    assert report["columns"] == list(schema.EXPECTED_COLUMNS)
    assert report["rows_by_status"] == {"pending": 2, "posted": 1}


def test_status_report_notices_a_table_of_the_same_name_with_other_columns(tmp_path):
    # e.g. an old experiment.  It must be reported (not crash on the missing 'status'
    # column) and must not be touched.
    with LocalClient(tmp_path / "other.db") as other:
        other.execute("CREATE TABLE sync_inbox (id INTEGER, note TEXT)")
        other.execute("INSERT INTO sync_inbox VALUES (1, 'keep me')")
        report = schema.schema_status(other)
        assert report == {"table_exists": True, "columns_ok": False, "columns": ["id", "note"], "rows_by_status": {}}
        assert other.execute("SELECT note FROM sync_inbox").scalar() == "keep me"


# ------------------------------------- the same thing over the https client ----
@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")  # a proxy on the developer's machine must not catch it
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db") as server:
        yield server


def test_ensure_schema_over_https_is_one_round_trip_and_creates_everything(fake):
    with TursoClient(fake.url, "test-token") as remote:
        schema.ensure_schema(remote)
        assert len(fake.requests_seen) == 1  # both statements travel together
        assert schema.schema_status(remote)["columns_ok"] is True
        schema.ensure_schema(remote)  # again: harmless
    con = fake.db()
    try:
        assert {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%sync_inbox%'")} >= {
            "sync_inbox", "idx_sync_inbox_status",
        }
    finally:
        con.close()


def test_ensure_schema_over_https_is_all_or_nothing(fake, monkeypatch):
    broken = (schema.SYNC_INBOX_TABLE, "CREATE INDEX nope ON no_such_table (x)")
    monkeypatch.setattr(schema, "SCHEMA_STATEMENTS", broken)
    with TursoClient(fake.url, "test-token") as remote:
        with pytest.raises(TursoQueryError) as caught:
            schema.ensure_schema(remote)
        assert caught.value.statement_index == 1
        assert schema.schema_status(remote)["table_exists"] is False  # the table was rolled back too


def test_a_row_survives_the_https_round_trip_exactly(fake):
    with TursoClient(fake.url, "test-token") as remote:
        schema.ensure_schema(remote)
        insert(remote, payload='{"party": "ادائیگی"}', created_by=2**40)
        row = remote.execute("SELECT payload, created_by, status FROM sync_inbox").first()
    assert row == ('{"party": "ادائیگی"}', 2**40, "pending")
