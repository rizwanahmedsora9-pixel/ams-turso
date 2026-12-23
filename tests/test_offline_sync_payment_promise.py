"""Offline sync, step 4: the pilot handler turns a phone entry into a real payment promise.

These tests run inside the real ERP (real models, real rules).  They call the
handler directly, as the post step does, with a logged-in user.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from flask import g
from flask_login import current_user, login_user
from werkzeug.security import generate_password_hash

from blueprints.offline_sync import inbox
from blueprints.offline_sync.handlers import Posted, Rejected
from blueprints.offline_sync.handlers import payment_promise as handler

PK = timezone(timedelta(hours=5))  # Pakistan time has no daylight saving


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    from app import create_app
    from models import User, db

    tmp_path = tmp_path_factory.mktemp("offline_sync_promise")
    patch = pytest.MonkeyPatch()
    try:
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-promise-tests")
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
            db.session.add(User(username="SyncClerk", password_hash=generate_password_hash("clerk-pass-1"), role="user", status="active"))
            db.session.commit()
        yield flask_app
    finally:
        patch.undo()


def as_user(app, username):
    """A request context with that ERP user logged in (what the post step runs inside)."""
    from models import User

    context = app.test_request_context("/")
    context.push()
    login_user(User.query.filter_by(username=username).first())
    return context


@pytest.fixture
def admin(app):
    context = as_user(app, "SyncAdmin")
    yield current_user._get_current_object()
    context.pop()


@pytest.fixture
def clerk(app):
    context = as_user(app, "SyncClerk")
    yield current_user._get_current_object()
    context.pop()


def entry(uuid="11111111-1111-4111-8111-111111111111", typed=None, **payload):
    """A waiting entry.  ``typed`` = when it was last edited on the phone (aware datetime; default: now)."""
    typed = typed or datetime.now(timezone.utc)
    data = {
        "party_name": "Example Supplier",
        "party_type": "Supplier",
        "amount_minor": 125050,
        "due_at": (datetime.now(PK) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
        "note": "Invoice promise",
    }
    data.update(payload)
    stamp = inbox.format_time(typed)
    return inbox.Entry(uuid, "payment_promise", data, stamp, stamp, None)


def promise_count():
    from models import PaymentPromise

    return PaymentPromise.query.count()


def fixed_now(monkeypatch, pk_naive):
    """Freeze the ERP's Pakistan clock (the handler reads it when it runs)."""
    import models

    monkeypatch.setattr(models, "pk_model_now", lambda: pk_naive)


# ===================================================== the happy path ====
def test_a_valid_entry_becomes_a_real_promise_with_its_history(admin):
    from models import PaymentPromise

    before = promise_count()
    due = (datetime.now(PK) + timedelta(days=3)).replace(second=0, microsecond=0)
    result = handler.post(entry(party_name="  Example Supplier  ", note="  call first  ", due_at=due.strftime("%Y-%m-%dT%H:%M")), admin)
    assert isinstance(result, Posted) and result.ref.startswith("PP-") and len(result.ref) == 9
    assert promise_count() == before + 1
    row = PaymentPromise.query.order_by(PaymentPromise.id.desc()).first()
    assert result.ref == "PP-%06d" % row.id
    assert (row.party_name, row.party_type, row.note, row.status, row.created_by) == ("Example Supplier", "Supplier", "call first", "PENDING", "SyncAdmin")
    assert row.amount == Decimal("1250.50") and row.due_at == due.replace(tzinfo=None)
    events = [(e.action, e.by_user) for e in row.events]
    assert events == [("CREATED", "SyncAdmin")]
    detail = row.events[0].detail
    assert "offline ref 11111111-1111-4111-8111-111111111111" in detail and "typed on the device at" in detail


def test_an_urdu_name_and_note_survive(admin):
    from models import PaymentPromise

    result = handler.post(entry("22222222-2222-4222-8222-222222222222", party_name="احمد بلڈنگ میٹریل", note="کل فون کریں"), admin)
    assert isinstance(result, Posted)
    row = PaymentPromise.query.order_by(PaymentPromise.id.desc()).first()
    assert (row.party_name, row.note) == ("احمد بلڈنگ میٹریل", "کل فون کریں")


def test_the_date_may_carry_seconds_and_the_note_may_be_missing(admin):
    from models import PaymentPromise

    data = entry("33333333-3333-4333-8333-333333333333", due_at=(datetime.now(PK) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"))
    del data.payload["note"]
    assert isinstance(handler.post(data, admin), Posted)
    assert PaymentPromise.query.order_by(PaymentPromise.id.desc()).first().note == ""


def test_the_audit_trail_counts_as_covered_so_no_duplicate_http_row_is_written(app, admin):
    handler.post(entry("44444444-4444-4444-8444-444444444444"), admin)
    assert g.get("ams_audit_covered") is True


def test_only_the_promise_tables_and_the_audit_log_change(app, admin):
    from models import db

    with app.app_context():
        tables = [t for t in db.metadata.sorted_tables if not t.name.startswith("payment_promise") and t.name != "audit_log"]
        before = {t.name: db.session.execute(db.select(db.func.count()).select_from(t)).scalar() for t in tables}
    assert isinstance(handler.post(entry("55555555-5555-4555-8555-555555555555"), admin), Posted)
    with app.app_context():
        after = {t.name: db.session.execute(db.select(db.func.count()).select_from(t)).scalar() for t in tables}
    assert before == after


# ============================================================ the rules ====
def test_only_an_admin_may_add_a_promise(clerk):
    before = promise_count()
    result = handler.post(entry("66666666-6666-4666-8666-666666666666"), clerk)
    assert isinstance(result, Rejected) and "admin" in result.note.lower()
    assert promise_count() == before


@pytest.mark.parametrize(
    "change, word",
    [
        ({"party_name": ""}, "name"),
        ({"party_name": "   "}, "name"),
        ({"party_name": None}, "name"),
        ({"party_name": 12345}, "name"),
        ({"party_name": "x" * 161}, "name"),
        ({"party_type": "supplier"}, "type"),
        ({"party_type": "Client"}, "type"),
        ({"party_type": None}, "type"),
        ({"note": "n" * 501}, "note"),
        ({"note": 5}, "note"),
        ({"amount_minor": 0}, "amount"),
        ({"amount_minor": -100}, "amount"),
        ({"amount_minor": True}, "amount"),
        ({"amount_minor": 12.5}, "amount"),
        ({"amount_minor": 100.0}, "amount"),
        ({"amount_minor": "100"}, "amount"),
        ({"amount_minor": None}, "amount"),
        ({"amount_minor": 2**53}, "amount"),
        ({"amount_minor": 2**53 - 1}, "amount"),  # exact in JavaScript, but not in the ERP's own money column
        ({"amount_minor": 10**15}, "amount"),
        ({"due_at": None}, "due"),
        ({"due_at": ""}, "due"),
        ({"due_at": "tomorrow"}, "due"),
        ({"due_at": "2099-01-01T10:00:00+05:00"}, "due"),
        ({"due_at": "2099-01-01T10:00:00Z"}, "due"),
        ({"due_at": 20990101}, "due"),
    ],
)
def test_the_erps_limits_apply_and_the_reason_is_in_plain_words(admin, change, word):
    before = promise_count()
    result = handler.post(entry("77777777-7777-4777-8777-777777777777", **change), admin)
    assert isinstance(result, Rejected) and word in result.note.lower() and result.note.endswith((".", ")"))
    assert promise_count() == before


def test_the_limits_are_inclusive_at_the_edges(admin):
    for uuid, change in (
        ("88888888-8888-4888-8888-888888888881", {"party_name": "x" * 160}),
        ("88888888-8888-4888-8888-888888888882", {"note": "n" * 500}),
        ("88888888-8888-4888-8888-888888888883", {"amount_minor": 1}),
        ("88888888-8888-4888-8888-888888888884", {"amount_minor": 10**15 - 1}),
        ("88888888-8888-4888-8888-888888888885", {"party_type": "Party"}),
    ):
        assert isinstance(handler.post(entry(uuid, **change), admin), Posted), change


def test_every_amount_the_handler_accepts_comes_back_from_the_erp_to_the_exact_paisa(admin):
    """The ERP keeps money in a floating-point column: past 15 digits a paisa is lost.  The handler's limit keeps every accepted amount exact."""
    from models import PaymentPromise

    amounts = [1, 2, 99, 100, 101, 7, 12345, 125050, 10**9 + 7, 123456789012, 98765432109876, 999999999999998, 10**15 - 1]
    for i, minor in enumerate(amounts):
        assert isinstance(handler.post(entry("aaaaaaaa-aaaa-4aaa-8aaa-%012d" % i, amount_minor=minor), admin), Posted), minor
        saved = PaymentPromise.query.order_by(PaymentPromise.id.desc()).first()
        assert int(saved.amount * 100) == minor, f"{minor} paisa came back as {saved.amount}"


def test_a_payload_that_is_not_an_object_is_rejected(admin):
    damaged = inbox.Entry("99999999-9999-4999-8999-999999999999", "payment_promise", None, "2026-12-22T09:00:00.000Z", "2026-12-22T09:00:00.000Z", None)
    assert isinstance(handler.post(damaged, admin), Rejected)


# ====================================================== late arrival ====
def test_a_promise_that_was_on_time_when_typed_is_accepted_and_shows_as_overdue(app, admin, monkeypatch):
    """Typed at 10:00 for 10:30, reaches the server at 11:00."""
    from blueprints.payment_promises import serialize
    from models import PaymentPromise

    fixed_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    typed = datetime(2026, 12, 22, 10, 0, tzinfo=PK)
    result = handler.post(entry("aaaaaaaa-0000-4000-8000-000000000001", typed=typed, due_at="2026-12-22T10:30"), admin)
    assert isinstance(result, Posted)
    row = PaymentPromise.query.get(int(result.ref[3:]))
    assert row.due_at == datetime(2026, 12, 22, 10, 30)
    assert serialize(row, datetime(2026, 12, 22, 11, 0))["overdue"] is True
    assert "typed on the device at 2026-12-22 10:00" in row.events[0].detail


def test_a_promise_already_late_when_typed_is_refused(admin, monkeypatch):
    fixed_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    typed = datetime(2026, 12, 22, 10, 0, tzinfo=PK)
    before = promise_count()
    for due in ("2026-12-22T09:59", "2026-12-22T10:00"):  # a time before it was typed, and the very same minute
        result = handler.post(entry("aaaaaaaa-0000-4000-8000-000000000002", typed=typed, due_at=due), admin)
        assert isinstance(result, Rejected) and "already passed when this was typed" in result.note
    assert promise_count() == before


def test_a_later_edit_is_judged_by_the_time_of_that_edit(admin, monkeypatch):
    """Typed at 09:00, fixed at 10:45 with a due time of 10:30: that is already late at the time of the edit."""
    fixed_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    created = inbox.format_time(datetime(2026, 12, 22, 9, 0, tzinfo=PK))
    edited = inbox.format_time(datetime(2026, 12, 22, 10, 45, tzinfo=PK))
    late = inbox.Entry(
        "aaaaaaaa-0000-4000-8000-000000000003",
        "payment_promise",
        entry(due_at="2026-12-22T10:30").payload,
        created,
        edited,
        None,
    )
    assert isinstance(handler.post(late, admin), Rejected)


def test_a_phone_clock_that_runs_ahead_does_not_wrongly_refuse_a_future_promise(admin, monkeypatch):
    fixed_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    ahead = datetime(2026, 12, 22, 14, 0, tzinfo=PK)  # the phone says 14:00; the server says 11:00
    ok = handler.post(entry("aaaaaaaa-0000-4000-8000-000000000004", typed=ahead, due_at="2026-12-22T12:00"), admin)
    assert isinstance(ok, Posted)  # judged against 11:00, not 14:00
    refused = handler.post(entry("aaaaaaaa-0000-4000-8000-000000000005", typed=ahead, due_at="2026-12-22T10:59"), admin)
    assert isinstance(refused, Rejected)


# =================================================== never twice ====
def test_the_same_entry_never_makes_two_promises(admin):
    from models import PaymentPromise

    first = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000001"), admin)
    count = promise_count()
    again = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000001"), admin)
    assert isinstance(first, Posted) and again == first
    assert promise_count() == count
    # even after the promise was completed in the ERP, the answer stays the same
    row = PaymentPromise.query.get(int(first.ref[3:]))
    row.status = "COMPLETED"
    from models import db

    db.session.commit()
    assert handler.post(entry("bbbbbbbb-0000-4000-8000-000000000001"), admin) == first
    assert promise_count() == count


def test_a_different_entry_is_a_different_promise(admin):
    one = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000002"), admin)
    two = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000003"), admin)
    assert one != two


def test_the_lookup_is_not_fooled_by_a_similar_id(admin):
    first = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000010"), admin)
    other = handler.post(entry("bbbbbbbb-0000-4000-8000-000000000011"), admin)
    assert isinstance(other, Posted) and other != first
    wildcard = inbox.Entry("%%%%%%%%-0000-4000-8000-000000000010", "payment_promise", entry().payload, "2026-12-22T09:00:00.000Z", "2026-12-22T09:00:00.000Z", None)
    assert handler.post(wildcard, admin) not in (first, other)  # '%' is a plain character, never a wildcard
