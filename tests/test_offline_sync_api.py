"""Offline sync, step 4: POST /api/sync and GET /api/sync/hello, end to end.

The real ERP (login, CSRF, permissions, audit, busy-retry) talks to a fake Turso
server over real HTTP, exactly as it will on PythonAnywhere.  What is checked:
the answer's shape (synced_uuids / conflicts / errors / results), that sending
the same entry again never adds a second promise, that a failing Turso or ERP
never loses an entry, and that no secret ever appears in an answer.
"""
import contextlib
import uuid as uuidlib
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

from blueprints.offline_sync import db as turso_db
from blueprints.offline_sync import inbox
from blueprints.offline_sync.handlers import HANDLERS
from offline_sync_fake_turso import FakeTurso

TOKEN = "fake-turso-token-for-tests-0123456789"
PK = timezone(timedelta(hours=5))
ENV_NAMES = ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "OFFLINE_SYNC_LOCAL_DB", "OFFLINE_SYNC_HTTP_TIMEOUT")


# ------------------------------------------------------------- fixtures ----
@pytest.fixture(scope="module")
def app(tmp_path_factory):
    from app import create_app
    from models import User, db

    tmp_path = tmp_path_factory.mktemp("offline_sync_api")
    patch = pytest.MonkeyPatch()
    try:
        for name in ENV_NAMES:
            patch.delenv(name, raising=False)
        patch.setenv("NO_PROXY", "127.0.0.1,localhost")  # a proxy on the developer's machine must not catch the fake
        patch.setenv("no_proxy", "127.0.0.1,localhost")
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-api-tests")
        patch.setenv("DEFAULT_ADMIN_USER", "SyncAdmin")
        patch.setenv("DEFAULT_ADMIN_PASSWORD", "sync-admin-pass-1")
        flask_app = create_app(
            {
                "TESTING": True,
                "INSTANCE_PATH": tmp_path / "instance",
                "ENABLE_BACKGROUND_WORKERS": False,
                "DAILY_BACKUP_SCHEDULER": False,
                "SESSION_COOKIE_SECURE": False,
            }
        )
        assert not flask_app.config.get("AMS_BOOTSTRAP_ERROR")
        with flask_app.app_context():
            for name, mode in (("SyncClerk", "read_write"), ("SyncViewer", "read_only")):
                db.session.add(
                    User(username=name, password_hash=generate_password_hash("user-pass-1"), role="user", status="active", access_mode=mode)
                )
            db.session.commit()
        yield flask_app
    finally:
        patch.undo()


def signed_in(app, username, password):
    web = app.test_client()
    assert web.post("/login", data={"username": username, "password": password}).status_code in (200, 302)
    return web


@pytest.fixture(scope="module")
def admin(app):
    return signed_in(app, "SyncAdmin", "sync-admin-pass-1")


@pytest.fixture(scope="module")
def clerk(app):
    return signed_in(app, "SyncClerk", "user-pass-1")


@pytest.fixture(scope="module")
def viewer(app):
    return signed_in(app, "SyncViewer", "user-pass-1")


@pytest.fixture
def turso(tmp_path, monkeypatch):
    """A fake Turso, and the two settings that point the ERP at it."""
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        monkeypatch.setenv("TURSO_DATABASE_URL", server.url)
        monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)
        yield server


def user_id(app, username):
    from models import User

    with app.app_context():
        return User.query.filter_by(username=username).first().id


# -------------------------------------------------------------- helpers ----
def new_uuid():
    return str(uuidlib.uuid4())


def at(minutes=0):
    return inbox.format_time(datetime.now(timezone.utc) + timedelta(minutes=minutes))


def promise(uuid=None, minutes=0, **payload):
    data = {
        "party_name": "Example Supplier",
        "party_type": "Supplier",
        "amount_minor": 125050,
        "due_at": (datetime.now(PK) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
        "note": "Invoice promise",
    }
    data.update(payload)
    return {
        "client_uuid": uuid or new_uuid(),
        "entity_type": "payment_promise",
        "payload": data,
        "created_at": at(minutes),
        "updated_at": at(minutes),
        "deleted_at": None,
    }


def sync(web, *records, **extra):
    body = {"device_id": "phone-1", "records": list(records)}
    body.update(extra)
    return web.post("/api/sync", json=body)


def turso_row(server, uuid):
    with contextlib.closing(server.db()) as con:
        con.row_factory = lambda cur, row: dict(zip([c[0] for c in cur.description], row))
        return con.execute("SELECT * FROM sync_inbox WHERE client_uuid = ?", (uuid,)).fetchone()


def promises_for(app, uuid):
    from models import PaymentPromiseEvent

    with app.app_context():
        return PaymentPromiseEvent.query.filter(PaymentPromiseEvent.detail.contains(f"offline ref {uuid}")).count()


def verdict(response, uuid):
    return next(r for r in response.get_json()["results"] if r["client_uuid"] == uuid)


# ================================================================ hello ====
def test_hello_needs_a_login_and_says_so_in_json(app):
    response = app.test_client().get("/api/sync/hello")
    assert response.status_code == 401 and response.is_json
    body = response.get_json()
    assert body["ok"] is False and body["code"] == "not_signed_in"
    assert response.headers["Cache-Control"] == "no-store"


def test_hello_tells_who_you_are_gives_a_form_token_and_the_server_time(admin, turso):
    body = admin.get("/api/sync/hello").get_json()
    assert body["ok"] is True and body["sync_enabled"] is True
    assert body["user"]["username"] == "SyncAdmin" and body["user"]["role"] in ("admin", "root")
    assert isinstance(body["csrf_token"], str) and len(body["csrf_token"]) >= 20
    assert abs((inbox.parse_time(body["server_time"]) - inbox.utc_now()).total_seconds()) < 60


def test_hello_says_when_sync_is_not_set_up(admin):
    body = admin.get("/api/sync/hello").get_json()
    assert body["ok"] is True and body["sync_enabled"] is False


def test_hello_does_not_touch_turso(admin, turso):
    admin.get("/api/sync/hello")
    assert turso.requests_seen == []


# ======================================================= the front door ====
def test_the_form_token_from_hello_opens_the_door_and_a_wrong_one_does_not(app, admin, turso, monkeypatch):
    monkeypatch.setitem(app.config, "AMS_CSRF_ALWAYS", True)  # tests normally skip the ERP's CSRF check
    token = admin.get("/api/sync/hello").get_json()["csrf_token"]
    refused = admin.post("/api/sync", json={"records": []})
    assert refused.status_code == 400
    assert admin.post("/api/sync", json={"records": []}, headers={"X-CSRF-Token": "not-the-token"}).status_code == 400
    ok = admin.post("/api/sync", json={"records": []}, headers={"X-CSRF-Token": token})
    assert ok.status_code == 200 and ok.get_json()["ok"] is True


def test_a_signed_out_phone_gets_401_in_the_same_shape(app, turso):
    response = sync(app.test_client(), promise())
    assert response.status_code == 401
    body = response.get_json()
    assert (body["ok"], body["code"], body["synced_uuids"], body["conflicts"], body["errors"]) == (False, "not_signed_in", [], [], [])
    assert turso.requests_seen == []


def test_a_read_only_account_is_stopped_by_the_erps_own_rule(viewer, turso):
    response = sync(viewer, promise())
    assert response.status_code == 403 and "READ-ONLY" in response.get_json()["error"]
    assert turso.requests_seen == []


@pytest.mark.parametrize(
    "send",
    [
        lambda web: web.post("/api/sync", data="records=1"),
        lambda web: web.post("/api/sync", data="{broken", content_type="application/json"),
        lambda web: web.post("/api/sync", json=["a", "list"]),
        lambda web: web.post("/api/sync", json={"device_id": "x"}),
        lambda web: web.post("/api/sync", json={"records": "nope"}),
        lambda web: web.post("/api/sync", json={"records": {"a": 1}}),
    ],
)
def test_a_request_that_is_not_a_list_of_entries_is_a_clean_400(admin, turso, send):
    response = send(admin)
    assert response.status_code == 400
    body = response.get_json()
    assert body["ok"] is False and body["code"] == "bad_request"
    assert turso.requests_seen == []


def test_too_many_entries_in_one_request_are_refused(admin, turso):
    records = [promise() for _ in range(26)]
    response = sync(admin, *records)
    assert response.status_code == 400 and response.get_json()["code"] == "too_many_records"
    assert turso.requests_seen == []
    assert sync(admin, *records[:25]).status_code == 200  # exactly 25 is fine


def test_a_huge_body_is_refused(admin, turso):
    response = sync(admin, promise(note="x" * 300_000))
    assert response.status_code == 413 and response.get_json()["code"] == "too_large"
    assert turso.requests_seen == []


# ============================================================ happy path ====
def test_a_promise_typed_offline_arrives_and_becomes_a_real_promise(app, admin, turso):
    from models import PaymentPromise, PaymentPromiseEvent

    entry = promise()
    response = sync(admin, entry)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["ok"] is True
    assert body["synced_uuids"] == [entry["client_uuid"]] and body["conflicts"] == [] and body["errors"] == []
    result = verdict(response, entry["client_uuid"])
    assert result["status"] == "posted" and result["posted_ref"].startswith("PP-") and result["note"] is None
    assert abs((inbox.parse_time(body["server_time"]) - inbox.utc_now()).total_seconds()) < 60

    saved = turso_row(turso, entry["client_uuid"])
    assert (saved["status"], saved["posted_ref"], saved["status_note"]) == ("posted", result["posted_ref"], None)
    assert saved["created_by"] == user_id(app, "SyncAdmin") and saved["device_id"] == "phone-1"
    assert saved["posted_at"].endswith("Z")

    with app.app_context():
        row = PaymentPromise.query.get(int(result["posted_ref"][3:]))
        assert row is not None and row.created_by == "SyncAdmin" and str(row.amount) == "1250.50"
        events = PaymentPromiseEvent.query.filter_by(promise_id=row.id).all()
        assert [e.action for e in events] == ["CREATED"]


def test_sending_the_same_entry_again_adds_nothing(app, admin, turso):
    entry = promise()
    first = sync(admin, entry)
    again = sync(admin, entry)
    assert again.status_code == 200
    assert again.get_json()["synced_uuids"] == [entry["client_uuid"]]
    assert verdict(again, entry["client_uuid"]) == verdict(first, entry["client_uuid"])
    assert promises_for(app, entry["client_uuid"]) == 1
    with contextlib.closing(turso.db()) as con:
        assert con.execute("SELECT COUNT(*) FROM sync_inbox").fetchone()[0] == 1


def test_one_request_can_carry_several_entries_and_each_gets_its_own_verdict(app, admin, turso):
    entries = [promise(), promise(party_name="Second"), promise(amount_minor=0)]
    response = sync(admin, *entries)
    body = response.get_json()
    assert body["synced_uuids"] == [e["client_uuid"] for e in entries]  # the rejected one is also safe in Turso
    assert [verdict(response, e["client_uuid"])["status"] for e in entries] == ["posted", "posted", "rejected"]
    assert "amount" in verdict(response, entries[2]["client_uuid"])["note"].lower()
    assert turso_row(turso, entries[2]["client_uuid"])["status"] == "rejected"


def test_the_whole_exchange_costs_three_round_trips_to_turso(admin, turso):
    sync(admin, promise(), promise(), promise())
    assert len(turso.requests_seen) == 3  # save + read waiting list + write verdicts
    before = len(turso.requests_seen)
    sync(admin)  # nothing sent and nothing waiting
    assert len(turso.requests_seen) - before == 1


# ======================================================= rejected entries ====
def test_a_non_admin_entry_is_kept_but_rejected_with_the_reason(app, clerk, turso):
    entry = promise()
    response = sync(clerk, entry)
    assert response.status_code == 200 and response.get_json()["synced_uuids"] == [entry["client_uuid"]]
    result = verdict(response, entry["client_uuid"])
    assert result["status"] == "rejected" and "admin" in result["note"].lower()
    assert turso_row(turso, entry["client_uuid"])["status"] == "rejected"
    assert promises_for(app, entry["client_uuid"]) == 0


def test_a_rejected_entry_can_be_fixed_and_sent_again(app, admin, turso):
    entry = promise(amount_minor=0)
    assert verdict(sync(admin, entry), entry["client_uuid"])["status"] == "rejected"
    assert verdict(sync(admin, entry), entry["client_uuid"])["status"] == "rejected"  # a plain resend: same verdict, no new attempt
    fixed = promise(uuid=entry["client_uuid"], minutes=2, amount_minor=99900)
    result = verdict(sync(admin, fixed), entry["client_uuid"])
    assert result["status"] == "posted"
    assert promises_for(app, entry["client_uuid"]) == 1
    saved = turso_row(turso, entry["client_uuid"])
    assert saved["status"] == "posted" and saved["status_note"] is None


def test_an_entry_deleted_on_the_phone_before_it_was_added_is_never_added(app, admin, turso):
    entry = dict(promise(), deleted_at=at())
    response = sync(admin, entry)
    assert response.get_json()["synced_uuids"] == [entry["client_uuid"]]  # the deletion itself is kept in Turso
    result = verdict(response, entry["client_uuid"])
    assert result["status"] == "rejected" and "deleted" in result["note"].lower()
    saved = turso_row(turso, entry["client_uuid"])
    assert saved["status"] == "rejected" and saved["deleted_at"] is not None
    assert promises_for(app, entry["client_uuid"]) == 0


# =============================================================== conflicts ====
def test_once_in_the_erp_the_entry_is_locked_against_phone_edits(app, admin, turso):
    entry = promise()
    ref = verdict(sync(admin, entry), entry["client_uuid"])["posted_ref"]
    for minutes in (5, -5):
        edit = promise(uuid=entry["client_uuid"], minutes=minutes, party_name="Changed on the phone")
        body = sync(admin, edit).get_json()
        assert body["synced_uuids"] == []
        assert [(c["client_uuid"], c["code"]) for c in body["conflicts"]] == [(entry["client_uuid"], "already_posted")]
        assert ref in body["conflicts"][0]["message"]
    assert promises_for(app, entry["client_uuid"]) == 1
    with app.app_context():
        from models import PaymentPromise

        assert PaymentPromise.query.get(int(ref[3:])).party_name == "Example Supplier"


def test_an_older_edit_loses_to_what_the_server_already_has(admin, turso):
    entry = promise(minutes=10, amount_minor=0)  # rejected, so it is still editable
    sync(admin, entry)
    older = promise(uuid=entry["client_uuid"], minutes=5, amount_minor=500)
    body = sync(admin, older).get_json()
    assert [c["code"] for c in body["conflicts"]] == ["newer_on_server"] and body["synced_uuids"] == []
    assert turso_row(turso, entry["client_uuid"])["status"] == "rejected"


def test_nobody_can_overwrite_someone_elses_entry(app, admin, clerk, turso):
    entry = promise()
    sync(admin, entry)
    taken = promise(uuid=entry["client_uuid"], minutes=5, party_name="Hijacked")
    body = sync(clerk, taken).get_json()
    assert [c["code"] for c in body["conflicts"]] == ["not_yours"]
    assert turso_row(turso, entry["client_uuid"])["created_by"] == user_id(app, "SyncAdmin")


def test_two_copies_of_one_id_in_a_request_count_once_and_the_later_wins(app, admin, turso):
    uuid = new_uuid()
    first = promise(uuid=uuid, minutes=1, party_name="Earlier copy", amount_minor=0)
    second = promise(uuid=uuid, minutes=2, party_name="Later copy")
    response = sync(admin, first, second)
    assert response.get_json()["synced_uuids"] == [uuid]
    assert verdict(response, uuid)["status"] == "posted"
    with app.app_context():
        from models import PaymentPromise, PaymentPromiseEvent

        event = PaymentPromiseEvent.query.filter(PaymentPromiseEvent.detail.contains(uuid)).one()
        assert PaymentPromise.query.get(event.promise_id).party_name == "Later copy"


# ============================================================ damaged ones ====
def test_a_damaged_entry_is_refused_alone_and_the_good_one_still_goes_through(admin, turso):
    good = promise()
    bad_type = dict(promise(), entity_type="invoice")
    no_payload = dict(promise(), payload="text")
    response = sync(admin, good, bad_type, no_payload, "not even an object", {"client_uuid": "<script>alert(1)</script>"})
    body = response.get_json()
    assert response.status_code == 200 and body["synced_uuids"] == [good["client_uuid"]]
    assert sorted(e["code"] for e in body["errors"]) == ["invalid_record"] * 3 + ["unknown_type"]
    assert all(e["retry"] is False for e in body["errors"])
    hints = [e["client_uuid"] for e in body["errors"]]
    assert bad_type["client_uuid"] in hints and no_payload["client_uuid"] in hints
    assert "<script>" not in response.get_data(as_text=True)  # an arbitrary id is never echoed back


def test_a_phone_with_a_clock_a_week_ahead_is_told_to_fix_it(admin, turso):
    entry = promise(minutes=7 * 24 * 60)
    body = sync(admin, entry).get_json()
    assert body["synced_uuids"] == [] and [e["code"] for e in body["errors"]] == ["clock_wrong"]
    assert "clock" in body["errors"][0]["message"].lower() and body["errors"][0]["retry"] is False


def test_the_device_name_is_cleaned_up(admin, turso):
    first, second, third = promise(), promise(), promise()
    sync(admin, first, device_id="  Ali's phone\n" + "x" * 100)
    sync(admin, second, device_id=12345)
    sync(admin, third, device_id="")
    assert turso_row(turso, first["client_uuid"])["device_id"].startswith("Ali's phone") and len(turso_row(turso, first["client_uuid"])["device_id"]) == 64
    assert turso_row(turso, second["client_uuid"])["device_id"] is None
    assert turso_row(turso, third["client_uuid"])["device_id"] is None


# ================================================= when Turso is not there ====
def test_when_the_add_on_is_not_set_up_the_phone_keeps_its_entries(admin):
    entry = promise()
    response = sync(admin, entry)
    body = response.get_json()
    assert response.status_code == 503 and body["ok"] is False and body["code"] == "sync_not_configured"
    assert body["synced_uuids"] == [] and body["conflicts"] == []
    assert [(e["client_uuid"], e["retry"]) for e in body["errors"]] == [(entry["client_uuid"], True)]


def test_when_turso_cannot_be_reached_every_entry_stays_on_the_phone(admin, turso):
    turso.stop()
    entries = [promise(), promise()]
    response = sync(admin, *entries)
    body = response.get_json()
    assert response.status_code == 503 and body["code"] == "turso_unavailable"
    assert body["synced_uuids"] == [] and {e["client_uuid"] for e in body["errors"]} == {e["client_uuid"] for e in entries}
    assert all(e["retry"] is True for e in body["errors"])
    assert "safe on this device" in body["error"]


def test_when_turso_refuses_the_token_the_phone_is_told_nothing_about_it(app, admin, tmp_path, monkeypatch):
    with FakeTurso(tmp_path / "other.db", token="a-different-token") as server:
        monkeypatch.setenv("TURSO_DATABASE_URL", server.url)
        monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)
        response = sync(admin, promise())
    text = response.get_data(as_text=True)
    assert response.status_code == 503 and response.get_json()["code"] == "turso_unavailable"
    assert TOKEN not in text and server.url not in text and "127.0.0.1" not in text


def test_no_answer_ever_contains_the_turso_address_or_token(admin, turso):
    texts = [
        sync(admin, promise()).get_data(as_text=True),
        sync(admin, promise(amount_minor=0)).get_data(as_text=True),
        admin.get("/api/sync/hello").get_data(as_text=True),
    ]
    turso.stop()
    texts.append(sync(admin, promise()).get_data(as_text=True))
    for text in texts:
        assert TOKEN not in text and turso.url not in text and str(turso.port) not in text


# ============================================ nothing is lost, nothing twice ====
def test_leftovers_from_an_earlier_request_are_added_on_the_next_one(app, admin, turso):
    sync(admin)  # makes the table
    uuid = new_uuid()
    with contextlib.closing(turso.db()) as con:  # an entry that reached Turso but was never added to the ERP
        con.execute(
            "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (
                uuid,
                "payment_promise",
                '{"amount_minor":5000,"due_at":"%s","note":"","party_name":"Leftover","party_type":"Party"}'
                % (datetime.now(PK) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
                user_id(app, "SyncAdmin"),
                at(), at(),
            ),
        )
        con.commit()
    response = sync(admin)  # the phone has nothing new to say
    assert response.get_json()["synced_uuids"] == []
    assert verdict(response, uuid)["status"] == "posted"
    assert turso_row(turso, uuid)["status"] == "posted" and promises_for(app, uuid) == 1


def test_a_crash_in_the_erp_step_loses_nothing_and_is_retried(app, admin, turso, monkeypatch):
    entry = promise()
    original = HANDLERS["payment_promise"]

    def crash(entry_, user):
        raise RuntimeError("something broke inside the ERP")

    monkeypatch.setitem(HANDLERS, "payment_promise", crash)
    response = sync(admin, entry)
    body = response.get_json()
    assert response.status_code == 200 and body["synced_uuids"] == [entry["client_uuid"]] and body["errors"] == []
    assert verdict(response, entry["client_uuid"])["status"] == "pending"
    assert turso_row(turso, entry["client_uuid"])["status"] == "pending" and promises_for(app, entry["client_uuid"]) == 0

    monkeypatch.setitem(HANDLERS, "payment_promise", original)  # the cause is fixed
    response = sync(admin)  # no need to send anything: the server remembers
    assert verdict(response, entry["client_uuid"])["status"] == "posted"
    assert turso_row(turso, entry["client_uuid"])["status"] == "posted" and promises_for(app, entry["client_uuid"]) == 1


def test_if_turso_cannot_be_told_the_verdict_the_next_sync_does_not_add_a_second_promise(app, admin, turso, monkeypatch):
    entry = promise()
    real = inbox.mark_results
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise turso_db.TursoConnectionError("Turso dropped the line")
        return real(*args, **kwargs)

    monkeypatch.setattr(inbox, "mark_results", flaky)
    first = sync(admin, entry)
    ref = verdict(first, entry["client_uuid"])["posted_ref"]
    assert first.status_code == 200 and verdict(first, entry["client_uuid"])["status"] == "posted"  # the ERP did add it
    assert turso_row(turso, entry["client_uuid"])["status"] == "pending"  # Turso has not heard yet
    second = sync(admin, entry)
    assert verdict(second, entry["client_uuid"]) == {"client_uuid": entry["client_uuid"], "status": "posted", "posted_ref": ref, "note": None}
    assert turso_row(turso, entry["client_uuid"])["status"] == "posted" and turso_row(turso, entry["client_uuid"])["posted_ref"] == ref
    assert promises_for(app, entry["client_uuid"]) == 1


def test_if_turso_fails_after_saving_the_phone_still_hears_the_entry_arrived(app, admin, turso, monkeypatch):
    entry = promise()

    def unreachable(*args, **kwargs):
        raise turso_db.TursoConnectionError("gone")

    monkeypatch.setattr(inbox, "pending_for", unreachable)
    response = sync(admin, entry)
    assert response.status_code == 200 and response.get_json()["synced_uuids"] == [entry["client_uuid"]]
    assert verdict(response, entry["client_uuid"])["status"] == "pending"
    assert turso_row(turso, entry["client_uuid"])["status"] == "pending"


def test_a_busy_erp_database_is_retried_by_the_erps_own_wrapper_without_a_second_promise(app, admin, turso, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    monkeypatch.setattr("app.services.db_busy._delays", lambda count, rand: 0.0)
    original = Session.commit
    state = {"raised": 0}

    def locked_once(self):
        from models import PaymentPromise

        if not state["raised"] and any(isinstance(obj, PaymentPromise) for obj in self.new):
            state["raised"] = 1
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        return original(self)

    monkeypatch.setattr(Session, "commit", locked_once)
    entry = promise()
    response = sync(admin, entry)
    assert state["raised"] == 1  # the first attempt really hit the lock
    assert response.status_code == 200 and verdict(response, entry["client_uuid"])["status"] == "posted"
    assert promises_for(app, entry["client_uuid"]) == 1
    assert turso_row(turso, entry["client_uuid"])["status"] == "posted"


# ================================================================= audit ====
def audit_rows(app, endpoint_part):
    from models import AuditLog

    with app.app_context():
        return AuditLog.query.filter(AuditLog.action.like(f"http.post.%{endpoint_part}%")).count()


def test_a_request_that_added_a_promise_needs_no_duplicate_http_audit_row(app, admin, turso):
    before = audit_rows(app, "offline_sync_receive")
    sync(admin, promise())
    assert audit_rows(app, "offline_sync_receive") == before  # the promise's own history covers it


def test_a_request_that_changed_nothing_in_the_erp_still_leaves_its_audit_row(app, admin, turso):
    before = audit_rows(app, "offline_sync_receive")
    sync(admin, promise(amount_minor=0))  # rejected: nothing reached the ERP
    assert audit_rows(app, "offline_sync_receive") == before + 1
