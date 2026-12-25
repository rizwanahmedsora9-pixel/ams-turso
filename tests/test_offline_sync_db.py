"""Offline sync, step 3: the database client (db.py, local_db.py).

The "contract" tests run against BOTH clients - the local SQLite stand-in and
the real https client talking to a fake Turso server (tests/offline_sync_fake_turso.py)
- so they are proven to behave the same.  The "http" tests below check what only
the https client has: what it puts on the wire, and how it reports network trouble.
"""
import socket
import time
from decimal import Decimal
from datetime import datetime

import pytest
from flask import Flask

from blueprints.offline_sync import db
from blueprints.offline_sync.config import ConfigError, Settings
from blueprints.offline_sync.db import TursoAuthError, TursoConnectionError, TursoError, TursoQueryError
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso

TOKEN = "test-token"


# ------------------------------------------------------------ fixtures ----
@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")  # a proxy on the developer's machine must not catch it
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        yield server


def http_client(fake, **kwargs):
    return db.TursoClient(fake.url, TOKEN, **kwargs)


@pytest.fixture(params=["local", "http"])
def client(request, tmp_path):
    """The same tests run on the local stand-in and on the https client."""
    if request.param == "local":
        c = LocalClient(tmp_path / "local.db")
    else:
        c = http_client(request.getfixturevalue("fake"))
    yield c
    c.close()


# ------------------------------------------------- contract: both clients ----
def test_select_returns_columns_and_rows(client):
    result = client.execute("SELECT 1 AS one, 'x' AS letter")
    assert result.columns == ("one", "letter")
    assert result.rows == [(1, "x")]
    assert result.first() == (1, "x")
    assert result.scalar() == 1
    assert result.as_dicts() == [{"one": 1, "letter": "x"}]
    assert result.rows_affected == 0


def test_empty_result(client):
    result = client.execute("SELECT 1 WHERE 0")
    assert result.rows == [] and result.first() is None and result.scalar() is None


def test_every_value_type_survives_the_round_trip(client):
    big, small = 2**62, -(2**63)
    blob = b"\x00\x01binary\xff\x00"
    urdu = "ادائیگی کا وعدہ - 😀"
    result = client.execute(
        "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?",
        [None, True, False, big, small, 3.25, urdu, blob, ""],
    )
    row = result.first()
    assert row[:5] == (None, 1, 0, big, small)
    # A float param travels as text now (every digit kept). A bare SELECT has no column
    # affinity, so it comes back as text; through a REAL column it comes back as a float
    # (tests/test_offline_sync_import_tool.py copies a whole file that way).
    assert float(row[5]) == 3.25
    assert row[6:] == (urdu, blob, "")


def test_named_arguments(client):
    result = client.execute("SELECT :b - :a", {"a": 3, "b": 10})
    assert result.scalar() == 7


def test_insert_update_delete_report_rows_affected(client):
    client.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT)")
    insert = client.execute("INSERT INTO t (n) VALUES (?), (?), (?)", ["a", "b", "c"])
    assert insert.rows_affected == 3
    assert client.execute("INSERT INTO t (n) VALUES ('d')").last_insert_rowid == 4
    assert client.execute("UPDATE t SET n = 'z' WHERE id <= 2").rows_affected == 2
    assert client.execute("DELETE FROM t WHERE n = 'z'").rows_affected == 2
    assert client.execute("SELECT COUNT(*) FROM t").scalar() == 2


def test_a_rejected_statement_raises_a_query_error(client):
    with pytest.raises(TursoQueryError) as caught:
        client.execute("SELECT * FROM no_such_table")
    assert "no_such_table" in str(caught.value)


def test_two_statements_in_one_string_are_refused(client):
    with pytest.raises(TursoQueryError):
        client.execute("SELECT 1; SELECT 2")


@pytest.mark.parametrize("bad", [Decimal("1.5"), datetime(2026, 1, 1), [1, 2], {"a": 1}, object()])
def test_unsupported_value_types_are_refused_before_anything_is_sent(client, bad):
    with pytest.raises(TypeError, match="Cannot send"):
        client.execute("SELECT ?", [bad])


@pytest.mark.parametrize("bad", [2**63, -(2**63) - 1, float("nan"), float("inf")])
def test_numbers_the_database_cannot_hold_are_refused(client, bad):
    with pytest.raises(ValueError):
        client.execute("SELECT ?", [bad])


@pytest.mark.parametrize("bad", ["", "   ", None, 5])
def test_empty_or_wrong_sql_is_refused(client, bad):
    with pytest.raises((ValueError, TypeError)):
        client.execute(bad)


def test_a_single_string_is_not_mistaken_for_a_list_of_arguments(client):
    with pytest.raises(TypeError, match="list, tuple or dict"):
        client.execute("SELECT ?", "abc")


def test_batch_runs_everything_and_returns_each_result_in_order(client):
    results = client.batch(
        [
            "CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT UNIQUE)",
            ("INSERT INTO t (n) VALUES (?)", ["a"]),
            ("INSERT INTO t (n) VALUES (:n)", {"n": "b"}),
            "SELECT n FROM t ORDER BY id",
        ]
    )
    assert len(results) == 4
    assert results[1].rows_affected == 1 and results[2].rows_affected == 1
    assert results[3].rows == [("a",), ("b",)]
    assert client.execute("SELECT COUNT(*) FROM t").scalar() == 2


def test_batch_is_all_or_nothing(client):
    client.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT UNIQUE)")
    with pytest.raises(TursoQueryError) as caught:
        client.batch(
            [
                ("INSERT INTO t (n) VALUES (?)", ["a"]),
                ("INSERT INTO t (n) VALUES (?)", ["b"]),
                ("INSERT INTO t (n) VALUES (?)", ["a"]),  # duplicate: breaks the batch
                ("INSERT INTO t (n) VALUES (?)", ["c"]),
            ]
        )
    assert caught.value.statement_index == 2  # the third statement, counting from 0
    assert client.execute("SELECT COUNT(*) FROM t").scalar() == 0  # nothing was kept
    # ... and the connection is still usable afterwards
    assert client.execute("SELECT 1").scalar() == 1


def test_batch_rolls_back_ddl_too(client):
    with pytest.raises(TursoQueryError):
        client.batch(["CREATE TABLE gone (id INTEGER)", "SELECT * FROM no_such_table"])
    assert client.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'gone'").scalar() == 0


def test_batch_setup_statements_run_first_and_the_batch_still_works(client):
    client.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT UNIQUE)")
    results = client.batch(
        [("INSERT INTO t (n) VALUES (?)", ["a"]), "SELECT COUNT(*) FROM t"],
        setup=["PRAGMA foreign_keys = OFF", "PRAGMA foreign_keys = OFF"],
    )
    assert len(results) == 2 and results[0].rows_affected == 1 and results[1].scalar() == 1


def test_batch_setup_pragma_is_in_force_inside_the_batch(client):
    results = client.batch(["PRAGMA foreign_keys"], setup=["PRAGMA foreign_keys = OFF"])
    assert results[0].scalar() == 0


def test_a_failing_statement_still_reports_its_own_number_and_rolls_back_when_there_is_setup(client):
    client.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT UNIQUE)")
    with pytest.raises(TursoQueryError) as caught:
        client.batch(
            [("INSERT INTO t (n) VALUES (?)", ["a"]), ("INSERT INTO t (n) VALUES (?)", ["a"])],
            setup=["PRAGMA foreign_keys = OFF"],
        )
    assert caught.value.statement_index == 1  # counted among the statements, the setup does not shift it
    assert client.execute("SELECT COUNT(*) FROM t").scalar() == 0


def test_a_failing_setup_statement_stops_everything_before_the_transaction(client):
    with pytest.raises(TursoQueryError) as caught:
        client.batch(["CREATE TABLE must_not_exist (id INTEGER)"], setup=["THIS IS NOT SQL"])
    assert caught.value.statement_index is None
    assert client.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'must_not_exist'").scalar() == 0
    assert client.execute("SELECT 1").scalar() == 1


def test_an_empty_batch_runs_no_setup(client):
    assert client.batch([], setup=["THIS IS NOT SQL"]) == []


def test_empty_batch_and_empty_execute_each_do_nothing(client):
    assert client.batch([]) == []
    assert client.execute_each([]) == []


def test_execute_each_runs_every_statement_on_its_own(client):
    client.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n TEXT UNIQUE)")
    outcomes = client.execute_each(
        [
            ("INSERT INTO t (n) VALUES (?)", ["a"]),
            ("INSERT INTO t (n) VALUES (?)", ["a"]),  # fails: duplicate
            ("INSERT INTO t (n) VALUES (?)", ["b"]),  # still runs
            "SELECT n FROM t ORDER BY id",
        ]
    )
    assert [o.ok for o in outcomes] == [True, False, True, True]
    assert isinstance(outcomes[1].error, TursoQueryError) and outcomes[1].error.statement_index == 1
    assert outcomes[1].result is None and outcomes[0].error is None
    assert outcomes[3].result.rows == [("a",), ("b",)]  # the good ones were kept


def test_large_text_round_trips(client):
    text = "ق" * 100_000
    assert client.execute("SELECT ?", [text]).scalar() == text


def test_close_is_safe_to_repeat_and_blocks_further_use(client):
    assert not client.closed
    client.close()
    client.close()
    assert client.closed
    with pytest.raises(TursoError, match="closed"):
        client.execute("SELECT 1")
    with pytest.raises(TursoError, match="closed"):
        client.batch(["SELECT 1"])


def test_with_block_closes_the_client(tmp_path):
    with LocalClient(tmp_path / "w.db") as local:
        local.execute("SELECT 1")
    assert local.closed


# ------------------------------------------- https client: what goes out ----
def test_request_shape_on_the_wire(fake):
    with http_client(fake) as client:
        client.execute("SELECT ?, ?, ?, ?, ?", [None, 5, 1.5, "hi", b"ab"])
    (seen,) = fake.requests_seen
    assert seen["path"] == "/v2/pipeline"
    assert seen["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert seen["headers"]["content-type"].startswith("application/json")
    assert seen["headers"]["user-agent"].startswith("ams-offline-sync/")
    requests = seen["json"]["requests"]
    assert [r["type"] for r in requests] == ["execute", "close"]  # always closes the stream
    assert "baton" not in seen["json"] or seen["json"]["baton"] is None
    assert requests[0]["stmt"] == {
        "sql": "SELECT ?, ?, ?, ?, ?",
        "args": [
            {"type": "null"},
            {"type": "integer", "value": "5"},  # integers travel as text
            {"type": "text", "value": "1.5"},  # floats travel as text: every digit kept
            {"type": "text", "value": "hi"},
            {"type": "blob", "base64": "YWI"},  # base64 without '=' padding
        ],
    }


def test_a_float_keeps_every_digit_on_the_wire(fake):
    """Hosted Turso read a JSON-number float as 15 significant digits (2026-12-24):
    22692.600000000002 came back as 22692.6. Floats travel as text now."""
    with http_client(fake) as client:
        client.execute("SELECT ?, ?, ?", [22692.600000000002, 1583.9999999999975, 9.094947017729282e-13])
    stmt = fake.requests_seen[0]["json"]["requests"][0]["stmt"]
    assert stmt["args"] == [
        {"type": "text", "value": "22692.600000000002"},
        {"type": "text", "value": "1583.9999999999975"},
        {"type": "text", "value": "9.094947017729282e-13"},
    ]


def test_a_float_value_comes_back_identical(fake):
    """Round trip through the fake (which models the engine's 15-digit read of a
    JSON-number float): text params store and return the exact double."""
    with http_client(fake) as client:
        client.execute("CREATE TABLE t (v REAL)")
        client.execute("INSERT INTO t VALUES (?)", [22692.600000000002])
        (value,) = client.execute("SELECT v FROM t").first()
    assert value == 22692.600000000002


def test_named_arguments_on_the_wire(fake):
    with http_client(fake) as client:
        client.execute("SELECT :a", {"a": 1})
    stmt = fake.requests_seen[0]["json"]["requests"][0]["stmt"]
    assert stmt["named_args"] == [{"name": "a", "value": {"type": "integer", "value": "1"}}]
    assert "args" not in stmt


def test_batch_is_one_request_with_begin_commit_and_a_conditional_rollback(fake):
    with http_client(fake) as client:
        client.batch(["CREATE TABLE t (id INTEGER)", "INSERT INTO t VALUES (1)"])
    (seen,) = fake.requests_seen  # one round trip for the whole batch
    steps = seen["json"]["requests"][0]["batch"]["steps"]
    assert [s["stmt"]["sql"] for s in steps] == [
        "BEGIN IMMEDIATE", "CREATE TABLE t (id INTEGER)", "INSERT INTO t VALUES (1)", "COMMIT", "ROLLBACK",
    ]  # fmt: skip
    assert steps[1]["condition"] == {"type": "ok", "step": 0}
    assert steps[3]["condition"] == {"type": "ok", "step": 2}
    assert steps[4]["condition"] == {"type": "not", "cond": {"type": "ok", "step": 3}}


def test_batch_with_setup_is_still_one_request_and_the_setup_comes_before_begin(fake):
    with http_client(fake) as client:
        client.batch(["CREATE TABLE t (id INTEGER)"], setup=["PRAGMA foreign_keys = OFF", "PRAGMA defer_foreign_keys = ON"])
    (seen,) = fake.requests_seen
    steps = seen["json"]["requests"][0]["batch"]["steps"]
    assert [s["stmt"]["sql"] for s in steps] == [
        "PRAGMA foreign_keys = OFF", "PRAGMA defer_foreign_keys = ON", "BEGIN IMMEDIATE", "CREATE TABLE t (id INTEGER)", "COMMIT", "ROLLBACK",
    ]  # fmt: skip
    assert "condition" not in steps[0]
    assert steps[1]["condition"] == {"type": "ok", "step": 0}
    assert steps[2]["condition"] == {"type": "ok", "step": 1}  # the transaction only starts if the setup worked
    assert steps[3]["condition"] == {"type": "ok", "step": 2}
    assert steps[4]["condition"] == {"type": "ok", "step": 3}
    assert steps[5]["condition"] == {"type": "not", "cond": {"type": "ok", "step": 4}}


def test_setup_can_switch_foreign_key_checking_off_for_one_batch_only(tmp_path, monkeypatch):
    """A server that checks the links between tables by default (as the hosted Turso may) can be told not to, per request."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "strict.db", token=TOKEN, enforce_foreign_keys=True) as server:
        with http_client(server) as client:
            client.batch(
                [
                    "CREATE TABLE p (id INTEGER PRIMARY KEY)",
                    "CREATE TABLE c (id INTEGER PRIMARY KEY, p INTEGER REFERENCES p(id))",
                ]
            )
            with pytest.raises(TursoQueryError, match="FOREIGN KEY"):
                client.batch(["INSERT INTO c VALUES (1, 99)"])  # no parent 99: refused
            client.batch(["INSERT INTO c VALUES (1, 99)"], setup=["PRAGMA foreign_keys = OFF"])  # accepted
            assert client.execute("SELECT COUNT(*) FROM c").scalar() == 1
            with pytest.raises(TursoQueryError, match="FOREIGN KEY"):  # the next request is back to the server default
                client.batch(["INSERT INTO c VALUES (2, 98)"])


def test_foreign_key_off_is_a_no_op_inside_a_transaction_which_is_why_it_must_be_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "strict2.db", token=TOKEN, enforce_foreign_keys=True) as server:
        with http_client(server) as client:
            client.batch(["CREATE TABLE p (id INTEGER PRIMARY KEY)", "CREATE TABLE c (id INTEGER PRIMARY KEY, p INTEGER REFERENCES p(id))"])
            with pytest.raises(TursoQueryError, match="FOREIGN KEY"):
                client.batch(["PRAGMA foreign_keys = OFF", "INSERT INTO c VALUES (1, 99)"])  # inside the transaction: too late


def test_execute_each_is_one_round_trip(fake):
    with http_client(fake) as client:
        client.execute_each(["SELECT 1", "SELECT 2", "SELECT 3"])
    assert len(fake.requests_seen) == 1


def test_blob_replies_decode_with_or_without_padding(fake):
    with http_client(fake) as client:
        # 1 and 2 leftover bytes need '==' and '=' padding in standard base64
        assert client.execute("SELECT x'61', x'6162', x'616263'").first() == (b"a", b"ab", b"abc")
    from blueprints.offline_sync.db import from_wire

    assert from_wire({"type": "blob", "base64": "YQ=="}) == b"a"
    assert from_wire({"type": "blob", "base64": "YQ"}) == b"a"


# ------------------------------------------ https client: when things fail ----
def secret_free(exc, *secrets):
    text = f"{exc} {exc!r}"
    return not any(secret in text for secret in secrets)


def test_a_wrong_token_is_reported_as_an_auth_error_without_echoing_it(fake):
    with db.TursoClient(fake.url, "wrong-token-123") as client:
        with pytest.raises(TursoAuthError) as caught:
            client.execute("SELECT 1")
    assert "refused the token" in str(caught.value) and "Create token" in str(caught.value)
    assert "turso db tokens create" not in str(caught.value)  # most people use the website, not the command-line tool
    assert secret_free(caught.value, "wrong-token-123", TOKEN)
    assert isinstance(caught.value, TursoConnectionError)  # auth problems are connection-level problems


def test_http_500_with_an_html_page_is_a_short_connection_error(fake):
    fake.queue_response(500, "<html><body>" + "boom " * 500 + "</body></html>", "text/html")
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError) as caught:
            client.execute("SELECT 1")
    assert "HTTP 500" in str(caught.value)
    assert "<html>" not in str(caught.value) and len(str(caught.value)) < 300


def test_http_error_detail_comes_from_the_json_message_and_hides_the_token(fake):
    fake.queue_response(503, f'{{"error": "overloaded, token {TOKEN} rejected"}}')
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError) as caught:
            client.execute("SELECT 1")
    assert "overloaded" in str(caught.value)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    ("status", "words"),
    [(404, "no such database"), (429, "too many requests"), (302, "redirected"), (400, "HTTP 400")],
)
def test_other_http_statuses_get_plain_messages(fake, status, words):
    fake.queue_response(status, "{}")
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError, match=words):
            client.execute("SELECT 1")


def test_a_redirect_is_never_followed(fake):
    # a real destination is given, so a client that followed redirects would send a 2nd request
    fake.queue_response(302, "", headers={"Location": fake.url + "/v2/pipeline"})
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError, match="redirected"):
            client.execute("SELECT 1")
    assert len(fake.requests_seen) == 1


def test_a_reply_that_is_not_json_is_explained(fake):
    fake.queue_response(200, "<html>captive portal</html>", "text/html")
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError, match="expected format"):
            client.execute("SELECT 1")


@pytest.mark.parametrize("body", ['{"nothing": 1}', "[]", '{"results": []}', '{"results": "x"}'])
def test_a_json_reply_of_the_wrong_shape_is_a_connection_error(fake, body):
    fake.queue_response(200, body)
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError, match="unexpected reply"):
            client.execute("SELECT 1")


def test_a_malformed_result_inside_a_good_reply_is_a_connection_error(fake):
    fake.queue_response(200, '{"results": [{"type": "ok", "response": {"type": "execute", "result": {"rows": [[{"type": "wat"}]]}}}, {"type": "ok"}]}')
    with http_client(fake) as client:
        with pytest.raises(TursoConnectionError):
            client.execute("SELECT 1")


def test_nobody_listening_is_a_clear_connection_error_and_quick():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # now nothing listens on this port
    started = time.monotonic()
    with db.TursoClient(f"http://127.0.0.1:{port}", TOKEN) as client:
        with pytest.raises(TursoConnectionError, match="Could not connect"):
            client.execute("SELECT 1")
    assert time.monotonic() - started < 5


def test_a_slow_server_times_out_with_a_clear_message(fake):
    fake.delay = 1.5
    with http_client(fake, read_timeout=0.3) as client:
        with pytest.raises(TursoConnectionError, match="did not answer within"):
            client.execute("SELECT 1")


def test_a_query_error_is_not_a_connection_error(fake):
    with http_client(fake) as client:
        with pytest.raises(TursoQueryError) as caught:
            client.execute("NOT SQL AT ALL")
    assert not isinstance(caught.value, TursoConnectionError)
    assert caught.value.code  # Turso's machine-readable code is kept


def test_no_failure_message_ever_contains_the_token(fake):
    problems = []
    fake.queue_response(500, f"server said {TOKEN}", "text/plain")
    fake.queue_response(401, f'{{"error": "bad token {TOKEN}"}}')
    for _ in range(2):
        with http_client(fake) as client:
            try:
                client.execute("SELECT 1")
            except TursoError as exc:
                problems.append(exc)
    with db.TursoClient(fake.url, "other-token-xyz") as client:
        try:
            client.execute("SELECT 1")
        except TursoError as exc:
            problems.append(exc)
    assert len(problems) == 3
    for exc in problems:
        assert secret_free(exc, TOKEN, "other-token-xyz")
    assert TOKEN not in repr(http_client(fake)) and "****" in repr(http_client(fake))


def test_a_netrc_file_can_not_replace_the_token(fake, tmp_path, monkeypatch):
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login someone password hunter2\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    with http_client(fake) as client:
        client.execute("SELECT 1")
    assert fake.requests_seen[0]["headers"]["authorization"] == f"Bearer {TOKEN}"


def test_missing_requests_package_gives_install_instructions(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name == "requests" or name.startswith("requests."):
            raise ImportError("no requests here")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    with pytest.raises(TursoError, match="pip install -r requirements.txt"):
        db.TursoClient("https://a.turso.io", "t")


# --------------------------------------------- choosing the client ----
def test_open_client_picks_the_client_for_the_mode(fake, tmp_path):
    with db.open_client(Settings("turso", url=fake.url, token=TOKEN)) as remote:
        assert isinstance(remote, db.TursoClient)
        assert remote.execute("SELECT 41 + 1").scalar() == 42
    with db.open_client(Settings("local", local_path=str(tmp_path / "x.db"))) as local:
        assert isinstance(local, LocalClient)


def test_open_client_refuses_when_the_add_on_is_off():
    with pytest.raises(ConfigError, match="not set up"):
        db.open_client(Settings("off"))


# ------------------------------------------- one client per Flask request ----
def make_app(monkeypatch, tmp_path):
    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("OFFLINE_SYNC_LOCAL_DB", str(tmp_path / "flask.db"))
    app = Flask(__name__)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.teardown_appcontext(db.close_client)
    handed_out = []

    @app.route("/ok")
    def ok():
        first = db.get_client()
        handed_out.append(first)
        assert db.get_client() is first  # same client for the whole request
        return str(first.execute("SELECT 7").scalar())

    @app.route("/boom")
    def boom():
        handed_out.append(db.get_client())
        raise RuntimeError("the view crashed")

    @app.route("/unused")
    def unused():
        return "no database needed"

    return app, handed_out


def test_the_request_client_is_closed_after_a_normal_request(monkeypatch, tmp_path):
    app, handed_out = make_app(monkeypatch, tmp_path)
    assert app.test_client().get("/ok").data == b"7"
    assert len(handed_out) == 1 and handed_out[0].closed


def test_the_request_client_is_closed_even_when_the_view_crashes(monkeypatch, tmp_path):
    app, handed_out = make_app(monkeypatch, tmp_path)
    assert app.test_client().get("/boom").status_code == 500
    assert len(handed_out) == 1 and handed_out[0].closed


def test_each_request_gets_its_own_client_and_unused_requests_open_none(monkeypatch, tmp_path):
    app, handed_out = make_app(monkeypatch, tmp_path)
    web = app.test_client()
    web.get("/ok")
    web.get("/ok")
    web.get("/unused")
    assert len(handed_out) == 2 and handed_out[0] is not handed_out[1]
    assert all(c.closed for c in handed_out)


def test_a_request_to_a_server_that_is_off_fails_clearly_and_closes_nothing(monkeypatch, tmp_path):
    app, _ = make_app(monkeypatch, tmp_path)
    monkeypatch.delenv("OFFLINE_SYNC_LOCAL_DB")
    with app.test_request_context():
        with pytest.raises(ConfigError, match="not set up"):
            db.get_client()
        db.close_client()  # nothing to close: must not raise
