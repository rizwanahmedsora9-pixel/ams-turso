"""Offline sync, steps 3-4: tools/turso_check.py - the 2-minute check you run on PythonAnywhere.

It is run against the fake Turso server (a real https-style client over a real socket
on this machine) and against the local test file.  The most important promises:
it says PASS or FAIL clearly, it never prints the token, it leaves no test row
behind, and it never touches rows or tables that are not its own.  Step 5 of the check (added
with build step 4) runs the very commands POST /api/sync uses against the real Turso; its tests
break each rule on purpose and expect the check to notice.
"""
import getpass
import io
import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from blueprints.offline_sync import inbox, schema
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso
from tools import turso_check

REPO = Path(__file__).resolve().parent.parent
TOKEN = "eyJ-this-is-a-secret-token-0123456789"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        yield server


def run_tool(environ):
    out = io.StringIO()
    code = turso_check.main([], environ=environ, stdout=out)
    return code, out.getvalue()


def turso_env(fake, token=TOKEN):
    return {"TURSO_DATABASE_URL": fake.url, "TURSO_AUTH_TOKEN": token}


def rows(fake, sql="SELECT entity_type, client_uuid FROM sync_inbox"):
    con = fake.db()
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# ------------------------------------------------------------- PASS ----
def test_a_fresh_database_passes_creates_the_table_and_leaves_no_test_row(fake):
    code, text = run_tool(turso_env(fake))
    assert code == 0, text
    assert "PASS" in text and "FAIL" not in text
    assert "PASS - Turso is ready for the offline-sync add-on." in text  # the exact line the owner is told to look for
    assert "local test file" not in text.lower()
    for number in range(1, 7):
        assert f"[{number}/6]" in text
    assert "created just now" in text
    assert rows(fake) == []  # the test row was removed
    assert schema.EXPECTED_COLUMNS == tuple(r[1] for r in rows(fake, "PRAGMA table_info(sync_inbox)"))


def test_running_it_twice_is_fine_and_reports_the_table_as_already_there(fake):
    assert run_tool(turso_env(fake))[0] == 0
    code, text = run_tool(turso_env(fake))
    assert code == 0 and "already there" in text and "created just now" not in text


def test_the_token_is_never_printed_but_its_length_is(fake):
    code, text = run_tool(turso_env(fake))
    assert code == 0
    assert TOKEN not in text
    assert f"token set, {len(TOKEN)} characters" in text


def test_real_data_in_the_table_is_left_alone_and_counted(fake):
    run_tool(turso_env(fake))
    con = fake.db()
    con.execute(
        "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) "
        "VALUES ('real-1', 'payment_promise', '{}', 7, '2026-12-22T09:00:00.000Z', '2026-12-22T09:00:00.000Z')"
    )
    con.commit()
    con.close()
    code, text = run_tool(turso_env(fake))
    assert code == 0 and "1 pending" in text
    assert rows(fake) == [("payment_promise", "real-1")]


def test_an_older_interrupted_run_is_cleaned_up_but_only_its_own_rows(fake):
    run_tool(turso_env(fake))
    con = fake.db()
    for tag, kind in (("leftover", "_selfcheck"), ("keep-a", "payment_promise"), ("keep-b", "_selfcheck_not_ours")):
        con.execute(
            "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) "
            "VALUES (?, ?, '{}', 1, '2026-12-22T09:00:00.000Z', '2026-12-22T09:00:00.000Z')",
            (tag, kind),
        )
    con.commit()
    con.close()
    assert run_tool(turso_env(fake))[0] == 0
    assert sorted(rows(fake)) == [("_selfcheck_not_ours", "keep-b"), ("payment_promise", "keep-a")]


def test_the_test_row_has_the_documented_shape(fake, monkeypatch):
    """It writes Urdu text and a big number, and checks they come back identical."""
    seen = []
    real_execute = FakeTurso._execute

    def spy(self, con, stmt):
        seen.append(stmt)
        return real_execute(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", spy)
    assert run_tool(turso_env(fake))[0] == 0
    inserts = [s for s in seen if s["sql"].startswith("INSERT INTO sync_inbox")]  # step 5 saves through the upsert (not this text)
    assert len(inserts) == 1
    args = [a["value"] for a in inserts[0]["args"]]
    assert args[0].startswith("selfcheck-") and args[1] == "_selfcheck"
    assert json.loads(args[2]) == {"selfcheck": True, "urdu": "ٹیسٹ", "number": 12345678901234}


def test_local_test_file_mode_passes_with_a_clear_warning(tmp_path):
    code, text = run_tool({"OFFLINE_SYNC_LOCAL_DB": str(tmp_path / "local.db")})
    assert code == 0
    assert "LOCAL TEST FILE" in text
    assert "PASS (local test file only) - this did NOT check Turso." in text
    assert "Turso is ready" not in text  # a local-only run must never claim the real Turso is ready


# ------------------------------------------------------------- FAIL ----
def test_nothing_set_and_nobody_to_ask_fails_at_step_1_without_command_lines_to_copy():
    code, text = run_tool({})  # no console to ask in, e.g. started from a script
    assert code == 1
    assert "FAIL - stopped at step 1 of 6" in text
    assert "it will ask you" in text and "TURSO_DATABASE_URL" in text and "TURSO_AUTH_TOKEN" in text
    # the old "export ... / read -rs -p ..." lines were easy to get wrong (the token ended up on screen): never shown again
    assert "export " not in text and "read -rs" not in text
    assert "Nothing in your database was changed" in text


def test_half_set_fails_at_step_1_with_the_plain_message():
    code, text = run_tool({"TURSO_DATABASE_URL": "libsql://my-db-org.turso.io"})
    assert code == 1
    assert "TURSO_AUTH_TOKEN is missing" in text and "stopped at step 1" in text


def test_a_wrong_token_fails_at_step_2_and_never_shows_either_token(fake):
    code, text = run_tool(turso_env(fake, token="a-wrong-token-9999"))
    assert code == 1
    assert "stopped at step 2 of 6" in text and "refused the token" in text
    assert "a-wrong-token-9999" not in text and TOKEN not in text
    assert "Nothing in your database was changed" in text
    assert rows(fake, "SELECT name FROM sqlite_master WHERE name = 'sync_inbox'") == []


def test_an_unreachable_server_fails_at_step_2_with_plain_words(fake):
    environ = turso_env(fake)
    fake.stop()
    code, text = run_tool(environ)
    assert code == 1
    assert "stopped at step 2" in text and "Could not connect" in text
    assert TOKEN not in text


def test_a_database_that_is_not_turso_fails_at_step_2(fake):
    fake.queue_response(200, "<html>captive portal</html>", "text/html")
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "stopped at step 2" in text and "expected format" in text


def test_a_same_named_table_with_other_columns_is_reported_and_left_untouched(fake):
    con = fake.db()
    con.execute("CREATE TABLE sync_inbox (id INTEGER, note TEXT)")
    con.execute("INSERT INTO sync_inbox VALUES (1, 'old experiment')")
    con.commit()
    con.close()
    code, text = run_tool(turso_env(fake))
    assert code == 1
    assert "stopped at step 3 of 6" in text
    assert "id, note" in text and "DROP TABLE sync_inbox" in text
    assert rows(fake, "SELECT id, note FROM sync_inbox") == [(1, "old experiment")]
    assert "Nothing in your database was changed" in text


def test_a_failure_after_the_table_was_created_says_so_and_leaves_no_test_row(fake):
    # Make the test-row INSERT fail: a trigger on the fake's database refuses test rows.
    run_tool(turso_env(fake))
    con = fake.db()
    con.execute(
        "CREATE TRIGGER no_selfcheck BEFORE INSERT ON sync_inbox WHEN NEW.entity_type = '_selfcheck' "
        "BEGIN SELECT RAISE(ABORT, 'no test rows today'); END"
    )
    con.commit()
    con.close()
    code, text = run_tool(turso_env(fake))
    assert code == 1
    assert "stopped at step 4 of 6" in text and "no test rows today" in text
    assert rows(fake) == []


def test_the_token_is_scrubbed_even_from_an_unexpected_error(fake, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError(f"something odd with {TOKEN} inside")

    monkeypatch.setattr(turso_check, "ensure_schema", explode)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "Unexpected problem (RuntimeError)" in text
    assert TOKEN not in text and "****" in text


# --------------------------------------------------- as a real script ----
def test_the_script_runs_on_its_own_with_exit_codes_and_no_token_in_the_output(fake, tmp_path):
    import os

    env = {**os.environ, **turso_env(fake), "NO_PROXY": "127.0.0.1,localhost"}
    done = subprocess.run(
        [sys.executable, "tools/turso_check.py"], cwd=REPO, env=env, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "PASS" in done.stdout
    assert TOKEN not in done.stdout + done.stderr

    broken = {**env, "TURSO_AUTH_TOKEN": "wrong-token-for-script"}
    done = subprocess.run(
        [sys.executable, "tools/turso_check.py"], cwd=REPO, env=broken, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 1 and "FAIL" in done.stdout
    assert "wrong-token-for-script" not in done.stdout + done.stderr


def test_help_works_and_the_script_can_be_started_from_another_folder(tmp_path):
    done = subprocess.run(
        [sys.executable, str(REPO / "tools" / "turso_check.py"), "--help"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0 and "Turso" in done.stdout


# --------------------------------------------- asking for the address and the token ----
def scripted(*answers):
    """A stand-in for the hidden prompt: hands out the answers in order and remembers the questions."""
    queue = list(answers)

    def ask(prompt):
        ask.asked.append(prompt)
        if not queue:
            raise AssertionError(f"asked an unexpected question: {prompt!r}")
        value = queue.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    ask.asked, ask.left = [], queue
    return ask


def run_asking(environ, *answers):
    out = io.StringIO()
    ask = scripted(*answers)
    code = turso_check.main([], environ=environ, stdout=out, ask_hidden=ask)
    return code, out.getvalue(), ask


def questions(ask):
    return [prompt.strip() for prompt in ask.asked]


def test_asking_for_both_passes_and_the_token_never_appears_on_screen(fake):
    code, text, ask = run_asking({}, fake.url, TOKEN)
    assert code == 0, text
    assert "PASS - Turso is ready for the offline-sync add-on." in text
    assert questions(ask) == ["Address:", "Token:"] and ask.left == []
    assert TOKEN not in text
    assert f"the token has {len(TOKEN)} characters (it is not shown)" in text
    assert f"Got it: {fake.url}" in text  # the address is shown back so the person can see what was understood
    assert "Before I start" in text and "NOTHING shows on the screen" in text
    for number in range(1, 7):
        assert f"[{number}/6]" in text


def test_only_what_is_missing_is_asked(fake):
    code, text, ask = run_asking({"TURSO_DATABASE_URL": fake.url}, TOKEN)
    assert code == 0 and questions(ask) == ["Token:"]
    assert "Using the address already set in this console" in text and TOKEN not in text

    code, text, ask = run_asking({"TURSO_AUTH_TOKEN": TOKEN}, fake.url)
    assert code == 0 and questions(ask) == ["Address:"]
    assert "Using the token already set in this console" in text and TOKEN not in text


def test_an_empty_setting_left_over_in_the_console_counts_as_missing(fake):
    # "export TURSO_AUTH_TOKEN" after an empty "read" leaves an empty setting behind
    code, text, ask = run_asking({"TURSO_DATABASE_URL": fake.url, "TURSO_AUTH_TOKEN": ""}, TOKEN)
    assert code == 0 and questions(ask) == ["Token:"]


def test_nothing_is_asked_when_both_settings_are_already_there_and_it_says_so(fake):
    code, text, ask = run_asking(turso_env(fake))
    assert code == 0 and ask.asked == [] and "Before I start" not in text
    # leftovers from an earlier try must not be used silently: say it, and say how to clear them
    assert "already set in this console" in text and "unset TURSO_DATABASE_URL TURSO_AUTH_TOKEN" in text
    assert TOKEN not in text


def test_local_test_file_mode_never_asks(tmp_path):
    code, text, ask = run_asking({"OFFLINE_SYNC_LOCAL_DB": str(tmp_path / "local.db")})
    assert code == 0 and ask.asked == []


@pytest.mark.parametrize(
    "bad, explained_as",
    [
        ("libsql://<your-database>.turso.io", "fill-in marks"),
        ("libsql://<your-database>.[turso.io](http://turso.io)", "fill-in marks"),
        ("libsql://x.[turso.io](http://turso.io)", "link text"),
        ("ams-erp-sync", "only a name"),
        (TOKEN, "That is the TOKEN, not the address"),
        ("", "Nothing arrived"),
    ],
)
def test_a_wrong_address_is_explained_and_asked_again(fake, bad, explained_as):
    code, text, ask = run_asking({}, bad, fake.url, TOKEN)
    assert code == 0, text
    assert explained_as in text
    assert questions(ask) == ["Address:", "Address:", "Token:"]
    assert TOKEN not in text  # not even when the token was pasted into the address question
    assert "TURSO_DATABASE_URL" not in text  # somebody answering a question was never told about a setting


@pytest.mark.parametrize(
    "bad, explained_as",
    [
        ("", "Nothing arrived"),
        ("libsql://x.turso.io", "looks like the ADDRESS"),
        ("abc def", "space or a line break"),
        ("abc\ndef", "space or a line break"),
    ],
)
def test_a_wrong_token_is_explained_and_asked_again(fake, bad, explained_as):
    code, text, ask = run_asking({}, fake.url, bad, TOKEN)
    assert code == 0, text
    assert explained_as in text
    assert questions(ask) == ["Address:", "Token:", "Token:"]
    assert "abc def" not in text and "abc\ndef" not in text


def test_quotes_spaces_and_a_line_break_around_what_was_pasted_are_forgiven(fake):
    code, text, ask = run_asking({}, f"  '{fake.url}'  ", f' "{TOKEN}"\n')
    assert code == 0, text
    assert questions(ask) == ["Address:", "Token:"]


def test_a_token_that_does_not_look_like_one_gets_a_note_but_is_still_tried(fake):
    code, text, ask = run_asking({}, fake.url, "a-wrong-token-" + "9" * 120)
    assert code == 1 and "stopped at step 2 of 6" in text and "refused the token" in text  # Turso decides
    assert "Note: Turso tokens usually start with eyJ" in text
    assert "a-wrong-token-" not in text


def test_a_wrong_token_typed_at_the_prompt_is_refused_at_step_2_in_plain_words(fake):
    code, text, _ask = run_asking({}, fake.url, "eyJ" + "x" * 150)
    assert code == 1 and "stopped at step 2 of 6" in text
    assert "refused the token" in text and "Create token" in text
    assert "turso db tokens create" not in text  # no command-line tool is needed
    assert "Note: Turso tokens usually" not in text  # it has the usual look, so no note
    assert "Nothing in your database was changed" in text


@pytest.mark.parametrize(
    "answers, said",
    [
        (["", "", ""], "No usable address was given after 3 tries"),
        (["bad address <>", "ams-erp-sync", ""], "No usable address was given after 3 tries"),
        ([EOFError(), EOFError(), EOFError()], "No usable address was given after 3 tries"),
    ],
)
def test_three_bad_answers_stop_before_step_1_and_change_nothing(fake, answers, said):
    code, text, _ask = run_asking({}, *answers)
    assert code == 1
    assert said in text and "FAIL - stopped before step 1." in text
    assert "Nothing in your database was changed" in text
    assert "[1/6]" not in text and "FAILED" not in text
    assert rows(fake, "SELECT name FROM sqlite_master WHERE name = 'sync_inbox'") == []


def test_three_bad_tokens_also_stop_before_step_1(fake):
    code, text, ask = run_asking({}, fake.url, "", "", "")
    assert code == 1 and "No usable token was given after 3 tries" in text
    assert "FAIL - stopped before step 1." in text and "[1/6]" not in text
    assert questions(ask) == ["Address:", "Token:", "Token:", "Token:"]


def test_ctrl_c_while_being_asked_stops_politely_and_changes_nothing(fake):
    code, text, _ask = run_asking({}, fake.url, KeyboardInterrupt())
    assert code == 1
    assert "You stopped the check" in text and "FAIL - stopped before step 1." in text
    assert "Nothing in your database was changed" in text and "Traceback" not in text


def test_ctrl_c_in_the_middle_of_the_check_still_removes_the_test_row(fake, monkeypatch):
    real = turso_check.ensure_schema

    def create_then_stop(client):
        real(client)
        raise KeyboardInterrupt

    monkeypatch.setattr(turso_check, "ensure_schema", create_then_stop)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "You stopped the check" in text and "stopped at step 3 of 6" in text
    assert rows(fake) == []


def test_the_token_is_scrubbed_from_a_failure_even_before_the_settings_were_read(fake, monkeypatch):
    # an unexpected problem while asking must not carry the token to the screen either
    def explode(*args, **kwargs):
        raise RuntimeError(f"odd {TOKEN} odd")

    monkeypatch.setattr(turso_check, "normalize_url", explode)
    code, text, _ask = run_asking({"TURSO_AUTH_TOKEN": TOKEN}, "libsql://a.turso.io")
    assert code == 1 and "Unexpected problem (RuntimeError)" in text
    assert TOKEN not in text and "****" in text


def test_the_real_prompt_refuses_to_run_where_typing_cannot_be_hidden(monkeypatch):
    def cannot_hide(prompt="", stream=None):
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)
        return "this must never be read"

    monkeypatch.setattr(turso_check.getpass, "getpass", cannot_hide)
    with pytest.raises(turso_check.Failed) as caught:
        turso_check.terminal_hidden_prompt("Token: ")
    assert "cannot hide" in caught.value.what


def test_the_script_does_not_wait_for_typing_when_there_is_no_console():
    env = {k: v for k, v in os.environ.items() if not k.startswith("TURSO_") and k != "OFFLINE_SYNC_LOCAL_DB"}
    done = subprocess.run(
        [sys.executable, "tools/turso_check.py"], cwd=REPO, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.returncode == 1 and "stopped at step 1 of 6" in done.stdout
    assert "Before I start" not in done.stdout  # it did not try to ask anything


@pytest.mark.skipif(sys.platform == "win32", reason="needs a Unix pseudo-terminal")
def test_in_a_real_terminal_the_questions_are_hidden_and_the_check_passes(fake):
    """The real script in a real (pseudo) terminal, typed into like a person would:
    wait for each question, type the answer, and prove the token never appeared on the screen."""
    import pty
    import select
    import time

    env = {k: v for k, v in os.environ.items() if not k.startswith("TURSO_") and k != "OFFLINE_SYNC_LOCAL_DB"}
    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost", PYTHONUNBUFFERED="1")
    pid, master = pty.fork()
    if pid == 0:  # the child becomes the script (nothing else runs in it)
        os.chdir(REPO)
        os.execve(sys.executable, [sys.executable, "tools/turso_check.py"], env)

    plan = [(b"Address: ", fake.url.encode() + b"\n"), (b"Token: ", TOKEN.encode() + b"\n")]
    seen, answered, deadline = b"", 0, time.monotonic() + 90
    try:
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.5)[0]:
                try:
                    chunk = os.read(master, 4096)
                except OSError:  # Linux says this when the child has finished
                    break
                if not chunk:
                    break
                seen += chunk
            if answered < len(plan) and plan[answered][0] in seen:
                os.write(master, plan[answered][1])  # typed only AFTER the question is showing (echo is off by then)
                answered += 1
        _, status = os.waitpid(pid, 0)
    finally:
        try:
            os.kill(pid, 9)  # only if something went wrong and it is still running
        except OSError:
            pass
    screen = seen.decode("utf-8", "replace")
    assert answered == 2, screen
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, screen
    assert "PASS - Turso is ready for the offline-sync add-on." in screen
    assert TOKEN not in screen  # THE point: what was pasted at the Token question never showed
    assert f"the token has {len(TOKEN)} characters (it is not shown)" in screen


# ------------------------------------- step 5: the commands the sync route uses ----
def spy_statements(monkeypatch):
    """Remember every statement the fake Turso is asked to run."""
    seen = []
    real = FakeTurso._execute

    def spy(self, con, stmt):
        seen.append(stmt["sql"])
        return real(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", spy)
    return seen


def test_step_5_uses_exactly_the_statements_the_sync_route_uses_and_leaves_nothing_behind(fake, monkeypatch):
    seen = spy_statements(monkeypatch)
    code, text = run_tool(turso_env(fake))
    assert code == 0, text
    assert "[5/6] Trying the sync commands" in text and "saved, repeated, edited, locked, 25 at once" in text
    for sql in (inbox.UPSERT_SQL, inbox.READ_BACK_SQL, inbox.PENDING_SQL, inbox.MARK_POSTED_SQL, inbox.MARK_REJECTED_SQL):
        assert sql in seen  # the check would be worthless if it tried something else than the route does
    assert rows(fake) == []


def test_step_5_sends_the_biggest_request_the_route_can_make_as_one_request(fake):
    assert run_tool(turso_env(fake))[0] == 0
    biggest = max(
        sum(1 for r in seen["json"]["requests"] if r["type"] == "execute")
        for seen in fake.requests_seen
        if seen["json"] and seen["path"] == "/v2/pipeline"
    )
    # 25 entries x (save + read back) + the two table statements
    assert biggest == 2 * inbox.PENDING_BATCH + len(schema.SCHEMA_STATEMENTS)


def test_step_5_saves_only_marked_rows_for_owner_number_0(fake, monkeypatch):
    saved = []
    real = FakeTurso._execute

    def spy(self, con, stmt):
        if stmt["sql"] == inbox.UPSERT_SQL:
            saved.append([a.get("value") for a in stmt["args"]])
        return real(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", spy)
    assert run_tool(turso_env(fake))[0] == 0
    assert len(saved) == 5 + inbox.PENDING_BATCH  # five saves of the first entry, then 25 at once
    assert {row[1] for row in saved} == {"_selfcheck"}  # the marker: the only rows the tool ever deletes
    assert {row[3] for row in saved} == {"0"}  # owner number 0 (integers travel as text): no real sync can ever see them
    assert {row[4] for row in saved} == {"turso_check"}


def test_step_5_only_ever_touches_its_own_test_rows(fake):
    run_tool(turso_env(fake))
    con = fake.db()
    con.executemany(
        "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at, status) "
        "VALUES (?, ?, '{}', ?, '2026-12-22T09:00:00.000Z', '2026-12-22T09:00:00.000Z', ?)",
        [("real-a", "payment_promise", 7, "pending"), ("real-b", "payment_promise", 0, "pending"), ("real-c", "payment_promise", 7, "posted")],
    )
    con.commit()
    con.close()
    code, text = run_tool(turso_env(fake))
    assert code == 0, text
    assert sorted(rows(fake)) == [("payment_promise", "real-a"), ("payment_promise", "real-b"), ("payment_promise", "real-c")]
    assert rows(fake, "SELECT client_uuid, status FROM sync_inbox ORDER BY client_uuid") == [
        ("real-a", "pending"), ("real-b", "pending"), ("real-c", "posted"),
    ]  # untouched, even the one owned by number 0 (it is not a test row: wrong marker)


def test_leftover_test_rows_of_an_interrupted_run_do_not_confuse_step_5(fake):
    run_tool(turso_env(fake))
    con = fake.db()
    con.executemany(
        "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) "
        "VALUES (?, '_selfcheck', '{}', 0, '2026-12-01T09:00:00.000Z', '2026-12-01T09:00:00.000Z')",
        [(f"left-{i:03d}",) for i in range(40)],  # more than one waiting list holds
    )
    con.commit()
    con.close()
    code, text = run_tool(turso_env(fake))
    assert code == 0, text
    assert rows(fake) == []


def test_a_command_turso_refuses_stops_at_step_5_and_says_what_turso_said(fake, monkeypatch):
    monkeypatch.setattr(inbox, "UPSERT_SQL", "INSERT INTO table_that_does_not_exist VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    code, text = run_tool(turso_env(fake))
    assert code == 1
    assert "stopped at step 5 of 6" in text
    assert "Turso refused one of the commands the offline sync uses" in text
    assert "no such table" in text and "the fix is in my code" in text
    assert TOKEN not in text
    assert rows(fake) == []  # the test rows are removed even so


@pytest.mark.parametrize(
    "broken, replacement, should_say",
    [
        pytest.param(  # an older edit overwrites a newer one
            "WHERE excluded.updated_at > sync_inbox.updated_at", "WHERE 1", "an older edit should be refused", id="older-edit-wins"
        ),
        pytest.param(  # an entry that is already in the ERP can still be changed
            "AND sync_inbox.status IN ('pending', 'rejected')", "AND 1", "an entry already in the ERP should be locked", id="no-lock"
        ),
    ],
)
def test_the_check_notices_when_a_rule_of_the_save_command_is_broken(fake, monkeypatch, broken, replacement, should_say):
    assert inbox.UPSERT_SQL.count(broken) == 1, "the test needs updating: the save command changed"
    monkeypatch.setattr(inbox, "UPSERT_SQL", inbox.UPSERT_SQL.replace(broken, replacement))
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "stopped at step 5 of 6" in text, text
    assert "did not behave as they should" in text and should_say in text
    assert rows(fake) == []


def test_the_check_notices_when_a_newer_edit_is_never_applied(fake, monkeypatch):
    monkeypatch.setattr(inbox, "UPSERT_SQL", inbox.UPSERT_SQL.split("DO UPDATE")[0] + "DO NOTHING")
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "stopped at step 5 of 6" in text
    assert "did not behave as they should" in text and "a newer edit should be accepted" in text
    assert rows(fake) == []


def test_the_check_notices_when_an_answer_can_be_overwritten(fake, monkeypatch):
    broken = inbox.MARK_REJECTED_SQL.replace("AND status = 'pending'", "")
    assert broken != inbox.MARK_REJECTED_SQL
    monkeypatch.setattr(inbox, "MARK_REJECTED_SQL", broken)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "stopped at step 5 of 6" in text
    assert "an answer that was given once should not be overwritten" in text
    assert rows(fake) == []


def test_the_check_notices_when_sending_an_entry_twice_makes_two_rows(fake, monkeypatch):
    # the save command without any "already there?" rule: the second send is refused by the table's UNIQUE rule
    monkeypatch.setattr(inbox, "UPSERT_SQL", inbox.UPSERT_SQL.split("ON CONFLICT")[0])
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "stopped at step 5 of 6" in text
    assert "Turso refused one of the commands" in text and "UNIQUE" in text
    assert rows(fake) == []


def test_ctrl_c_during_step_5_still_removes_the_test_rows(fake, monkeypatch):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(inbox, "mark_results", stop)  # by then rows have been saved
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "You stopped the check" in text and "stopped at step 5 of 6" in text
    assert rows(fake) == []


def test_the_token_is_scrubbed_from_an_unexpected_problem_in_step_5(fake, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError(f"odd thing with {TOKEN} inside")

    monkeypatch.setattr(inbox, "pending_for", explode)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "Unexpected problem (RuntimeError)" in text and "stopped at step 5 of 6" in text
    assert TOKEN not in text and "****" in text
    assert rows(fake) == []
