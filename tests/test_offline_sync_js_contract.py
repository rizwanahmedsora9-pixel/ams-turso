"""Offline sync, step 5: the browser's form rules and the server's rules agree.

Two copies of the same rules exist, in two languages:

    blueprints/offline_sync/static/offline-kinds.js      checks the form on the device
    blueprints/offline_sync/handlers/payment_promise.py  checks it again on the server

If they drift apart, a person is told "saved, will be sent" on the device and the entry is refused
later (or, worse, an amount is read differently).  tests/js/offline_contract_cases.js runs the
browser rules on thousands of inputs (always the same ones); this file asks the REAL server code
about the very same inputs and compares.  The comparison is two-sided where it can be:

    the browser accepts   ->  the server MUST accept   (otherwise a saved entry is refused later)
    the browser refuses   ->  the server would refuse too (otherwise a good entry is turned away)

An amount is also checked against a second, independently written reader (``reference_minor``).
Skipped when node is not installed.
"""
import json
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from blueprints.offline_sync import inbox
from blueprints.offline_sync.handlers import Posted
from blueprints.offline_sync.handlers import payment_promise as handler

REPO = Path(__file__).resolve().parents[1]
PK = timezone(timedelta(hours=5))
MAX_MINOR = 10**15 - 1  # Rs 9,999,999,999,999.99: the most that is exact in JavaScript, in the handler and in the ERP's own money column

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture(scope="module")
def cases():
    done = subprocess.run(["node", str(REPO / "tests" / "js" / "offline_contract_cases.js")], capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    from app import create_app

    tmp_path = tmp_path_factory.mktemp("offline_sync_contract")
    patch = pytest.MonkeyPatch()
    try:
        patch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
        patch.setenv("AMS_SCHEMA_VERSION", "v44")
        patch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
        patch.setenv("SECRET_KEY", "offline-sync-contract-tests")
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
        yield flask_app
    finally:
        patch.undo()


@pytest.fixture
def server(app, cases, monkeypatch):
    """The real handler, run as the admin, with the ERP's clock frozen an hour after the device typed the entry."""
    import models
    from flask_login import login_user
    from models import User

    typed = datetime.strptime(cases["now"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    monkeypatch.setattr(models, "pk_model_now", lambda: (typed + timedelta(hours=1)).astimezone(PK).replace(tzinfo=None))
    context = app.test_request_context("/")
    context.push()
    login_user(User.query.filter_by(username="SyncAdmin").first())
    from flask_login import current_user

    user = current_user._get_current_object()

    def ask(payload):
        """What the server says about this payload ("Posted" or the reason it was refused)."""
        stamp = inbox.format_time(typed)
        entry = inbox.Entry(str(uuid.uuid4()), "payment_promise", payload, stamp, stamp, None)  # a new id each time: a repeat id is answered from memory
        result = handler.post(entry, user)
        return "Posted" if isinstance(result, Posted) else result.note

    yield ask
    context.pop()


def raw_payload(values, minor=125050):
    """What a device would send for these typed values if it skipped its own checks (the server must still decide alone)."""
    return {"party_name": values["party_name"], "party_type": values["party_type"], "amount_minor": minor, "due_at": values["due_at"], "note": values["note"]}


def shown(mismatches):
    return "\n".join(mismatches[:12]) + (f"\n... and {len(mismatches) - 12} more" if len(mismatches) > 12 else "")


# ============================================================== money ====
def reference_minor(text):
    """The amount in whole paisa, or None when it is not an amount.  Written independently of the JavaScript reader.

    Allowed: digits with an optional ".dd" (0 to 2 decimals); the whole part plain (1250), grouped in threes
    with commas or spaces (1,250,000 / 1 250 000) or the South Asian way (12,50,000).  Nothing else.
    """
    t = text
    for odd in ("\u00a0", "\u2009", "\u202f"):
        t = t.replace(odd, " ")
    t = t.strip()
    if t == "":
        return None
    whole, _dot, fraction = t.partition(".")
    if fraction and not (fraction.isascii() and fraction.isdigit()):
        return None
    if len(fraction) > 2:
        return None
    if whole == "":
        if fraction == "":
            return None
    elif not _whole_part_is_valid(whole):
        return None
    digits = whole.replace(",", "").replace(" ", "") or "0"
    minor = int(digits) * 100 + int((fraction + "00")[:2])
    if not 1 <= minor <= MAX_MINOR:
        return None
    return minor


def _whole_part_is_valid(whole):
    if whole.isascii() and whole.isdigit():
        return True
    # in threes: 1,250 / 1 250 / 12,345,678 (separators may be commas or single spaces)
    pieces = re.split(r"[ ,]", whole)
    if len(pieces) >= 2 and all(p.isascii() and p.isdigit() for p in pieces):
        if 1 <= len(pieces[0]) <= 3 and all(len(p) == 3 for p in pieces[1:]):
            return True
    # the South Asian way: 1,25,000 - commas only, pairs in the middle, three at the end
    pieces = whole.split(",")
    if len(pieces) >= 3 and all(p.isascii() and p.isdigit() for p in pieces):
        if 1 <= len(pieces[0]) <= 2 and all(len(p) == 2 for p in pieces[1:-1]) and len(pieces[-1]) == 3:
            return True
    return False


def test_the_reference_reader_itself_knows_the_rules():
    assert reference_minor("1,25,000") == 12500000
    assert reference_minor("1250,50") is None
    assert reference_minor("1,250.50") == 125050
    assert reference_minor("12 50") is None
    assert reference_minor(".5") == 50 and reference_minor("5.") == 500
    assert reference_minor("0") is None and reference_minor("9999999999999.99") == MAX_MINOR
    assert reference_minor("10000000000000") is None and reference_minor("90071992547409.91") is None


def test_the_browser_reads_every_amount_exactly_as_the_independent_reader_does(cases):
    mismatches = []
    for case in cases["money"]:
        text, js, expected = case["amount_text"], case["js"], reference_minor(case["amount_text"])
        got = js["payload"]["amount_minor"] if js["ok"] else None
        if case["intended"] is not None and (expected != case["intended"] or got != case["intended"]):
            mismatches.append(f"{text!r}: meant {case['intended']}, reference {expected}, browser {got}")
        elif got != expected:
            mismatches.append(f"{text!r}: reference {expected}, browser {got}")
    assert not mismatches, shown(mismatches)
    assert len(cases["money"]) > 3000
    accepted = sum(1 for c in cases["money"] if c["js"]["ok"])
    assert 1500 < accepted < len(cases["money"]) - 500, "the cases must contain both kinds"


def test_every_amount_the_browser_accepts_is_accepted_by_the_server_with_the_same_money(cases, server, app):
    from models import PaymentPromise

    mismatches = []
    for case in cases["money"]:
        if not case["js"]["ok"]:
            continue
        payload = case["js"]["payload"]
        verdict = server(payload)
        if verdict != "Posted":
            mismatches.append(f"{case['amount_text']!r} -> {payload['amount_minor']}: server says {verdict!r}")
            continue
        saved = PaymentPromise.query.order_by(PaymentPromise.id.desc()).first()
        if int(saved.amount * 100) != payload["amount_minor"]:
            mismatches.append(f"{case['amount_text']!r}: the browser meant {payload['amount_minor']} paisa, the ERP stored {saved.amount}")
    assert not mismatches, shown(mismatches)


# =============================================================== text ====
def test_names_and_notes_are_judged_the_same_in_the_browser_and_on_the_server(cases, server):
    mismatches = []
    for case in cases["text"]:
        values, js = case["values"], case["js"]
        verdict = server(js["payload"] if js["ok"] else raw_payload(values))
        if js["ok"] != (verdict == "Posted"):
            shown_value = values[case["field"]]
            mismatches.append(f"{case['field']} {shown_value[:30]!r}... (length {len(shown_value)}): browser {'accepts' if js['ok'] else 'refuses'}, server says {verdict!r}")
    assert not mismatches, shown(mismatches)
    assert len(cases["text"]) > 700
    assert any(c["js"]["ok"] for c in cases["text"]) and any(not c["js"]["ok"] for c in cases["text"])


# ================================================================ due ====
STRICT_DUE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


def test_due_times_are_judged_the_same_in_the_browser_and_on_the_server(cases, server):
    mismatches = []
    for case in cases["due"]:
        due, js = case["due_at"], case["js"]
        if not STRICT_DUE.match(due):
            if js["ok"]:
                mismatches.append(f"{due!r}: not in the form's exact shape, yet the browser accepts it")
            continue
        values = {"party_name": "Example Supplier", "party_type": "Supplier", "due_at": due, "note": ""}
        verdict = server(js["payload"] if js["ok"] else raw_payload(values))
        if js["ok"] != (verdict == "Posted"):
            mismatches.append(f"{due!r}: browser {'accepts' if js['ok'] else 'refuses'}, server says {verdict!r}")
    assert not mismatches, shown(mismatches)
    assert sum(1 for c in cases["due"] if c["js"]["ok"]) > 100 and sum(1 for c in cases["due"] if not c["js"]["ok"]) > 100


def test_the_minute_that_is_now_is_refused_by_both_and_the_next_minute_accepted(cases, server):
    by_due = {c["due_at"]: c for c in cases["due"]}
    now_minute, next_minute = by_due["2026-12-22T14:30"], by_due["2026-12-22T14:31"]
    assert not now_minute["js"]["ok"] and next_minute["js"]["ok"]
    assert server(raw_payload({"party_name": "A", "party_type": "Party", "due_at": "2026-12-22T14:30", "note": ""})).startswith("The due time had already passed")
    assert server(next_minute["js"]["payload"]) == "Posted"


# ================================================================ type ====
def test_only_supplier_and_party_pass_in_both_places(cases, server):
    mismatches = []
    for case in cases["type"]:
        values = {"party_name": "Example Supplier", "party_type": case["party_type"], "due_at": "2099-01-01T10:00", "note": ""}
        js = case["js"]
        verdict = server(js["payload"] if js["ok"] else raw_payload(values))
        if js["ok"] != (verdict == "Posted"):
            mismatches.append(f"{case['party_type']!r}: browser {'accepts' if js['ok'] else 'refuses'}, server says {verdict!r}")
    assert not mismatches, shown(mismatches)
    assert {c["party_type"] for c in cases["type"] if c["js"]["ok"]} == {"Supplier", "Party"}
