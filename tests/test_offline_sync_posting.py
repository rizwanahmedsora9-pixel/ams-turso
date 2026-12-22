"""Offline sync, step 4: the post step (posting.py) with stand-in handlers.

No ERP is needed here: the handlers are small fakes, so every branch of the post
step is reachable - added, refused, crashed, busy, deleted on the phone, unknown
kind, nonsense answer, other users' entries, batch limit, Turso failing.
Each test runs on both database clients (local file and the https client).
"""
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from blueprints.offline_sync import db, inbox, posting
from blueprints.offline_sync.handlers import HANDLERS, Posted, Rejected
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso

TOKEN = "test-token"
NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
ADMIN = SimpleNamespace(id=7, username="admin")
CLERK = SimpleNamespace(id=8, username="clerk")
A, B, C, D = (f"{x * 8}-{x * 4}-4{x * 3}-8{x * 3}-{x * 12}" for x in "abcd")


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


def queue(client, *uuids, user=ADMIN, kind="payment_promise", deleted=False):
    """Put entries in the Turso table, exactly as /api/sync would (kind may be one the server does not know)."""
    stamp = inbox.format_time(NOW)
    records = []
    for uuid in uuids:
        payload = {"n": uuid[0]}
        records.append(inbox.Record(uuid, kind, payload, inbox.canonical_json(payload), stamp, stamp, stamp if deleted else None))
    stored = inbox.store_records(client, user.id, "phone", records)
    assert [s.kind for s in stored] == ["synced"] * len(uuids)


def status(client, uuid):
    row = client.execute("SELECT status, posted_ref, status_note FROM sync_inbox WHERE client_uuid = ?", [uuid]).rows[0]
    return tuple(row)


class Recorder:
    """A fake handler: remembers what it was asked and answers from a script."""

    def __init__(self, script=None):
        self.script = script or {}
        self.calls = []

    def __call__(self, entry, user):
        self.calls.append((entry.client_uuid, user.username))
        answer = self.script.get(entry.client_uuid, Posted("PP-" + entry.client_uuid[:6]))
        if isinstance(answer, BaseException):
            raise answer
        return answer


def busy():
    return OperationalError("COMMIT", {}, Exception("database is locked"))


# ===================================================== the normal cases ====
def test_added_and_refused_entries_are_both_written_back_to_turso(client):
    queue(client, A, B)
    handler = Recorder({A: Posted("PP-000001"), B: Rejected("The amount must be more than zero.")})
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert report.results == [
        {"client_uuid": A, "status": "posted", "posted_ref": "PP-000001", "note": None},
        {"client_uuid": B, "status": "rejected", "posted_ref": None, "note": "The amount must be more than zero."},
    ]
    assert report.status_saved is True and report.failed == []
    assert status(client, A) == ("posted", "PP-000001", None)
    assert status(client, B) == ("rejected", None, "The amount must be more than zero.")
    assert handler.calls == [(A, "admin"), (B, "admin")]  # oldest first, with the signed-in user


def test_a_second_run_has_nothing_left_to_do_and_calls_no_handler(client):
    queue(client, A)
    handler = Recorder()
    posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    again = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert again.results == [] and len(handler.calls) == 1


def test_only_the_signed_in_users_entries_are_added(client):
    queue(client, A, user=ADMIN)
    queue(client, B, user=CLERK)
    handler = Recorder()
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert [r["client_uuid"] for r in report.results] == [A]
    assert status(client, B)[0] == "pending"


def test_one_request_adds_at_most_the_limit_and_the_rest_waits_for_the_next(client):
    uuids = [f"{i:08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa" for i in range(1, 6)]
    queue(client, *uuids)
    handler = Recorder()
    seen = []
    for _ in range(3):
        seen.append([r["client_uuid"] for r in posting.post_pending(client, ADMIN, limit=2, handlers={"payment_promise": handler}).results])
    assert seen == [uuids[:2], uuids[2:4], uuids[4:]]


def test_the_real_registry_knows_the_pilot_and_nothing_else_yet():
    assert list(HANDLERS) == ["payment_promise"] and callable(HANDLERS["payment_promise"])


# ================================================= entries nobody can add ====
def test_an_entry_deleted_on_the_phone_is_closed_without_asking_a_handler(client):
    queue(client, A, deleted=True)
    handler = Recorder()
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert handler.calls == []
    assert report.results[0]["status"] == "rejected" and "deleted" in report.results[0]["note"].lower()
    assert status(client, A)[0] == "rejected"


def test_an_entry_of_a_kind_the_server_cannot_add_is_closed_not_stuck(client):
    queue(client, A, kind="stock_count")
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": Recorder()})
    assert report.results[0]["status"] == "rejected" and "cannot add" in report.results[0]["note"]
    assert status(client, A)[0] == "rejected"


@pytest.mark.parametrize("answer", [None, "ok", 12, {"ref": "PP-1"}, ("posted", "PP-1")])
def test_a_handler_that_answers_nonsense_leaves_the_entry_pending(client, answer, caplog):
    queue(client, A)
    with caplog.at_level(logging.ERROR, logger="offline_sync"):
        report = posting.post_pending(client, ADMIN, handlers={"payment_promise": Recorder({A: answer})})
    assert report.failed == [A] and report.results[0]["status"] == "pending"
    assert status(client, A)[0] == "pending"
    assert any("unusable answer" in r.getMessage() for r in caplog.records)


# ================================================================ crashes ====
def test_a_crash_leaves_that_entry_pending_rolls_back_and_the_others_still_go_through(client, monkeypatch, caplog):
    queue(client, A, B, C)
    rolled_back = []
    monkeypatch.setattr(posting, "_rollback", lambda: rolled_back.append(1))
    handler = Recorder({B: RuntimeError("secret internal detail")})
    with caplog.at_level(logging.ERROR, logger="offline_sync"):
        report = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert [r["status"] for r in report.results] == ["posted", "pending", "posted"]
    assert report.failed == [B] and rolled_back == [1]
    assert [status(client, u)[0] for u in (A, B, C)] == ["posted", "pending", "posted"]
    assert B in caplog.text and "RuntimeError" in caplog.text  # the operator can find it
    assert "secret internal detail" not in report.results[1]["note"]  # but the phone is not told internals


def test_a_crashed_entry_is_tried_again_by_the_next_run(client):
    queue(client, A)
    flaky = Recorder({A: RuntimeError("boom")})
    assert posting.post_pending(client, ADMIN, handlers={"payment_promise": flaky}).failed == [A]
    flaky.script = {}  # whatever was wrong is fixed
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": flaky})
    assert report.results[0]["status"] == "posted" and status(client, A)[0] == "posted"


# ============================================================ busy database ====
def test_a_busy_erp_database_goes_up_so_the_erps_own_wrapper_can_rerun_the_request(client, monkeypatch):
    queue(client, A, B)
    monkeypatch.setattr(posting, "_rollback", lambda: None)
    handler = Recorder({A: Posted("PP-000001"), B: busy()})
    with pytest.raises(OperationalError):
        posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert [status(client, u)[0] for u in (A, B)] == ["pending", "pending"]  # nothing half-written in Turso

    # the wrapper runs the request again: A is recognised (same number), B now goes through
    handler.script = {A: Posted("PP-000001")}
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": handler})
    assert [(r["client_uuid"], r["status"], r["posted_ref"]) for r in report.results] == [(A, "posted", "PP-000001"), (B, "posted", "PP-" + B[:6])]
    assert [status(client, u)[0] for u in (A, B)] == ["posted", "posted"]


def test_other_database_errors_are_not_mistaken_for_a_busy_one(client, monkeypatch):
    queue(client, A)
    monkeypatch.setattr(posting, "_rollback", lambda: None)
    error = OperationalError("INSERT", {}, Exception("no such table: payment_promise"))
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": Recorder({A: error})})
    assert report.failed == [A] and status(client, A)[0] == "pending"


# ================================================================= Turso ====
def test_if_the_verdicts_cannot_be_written_the_report_says_so_and_nothing_is_lost(client, monkeypatch):
    queue(client, A)

    def unreachable(*args, **kwargs):
        raise db.TursoConnectionError("Turso dropped the line")

    monkeypatch.setattr(inbox, "mark_results", unreachable)
    report = posting.post_pending(client, ADMIN, handlers={"payment_promise": Recorder({A: Posted("PP-000001")})})
    assert report.status_saved is False
    assert report.results[0]["status"] == "posted"  # the ERP record exists; the phone is told so
    assert status(client, A)[0] == "pending"  # and Turso is brought up to date by the next run


def test_if_the_waiting_list_cannot_be_read_the_error_goes_up(fake):
    http = db.TursoClient(fake.url, TOKEN)
    fake.stop()
    with pytest.raises(db.TursoConnectionError):
        posting.post_pending(http, ADMIN, handlers={"payment_promise": Recorder()})


def test_asking_turso_costs_one_round_trip_and_telling_it_the_verdicts_one_more(fake):
    http = db.TursoClient(fake.url, TOKEN)
    queue(http, A, B, C, D)
    before = len(fake.requests_seen)
    posting.post_pending(http, ADMIN, handlers={"payment_promise": Recorder()})
    assert len(fake.requests_seen) - before == 2
    before = len(fake.requests_seen)
    posting.post_pending(http, ADMIN, handlers={"payment_promise": Recorder()})  # nothing waiting: only the question
    assert len(fake.requests_seen) - before == 1


def test_result_dict_has_the_four_keys_the_phone_reads():
    assert posting.result_dict(A, "posted", "PP-000001") == {"client_uuid": A, "status": "posted", "posted_ref": "PP-000001", "note": None}
    assert set(posting.result_dict(A, "pending", note="x")) == {"client_uuid", "status", "posted_ref", "note"}
