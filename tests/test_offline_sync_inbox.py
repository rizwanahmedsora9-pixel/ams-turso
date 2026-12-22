"""Offline sync, step 4: the Turso table code (inbox.py).

The storing tests run against BOTH database clients - the local SQLite stand-in and
the real https client talking to a fake Turso server - so the rules (idempotent,
last write wins, posted is locked, owner only) are proven the same on both.
"""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from blueprints.offline_sync import db, inbox
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso

TOKEN = "test-token"
NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
KNOWN = ("payment_promise",)
ADMIN, CLERK = 7, 8  # ERP user ids


# ------------------------------------------------------------ fixtures ----
@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        yield server


@pytest.fixture(params=["local", "http"])
def client(request, tmp_path):
    if request.param == "local":
        c = LocalClient(tmp_path / "local.db")
    else:
        c = db.TursoClient(request.getfixturevalue("fake").url, TOKEN)
    yield c
    c.close()


def stamp(minutes: int) -> str:
    return inbox.format_time(NOW + timedelta(minutes=minutes))


def make(uuid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", minutes=0, payload=None, deleted=None, created=None, entity="payment_promise"):
    raw = {
        "client_uuid": uuid,
        "entity_type": entity,
        "payload": {"party_name": "Example Supplier", "amount_minor": 125050} if payload is None else payload,
        "created_at": stamp(created if created is not None else minutes),
        "updated_at": stamp(minutes),
        "deleted_at": None if deleted is None else stamp(deleted),
    }
    return inbox.validate_record(raw, KNOWN, NOW)


def row(client, uuid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"):
    result = client.execute("SELECT * FROM sync_inbox WHERE client_uuid = ?", [uuid])
    return result.as_dicts()[0] if result.rows else None


def count(client):
    return client.execute("SELECT COUNT(*) FROM sync_inbox").scalar()


def one(client, record, user=ADMIN, device="phone-1"):
    return inbox.store_records(client, user, device, [record])[0]


# ============================================================ validation ====
def test_a_good_entry_is_accepted_and_its_id_is_lowercased():
    record = inbox.validate_record(
        {
            "client_uuid": "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
            "entity_type": "payment_promise",
            "payload": {"party_name": "x"},
            "created_at": stamp(0),
            "updated_at": stamp(5),
            "deleted_at": None,
        },
        KNOWN,
        NOW,
    )
    assert record.client_uuid == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert (record.created_at, record.updated_at, record.deleted_at) == (stamp(0), stamp(5), None)


def test_the_payload_is_written_down_the_same_way_every_time():
    a = make(payload={"b": 1, "a": "اردو", "c": {"y": 2, "x": 1}})
    b = make(payload={"c": {"x": 1, "y": 2}, "a": "اردو", "b": 1})
    assert a.payload_text == b.payload_text == '{"a":"اردو","b":1,"c":{"x":1,"y":2}}'  # Urdu stays readable


GOOD = {
    "client_uuid": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "entity_type": "payment_promise",
    "payload": {"x": 1},
    "created_at": "2026-12-22T11:00:00.000Z",
    "updated_at": "2026-12-22T11:00:00.000Z",
    "deleted_at": None,
}


def changed(**kw):
    out = dict(GOOD)
    out.update(kw)
    return out


@pytest.mark.parametrize(
    "raw, code",
    [
        ("not an object", "invalid_record"),
        (None, "invalid_record"),
        (changed(client_uuid=None), "invalid_record"),
        (changed(client_uuid="1234"), "invalid_record"),
        (changed(client_uuid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa "), "invalid_record"),
        (changed(client_uuid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaag"), "invalid_record"),
        (changed(client_uuid="٠٠٠٠٠٠٠٠-٠٠٠٠-٤٠٠٠-٨٠٠٠-٠٠٠٠٠٠٠٠٠٠٠٠"), "invalid_record"),  # Arabic-Indic digits
        (changed(entity_type="invoice"), "unknown_type"),
        (changed(entity_type=None), "unknown_type"),
        (changed(payload=["x"]), "invalid_record"),
        (changed(payload=None), "invalid_record"),
        (changed(payload={"x": float("nan")}), "invalid_record"),
        (changed(payload={"x": "y" * 9000}), "payload_too_large"),
        (changed(created_at=None), "bad_time"),
        (changed(updated_at=None), "bad_time"),
        (changed(updated_at="2026-12-22T11:00:00Z"), "bad_time"),  # no milliseconds
        (changed(updated_at="2026-12-22T11:00:00.000+05:00"), "bad_time"),  # not UTC
        (changed(updated_at="2026-12-22"), "bad_time"),
        (changed(updated_at="2026-13-22T11:00:00.000Z"), "bad_time"),  # no such month
        (changed(updated_at="2026-02-30T11:00:00.000Z"), "bad_time"),  # no such day
        (changed(updated_at=1766400000000), "bad_time"),
        (changed(deleted_at="yesterday"), "bad_time"),
        (changed(updated_at="2026-12-23T12:00:01.000Z"), "clock_wrong"),  # more than a day ahead
        (changed(created_at="2027-01-01T00:00:00.000Z"), "clock_wrong"),
        (changed(deleted_at="2030-01-01T00:00:00.000Z"), "clock_wrong"),
    ],
)
def test_a_damaged_entry_is_refused_with_a_reason(raw, code):
    with pytest.raises(inbox.InvalidRecord) as caught:
        inbox.validate_record(raw, KNOWN, NOW)
    assert caught.value.code == code
    assert caught.value.message and caught.value.message[0].isupper()  # a sentence for people


def test_a_phone_clock_a_few_hours_ahead_is_tolerated_but_not_a_day():
    inbox.validate_record(changed(updated_at="2026-12-23T11:59:00.000Z"), KNOWN, NOW)  # 23 h 59 min ahead
    with pytest.raises(inbox.InvalidRecord):
        inbox.validate_record(changed(updated_at="2026-12-23T12:00:01.000Z"), KNOWN, NOW)


def test_the_time_helpers_round_trip_and_convert_to_utc():
    moment = datetime(2026, 12, 22, 14, 30, 15, 123456, tzinfo=ZoneInfo("Asia/Karachi"))
    text = inbox.format_time(moment)
    assert text == "2026-12-22T09:30:15.123Z"
    assert inbox.parse_time(text) == datetime(2026, 12, 22, 9, 30, 15, 123000, tzinfo=timezone.utc)
    assert inbox.format_time(NOW) < inbox.format_time(NOW + timedelta(milliseconds=1))  # sorts as text


# ============================================================= storing ====
def test_a_new_entry_is_saved_and_the_server_fills_in_the_owner(client):
    stored = one(client, make())
    assert (stored.kind, stored.status, stored.client_uuid) == ("synced", "pending", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    saved = row(client)
    assert saved["created_by"] == ADMIN and saved["device_id"] == "phone-1"
    assert saved["status"] == "pending" and saved["status_note"] is None and saved["posted_ref"] is None
    assert saved["received_at"].endswith("Z")
    assert json.loads(saved["payload"]) == {"party_name": "Example Supplier", "amount_minor": 125050}


def test_sending_the_same_entry_three_times_leaves_one_row(client):
    results = [one(client, make()) for _ in range(3)]
    assert [r.kind for r in results] == ["synced"] * 3
    assert count(client) == 1


def test_a_newer_edit_replaces_the_entry_and_puts_it_back_in_the_queue(client):
    one(client, make(minutes=0))
    client.execute("UPDATE sync_inbox SET status='rejected', status_note='old reason'")
    stored = one(client, make(minutes=10, payload={"party_name": "Edited"}), device="phone-2")
    assert (stored.kind, stored.status) == ("synced", "pending")
    saved = row(client)
    assert json.loads(saved["payload"]) == {"party_name": "Edited"}
    assert saved["updated_at"] == stamp(10) and saved["created_at"] == stamp(0)
    assert saved["status"] == "pending" and saved["status_note"] is None
    assert saved["device_id"] == "phone-2"


def test_an_older_edit_loses_and_the_server_copy_is_kept(client):
    one(client, make(minutes=10, payload={"v": "newer"}))
    stored = one(client, make(minutes=5, payload={"v": "older"}))
    assert (stored.kind, stored.code) == ("conflict", "newer_on_server")
    assert json.loads(row(client)["payload"]) == {"v": "newer"}
    assert row(client)["updated_at"] == stamp(10)


def test_two_different_versions_with_the_same_time_keep_the_server_copy(client):
    one(client, make(minutes=5, payload={"v": 1}))
    stored = one(client, make(minutes=5, payload={"v": 2}))
    assert (stored.kind, stored.code) == ("conflict", "same_time_different")
    assert json.loads(row(client)["payload"]) == {"v": 1}


def test_an_entry_already_in_the_erp_is_locked(client):
    one(client, make(minutes=0))
    assert inbox.mark_results(client, ADMIN, [("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "posted", "PP-000012")]) == 1
    again = one(client, make(minutes=0))  # the phone never heard back and sends the very same entry
    assert (again.kind, again.status, again.posted_ref) == ("synced", "posted", "PP-000012")
    for minutes in (1, -1):  # newer or older: either way the ERP's record is final
        edit = one(client, make(minutes=minutes, payload={"v": "changed"}))
        assert (edit.kind, edit.code, edit.posted_ref) == ("conflict", "already_posted", "PP-000012")
        assert "PP-000012" in edit.message
    saved = row(client)
    assert saved["status"] == "posted" and saved["updated_at"] == stamp(0)
    assert json.loads(saved["payload"]) == {"party_name": "Example Supplier", "amount_minor": 125050}


def test_a_rejected_entry_can_be_fixed_and_sent_again_but_a_plain_resend_changes_nothing(client):
    one(client, make(minutes=0))
    inbox.mark_results(client, ADMIN, [("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "rejected", "The amount must be more than zero.")])
    resend = one(client, make(minutes=0))
    assert (resend.kind, resend.status, resend.note) == ("synced", "rejected", "The amount must be more than zero.")
    assert row(client)["status"] == "rejected"
    fixed = one(client, make(minutes=3, payload={"party_name": "Fixed", "amount_minor": 500}))
    assert (fixed.kind, fixed.status) == ("synced", "pending")
    saved = row(client)
    assert saved["status"] == "pending" and saved["status_note"] is None


def test_nobody_can_touch_another_users_entry(client):
    one(client, make(minutes=0, payload={"v": "admin's"}), user=ADMIN)
    for minutes in (0, 5, -5):
        stolen = one(client, make(minutes=minutes, payload={"v": "clerk's"}), user=CLERK)
        assert (stolen.kind, stolen.code) == ("conflict", "not_yours")
        assert "admin" not in stolen.message.lower() and "7" not in stolen.message  # nothing about the owner
    saved = row(client)
    assert saved["created_by"] == ADMIN and json.loads(saved["payload"]) == {"v": "admin's"}


def test_an_id_cannot_change_its_kind_of_entry(client):
    one(client, make(minutes=0))
    client.execute("UPDATE sync_inbox SET entity_type = 'other_kind'")
    stored = one(client, make(minutes=5, payload={"v": "from the phone"}))
    assert (stored.kind, stored.code) == ("conflict", "type_mismatch")
    saved = row(client)
    assert saved["entity_type"] == "other_kind" and saved["updated_at"] == stamp(0)  # nothing was overwritten
    assert json.loads(saved["payload"]) == {"party_name": "Example Supplier", "amount_minor": 125050}


def test_deleting_on_the_phone_only_marks_the_row(client):
    one(client, make(minutes=0))
    stored = one(client, make(minutes=4, deleted=4))
    assert (stored.kind, stored.status) == ("synced", "pending")
    saved = row(client)
    assert saved["deleted_at"] == stamp(4) and count(client) == 1


def test_a_batch_keeps_its_order_and_each_entry_is_judged_alone(client):
    one(client, make("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", minutes=10))  # will beat the older edit below
    batch = [
        make("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", minutes=1),
        make("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", minutes=2, payload={"v": "older"}),
        make("cccccccc-cccc-4ccc-8ccc-cccccccccccc", minutes=3),
    ]
    stored = inbox.store_records(client, ADMIN, None, batch)
    assert [(s.client_uuid[0], s.kind) for s in stored] == [("a", "synced"), ("b", "conflict"), ("c", "synced")]
    assert count(client) == 3
    assert row(client)["device_id"] is None


def test_an_empty_batch_does_nothing(client):
    assert inbox.store_records(client, ADMIN, "phone", []) == []
    assert client.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='sync_inbox'").scalar() == 0  # not even the table


def test_a_database_without_the_table_heals_itself_on_the_first_save(client):
    assert client.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='sync_inbox'").scalar() == 0
    assert one(client, make()).kind == "synced"
    assert inbox.pending_for(client, ADMIN)[0].client_uuid == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    client.execute("DROP TABLE sync_inbox")  # emptied or re-created while the server runs
    assert inbox.pending_for(client, ADMIN) == []
    assert one(client, make()).kind == "synced"


def test_one_entry_the_database_refuses_does_not_stop_the_others(client):
    good = make("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    broken = inbox.Record("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "payment_promise", {}, "this is not json", stamp(0), stamp(0), None)
    last = make("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    stored = inbox.store_records(client, ADMIN, None, [good, broken, last])
    assert [s.kind for s in stored] == ["synced", "error", "synced"]
    assert stored[1].retry is True and stored[1].code == "turso_error"
    assert "json" not in stored[1].message.lower()  # no database wording for the phone user
    assert count(client) == 2


# ---------------------------------------------------- round trips (https) ----
def test_a_whole_batch_costs_one_round_trip(fake):
    http = db.TursoClient(fake.url, TOKEN)
    batch = [make(f"{i:08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa", minutes=i) for i in range(1, 11)]
    before = len(fake.requests_seen)
    stored = inbox.store_records(http, ADMIN, "phone", batch)
    assert len(fake.requests_seen) - before == 1
    assert [s.kind for s in stored] == ["synced"] * 10
    before = len(fake.requests_seen)
    assert len(inbox.pending_for(http, ADMIN)) == 10
    assert len(fake.requests_seen) - before == 1
    before = len(fake.requests_seen)
    inbox.mark_results(http, ADMIN, [(r.client_uuid, "posted", f"PP-{i:06d}") for i, r in enumerate(batch)])
    assert len(fake.requests_seen) - before == 1


def test_a_network_failure_is_raised_not_hidden(fake):
    http = db.TursoClient(fake.url, TOKEN)
    fake.stop()
    with pytest.raises(db.TursoConnectionError):
        inbox.store_records(http, ADMIN, None, [make()])
    with pytest.raises(db.TursoConnectionError):
        inbox.pending_for(http, ADMIN)


# =========================================================== the queue ====
def test_pending_lists_only_this_users_waiting_entries_oldest_first(client):
    inbox.store_records(
        client,
        ADMIN,
        None,
        [make(f"{i:08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa", minutes=i, payload={"n": i}) for i in (3, 1, 2)],
    )
    one(client, make("dddddddd-dddd-4ddd-8ddd-dddddddddddd", minutes=1), user=CLERK)
    inbox.mark_results(client, ADMIN, [("00000001-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "posted", "PP-000001")])
    entries = inbox.pending_for(client, ADMIN)
    assert [e.payload["n"] for e in entries] == [3, 2]  # saved order; the posted one and the clerk's are not here
    assert entries[0].entity_type == "payment_promise" and entries[0].updated_at == stamp(3) and entries[0].deleted_at is None
    assert [e.client_uuid[0] for e in inbox.pending_for(client, CLERK)] == ["d"]
    assert len(inbox.pending_for(client, ADMIN, limit=1)) == 1


def test_a_deleted_entry_is_listed_so_the_post_step_can_close_it(client):
    one(client, make(minutes=0, deleted=0))
    assert inbox.pending_for(client, ADMIN)[0].deleted_at == stamp(0)


def test_the_verdicts_are_written_once_and_only_for_the_owner(client):
    a, b, c, d = (f"{x * 8}-{x * 4}-4{x * 3}-8{x * 3}-{x * 12}" for x in "abcd")
    for uuid in (a, b, c, d):
        one(client, make(uuid, minutes=1))
    assert inbox.mark_results(client, ADMIN, [(a, "posted", "PP-000009"), (b, "rejected", "x" * 900)]) == 2
    posted = row(client, a)
    assert (posted["status"], posted["posted_ref"], posted["status_note"]) == ("posted", "PP-000009", None)
    assert abs((inbox.parse_time(posted["posted_at"]) - inbox.utc_now()).total_seconds()) < 60  # the strict UTC format, and just now
    rejected = row(client, b)
    assert rejected["status"] == "rejected" and len(rejected["status_note"]) == inbox.MAX_NOTE and rejected["posted_ref"] is None

    # a second verdict never overwrites the first, whichever kind it is
    for verdict_row in ((a, "rejected", "too late"), (a, "posted", "PP-000099"), (b, "posted", "PP-000010"), (b, "rejected", "again")):
        assert inbox.mark_results(client, ADMIN, [verdict_row]) == 0, verdict_row
    assert (row(client, a)["status"], row(client, a)["posted_ref"]) == ("posted", "PP-000009")
    assert (row(client, b)["status"], row(client, b)["posted_ref"]) == ("rejected", None)

    # another user's verdict is ignored, whichever kind it is
    assert inbox.mark_results(client, CLERK, [(c, "posted", "PP-000011")]) == 0
    assert inbox.mark_results(client, CLERK, [(d, "rejected", "not yours")]) == 0
    assert (row(client, c)["status"], row(client, d)["status"]) == ("pending", "pending")

    # the owner's own verdicts do go through
    assert inbox.mark_results(client, ADMIN, [(c, "posted", "PP-000012"), (d, "rejected", "fine")]) == 2
    assert inbox.mark_results(client, ADMIN, []) == 0
