"""Offline sync, step 6: tools/turso_peek.py - "what is in Turso right now?" (read-only).

It is run against the fake Turso server (a real https-style client over a real socket on this machine)
and against the local test file.  The promises that matter most: it only ever READS (no row, no table is
created, changed or deleted), it never prints the token, what was typed stays hidden unless asked for
(so the screen can be pasted into a chat), the times are Pakistan time, and a failure is said in plain words.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from blueprints.offline_sync import schema
from blueprints.offline_sync.local_db import LocalClient
from offline_sync_fake_turso import FakeTurso, SqlFailure
from tools import turso_peek

REPO = Path(__file__).resolve().parent.parent
TOKEN = "eyJ-this-is-a-secret-token-0123456789"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        yield server


def turso_env(fake, token=TOKEN):
    return {"TURSO_DATABASE_URL": fake.url, "TURSO_AUTH_TOKEN": token}


def run_tool(environ, *args, ask_hidden=None):
    out = io.StringIO()
    code = turso_peek.main(list(args), environ=environ, stdout=out, ask_hidden=ask_hidden)
    return code, out.getvalue()


PROMISE = {"party_name": "Falcon Traders", "party_type": "Supplier", "amount_minor": 125050, "due_at": "2026-12-26T13:38", "note": "after Friday prayers"}


def make_table(fake):
    con = fake.db()
    con.executescript(schema.SYNC_INBOX_TABLE + ";" + schema.SYNC_INBOX_INDEX + ";")
    con.commit()
    con.close()


def put(fake, uuid, *, status="pending", kind="payment_promise", payload=None, user=3, device="web-3f2a9c1b", created="2026-12-23T10:12:03.456Z",
        received="2026-12-23T10:12:09.100Z", note=None, ref=None, posted_at=None, deleted_at=None):
    con = fake.db()
    con.execute(
        "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, device_id, created_at, updated_at, deleted_at, received_at, "
        "status, status_note, posted_ref, posted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uuid, kind, json.dumps(payload if payload is not None else PROMISE), user, device, created, created, deleted_at, received, status, note, ref, posted_at),
    )
    con.commit()
    con.close()


def fingerprint(fake):
    """Everything in the database file, as one hash: a read-only tool must leave it exactly as it was."""
    con = fake.db()
    try:
        digest = hashlib.sha256()
        for line in con.iterdump():
            digest.update(line.encode("utf-8"))
        return digest.hexdigest()
    finally:
        con.close()


@pytest.fixture
def filled(fake):
    make_table(fake)
    put(fake, "aaaaaaaa-1111-4111-8111-111111111111", status="posted", ref="PP-000001", posted_at="2026-12-23T10:12:10.000Z")
    put(fake, "bbbbbbbb-2222-4222-8222-222222222222", status="pending")
    put(fake, "cccccccc-3333-4333-8333-333333333333", status="rejected", note="The amount is too large (the most is Rs 9,999,999,999,999.99).",
        payload={**PROMISE, "party_name": "Indus Steel", "amount_minor": 10**17})
    return fake


# ---------------------------------------------------------------- what it shows ----
def test_it_counts_the_entries_and_lists_the_newest_first(filled):
    code, text = run_tool(turso_env(filled))
    assert code == 0, text
    assert "Table sync_inbox: 3 entries  (1 pending, 1 posted, 1 rejected)" in text
    assert "Showing the newest 3 of 3, newest first." in text
    assert text.index("#3 ") < text.index("#2 ") < text.index("#1 ")
    assert "DONE - read only, nothing was changed." in text and "FAIL" not in text


def test_neither_the_address_nor_the_token_is_ever_on_the_screen_so_it_can_be_pasted_into_a_chat(filled):
    code, text = run_tool(turso_env(filled))
    host = filled.url.split("//", 1)[1]
    assert code == 0 and TOKEN not in text and filled.url not in text and host not in text and "127.0.0.1" not in text
    assert "Using: your Turso database (its address and token are not shown here)." in text
    code, text = run_tool(turso_env(filled), "--show-text", "--status", "posted")
    assert filled.url not in text and host not in text and TOKEN not in text


def test_each_entry_shows_state_kind_erp_number_user_device_and_a_short_tag(filled):
    code, text = run_tool(turso_env(filled))
    assert code == 0
    assert "#1     posted    payment_promise   ERP number: PP-000001" in text
    assert "#2     pending   payment_promise   ERP number: -" in text
    assert "user 3, device web-3f2a9c1b, tag aaaaaaaa" in text


def entry_block(text, number):
    """The lines that belong to one entry (from its '#n' line to the next entry or the legend)."""
    lines, block, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith(f"#{number} "):
            inside = True
        elif inside and (line.startswith("#") or not line.strip()):
            break
        if inside:
            block.append(line)
    return "\n".join(block)


def test_the_time_it_was_added_to_the_erp_is_shown_only_for_an_entry_that_was(filled):
    code, text = run_tool(turso_env(filled))
    assert "added to the ERP 2026-12-23 15:12:10" in entry_block(text, 1)  # posted 10:12:10 UTC
    assert "added to the ERP" not in entry_block(text, 2)  # still pending
    assert "added to the ERP" not in entry_block(text, 3)  # refused


def test_a_refused_entry_shows_the_reason_in_one_line(filled):
    code, text = run_tool(turso_env(filled))
    assert "note: The amount is too large (the most is Rs 9,999,999,999,999.99)." in text
    assert "rejected  the ERP refused it" in text  # the legend of the three states


def test_times_are_pakistan_time_not_utc(filled):
    code, text = run_tool(turso_env(filled))
    assert "typed 2026-12-23 15:12:03, arrived 2026-12-23 15:12:09" in text  # 10:12 UTC = 15:12 in Pakistan
    assert "10:12:03" not in text


def test_a_time_in_an_unknown_format_is_shown_as_it_is_not_hidden(fake):
    make_table(fake)
    put(fake, "dddddddd-4444-4444-8444-444444444444", created="yesterday evening", received="2026-12-23T10:12:09.100Z")
    code, text = run_tool(turso_env(fake))
    assert code == 0 and "typed yesterday evening" in text


def test_an_entry_deleted_on_the_device_is_marked(fake):
    make_table(fake)
    put(fake, "eeeeeeee-5555-4555-8555-555555555555", deleted_at="2026-12-23T11:00:00.000Z")
    code, text = run_tool(turso_env(fake))
    assert code == 0 and ", deleted on the device" in text


def test_a_long_reason_is_cut_to_one_line(fake):
    make_table(fake)
    put(fake, "ffffffff-6666-4666-8666-666666666666", status="rejected", note="word " * 200 + "\nsecond line")
    code, text = run_tool(turso_env(fake))
    note_lines = [line for line in text.splitlines() if line.strip().startswith("note:")]
    assert len(note_lines) == 1 and len(note_lines[0]) < 140 and note_lines[0].endswith("…")
    assert "second line" not in text


def test_the_legend_is_not_printed_when_there_is_nothing_to_explain(fake):
    make_table(fake)
    code, text = run_tool(turso_env(fake))
    assert code == 0
    assert "Table sync_inbox: 0 entries  (empty)" in text and "Nothing to show." in text
    assert "What the states mean" not in text


# ------------------------------------------------- what was typed stays private ----
def test_what_was_typed_is_not_shown_by_default(filled):
    code, text = run_tool(turso_env(filled))
    for secret in ("Falcon Traders", "Indus Steel", "1,250.50", "after Friday prayers", "2026-12-26"):
        assert secret not in text


def test_the_typed_text_is_not_even_fetched_without_the_option(filled, monkeypatch):
    seen = []
    real = FakeTurso._execute

    def spy(self, con, stmt):
        seen.append(stmt["sql"] if isinstance(stmt, dict) else str(stmt))
        return real(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", spy)
    run_tool(turso_env(filled))
    assert seen and not any("payload" in sql for sql in seen)
    seen.clear()
    run_tool(turso_env(filled), "--show-text")
    assert any("payload" in sql for sql in seen)


def test_show_text_adds_the_name_the_amount_the_due_time_and_the_note(filled):
    code, text = run_tool(turso_env(filled), "--show-text")
    assert code == 0
    assert "typed: Falcon Traders - Supplier - Rs 1,250.50 - due 2026-12-26T13:38 - note: after Friday prayers" in text
    assert "typed: Indus Steel - Supplier - Rs 1,000,000,000,000,000.00" in text


def test_show_text_copes_with_unexpected_shapes_of_data(fake):
    make_table(fake)
    put(fake, "10000000-0000-4000-8000-000000000001", payload=[1, 2, 3])
    put(fake, "10000000-0000-4000-8000-000000000002", kind="stock_count", payload={"item": "Cement", "qty": 40})
    put(fake, "10000000-0000-4000-8000-000000000003", payload={"party_name": "Odd Co", "amount_minor": "abc"})
    put(fake, "10000000-0000-4000-8000-000000000004", payload={"party_name": "Short " + "x" * 400, "amount_minor": 5})
    code, text = run_tool(turso_env(fake), "--show-text")
    assert code == 0, text
    assert "typed: [1, 2, 3]" in text
    assert 'typed: {"item": "Cement", "qty": 40}' in text
    assert "Odd Co - ? - Rs abc" in text
    assert max(len(line) for line in text.splitlines() if line.strip().startswith("typed:")) < 140


# ---------------------------------------------------------------- how much it shows ----
def test_the_default_is_the_newest_ten_and_says_how_many_there_are(fake):
    make_table(fake)
    for number in range(15):
        put(fake, f"20000000-0000-4000-8000-{number:012d}")
    code, text = run_tool(turso_env(fake))
    assert "Showing the newest 10 of 15, newest first." in text
    assert text.count("payment_promise   ERP number") == 10
    assert "#15 " in text and "#6 " in text and "#5 " not in text


def test_limit_and_status_narrow_the_list(filled):
    code, text = run_tool(turso_env(filled), "--limit", "1")
    assert "Showing the newest 1 of 3" in text and "#3 " in text and "#2 " not in text
    code, text = run_tool(turso_env(filled), "--status", "posted")
    assert "Showing the newest 1 of 1 posted" in text and "PP-000001" in text and "#2 " not in text
    code, text = run_tool(turso_env(filled), "--status", "pending", "--limit", "5")
    assert "Showing the newest 1 of 1 pending" in text and "#2 " in text and "PP-000001" not in text


def test_a_state_with_no_entries_says_so(fake):
    make_table(fake)
    put(fake, "30000000-0000-4000-8000-000000000001", status="posted", ref="PP-000009")
    code, text = run_tool(turso_env(fake), "--status", "rejected")
    assert code == 0 and "Nothing to show in the state rejected." in text


@pytest.mark.parametrize("asked, shown", [("0", 1), ("-4", 1), ("9999", 205)])
def test_an_absurd_limit_is_kept_within_bounds(fake, asked, shown):
    make_table(fake)
    for number in range(205):
        put(fake, f"40000000-0000-4000-8000-{number:012d}")
    code, text = run_tool(turso_env(fake), "--limit", asked)
    assert code == 0
    expected = min(shown, 200) if asked == "9999" else shown
    assert f"Showing the newest {expected} of 205" in text


def test_an_unknown_state_is_refused_by_the_command_line(fake):
    with pytest.raises(SystemExit) as stopped:
        run_tool(turso_env(fake), "--status", "done")
    assert stopped.value.code == 2


# ------------------------------------------------------------- read-only ----
def test_it_only_reads_every_statement_is_a_select_or_a_pragma_and_the_data_is_untouched(filled, monkeypatch):
    seen = []
    real = FakeTurso._execute

    def spy(self, con, stmt):
        seen.append((stmt["sql"] if isinstance(stmt, dict) else str(stmt)).strip().upper())
        return real(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", spy)
    before = fingerprint(filled)
    for args in ((), ("--show-text",), ("--status", "posted"), ("--limit", "2")):
        assert run_tool(turso_env(filled), *args)[0] == 0
    assert seen and all(sql.startswith(("SELECT", "PRAGMA")) for sql in seen), seen
    assert not any(re.search(r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|REPLACE)\b", sql) for sql in seen)  # whole words: created_at is fine
    assert fingerprint(filled) == before


def test_a_database_without_the_table_says_so_and_creates_nothing(fake):
    before = fingerprint(fake)
    code, text = run_tool(turso_env(fake))
    assert code == 0, text
    assert "The table sync_inbox is not in this database yet: no device has sent anything here so far." in text
    assert "DONE - read only, nothing was changed." in text
    con = fake.db()
    try:
        assert con.execute("SELECT name FROM sqlite_master WHERE name = 'sync_inbox'").fetchall() == []
    finally:
        con.close()
    assert fingerprint(fake) == before


def test_a_same_named_table_with_other_columns_is_not_read_and_not_changed(fake):
    con = fake.db()
    con.execute("CREATE TABLE sync_inbox (id INTEGER, secret TEXT)")
    con.execute("INSERT INTO sync_inbox VALUES (1, 'do not show me')")
    con.commit()
    con.close()
    before = fingerprint(fake)
    code, text = run_tool(turso_env(fake))
    assert code == 1
    assert "columns are different (id, secret)" in text and "python tools/turso_check.py" in text
    assert "do not show me" not in text
    assert "FAIL - could not read Turso. Nothing in your database was changed." in text
    assert fingerprint(fake) == before


# ------------------------------------------------------------- failures ----
def test_a_wrong_token_fails_in_plain_words_and_shows_no_token(fake):
    make_table(fake)
    code, text = run_tool(turso_env(fake, token="a-wrong-token-9999"))
    assert code == 1
    assert "refused the token" in text and "FAIL - could not read Turso." in text
    assert "a-wrong-token-9999" not in text and TOKEN not in text


def test_an_unreachable_server_fails_in_plain_words(fake):
    environ = turso_env(fake)
    fake.stop()
    code, text = run_tool(environ)
    assert code == 1 and "Could not connect" in text and TOKEN not in text


def test_a_database_that_is_not_turso_fails_in_plain_words(fake):
    fake.queue_response(200, "<html>captive portal</html>", "text/html")
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "expected format" in text


def test_nothing_set_and_nobody_to_ask_fails_with_a_way_out():
    code, text = run_tool({})
    assert code == 1
    assert "Nothing is set up yet" in text and "it will ask you for the address and the token" in text
    assert "export " not in text  # never a command line with a secret in it


def test_a_command_turso_refuses_is_reported_with_what_turso_said_and_exit_code_1(filled, monkeypatch):
    real = FakeTurso._execute

    def refuse_the_list(self, con, stmt):
        if "ORDER BY id DESC" in stmt["sql"]:
            raise SqlFailure(f"SQLite error: no such column: posted_ref (token {TOKEN})", "SQLITE_ERROR")
        return real(self, con, stmt)

    monkeypatch.setattr(FakeTurso, "_execute", refuse_the_list)
    before = fingerprint(filled)
    code, text = run_tool(turso_env(filled))
    assert code == 1
    assert "Turso rejected a command:" in text and "no such column: posted_ref" in text
    assert "FAIL - could not read Turso. Nothing in your database was changed." in text and "DONE" not in text
    assert TOKEN not in text
    assert fingerprint(filled) == before


def test_the_token_is_scrubbed_even_from_an_unexpected_problem(fake, monkeypatch):
    def explode(client):
        raise RuntimeError(f"something odd with {TOKEN} inside")

    monkeypatch.setattr(turso_peek, "schema_status", explode)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "Unexpected problem (RuntimeError)" in text
    assert TOKEN not in text and "****" in text


def test_ctrl_c_stops_politely_and_closes_the_connection(fake, monkeypatch):
    closed = []
    real_open = turso_peek.open_client

    def open_and_watch(settings):
        client = real_open(settings)
        original_close = client.close
        client.close = lambda: (closed.append(True), original_close())[1]
        return client

    def interrupt(client):
        raise KeyboardInterrupt

    monkeypatch.setattr(turso_peek, "open_client", open_and_watch)
    monkeypatch.setattr(turso_peek, "schema_status", interrupt)
    code, text = run_tool(turso_env(fake))
    assert code == 1 and "You stopped it (Ctrl+C)." in text and closed == [True]


def test_the_connection_is_closed_after_a_normal_run_too(filled, monkeypatch):
    closed = []
    real_open = turso_peek.open_client

    def open_and_watch(settings):
        client = real_open(settings)
        original_close = client.close
        client.close = lambda: (closed.append(True), original_close())[1]
        return client

    monkeypatch.setattr(turso_peek, "open_client", open_and_watch)
    assert run_tool(turso_env(filled))[0] == 0 and closed == [True]


# --------------------------------------------------- asking for the address and the token ----
def scripted(*answers):
    queue = list(answers)

    def ask(prompt):
        ask.asked.append(prompt)
        if not queue:
            raise AssertionError(f"asked an unexpected question: {prompt!r}")
        return queue.pop(0)

    ask.asked = []
    return ask


def test_asking_for_both_works_and_the_token_never_appears_on_screen(filled):
    ask = scripted(filled.url, TOKEN)
    code, text = run_tool({}, ask_hidden=ask)
    assert code == 0, text
    assert [q.strip() for q in ask.asked] == ["Address:", "Token:"]
    assert TOKEN not in text
    assert "Table sync_inbox: 3 entries" in text


def test_nothing_is_asked_when_both_settings_are_already_there(filled):
    ask = scripted()
    code, text = run_tool(turso_env(filled), ask_hidden=ask)
    assert code == 0 and ask.asked == []
    assert "Using the address and the token that are already set in this console." in text


def test_a_wrong_token_typed_at_the_prompt_is_refused_in_plain_words_and_never_shown(filled):
    code, text = run_tool({}, ask_hidden=scripted(filled.url, "wrong-token-typed-in"))
    assert code == 1 and "refused the token" in text and "wrong-token-typed-in" not in text


def test_three_bad_answers_stop_it_before_anything_is_read(fake):
    code, text = run_tool({}, ask_hidden=scripted("", "", ""))
    assert code == 1 and "No usable address was given after 3 tries." in text
    assert "FAIL - could not read Turso. Nothing in your database was changed." in text


# --------------------------------------------------------------- local test file ----
def test_the_local_test_file_works_and_says_it_is_not_turso(tmp_path):
    path = tmp_path / "local.db"
    client = LocalClient(str(path))
    schema.ensure_schema(client)
    client.execute(
        "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        ["50000000-0000-4000-8000-000000000001", "payment_promise", json.dumps(PROMISE), 7, "2026-12-23T10:00:00.000Z", "2026-12-23T10:00:00.000Z"],
    )
    client.close()
    code, text = run_tool({"OFFLINE_SYNC_LOCAL_DB": str(path)})
    assert code == 0, text
    assert "Using: the LOCAL TEST FILE (OFFLINE_SYNC_LOCAL_DB), not Turso." in text and "Table sync_inbox: 1 entry  (1 pending)" in text
    assert "its address and token are not shown" not in text  # the wrong sentence for a local file


# --------------------------------------------------------------- as a real script ----
def test_the_script_runs_on_its_own_with_exit_codes_and_no_token_in_the_output(filled):
    env = {**os.environ, **turso_env(filled), "NO_PROXY": "127.0.0.1,localhost"}
    done = subprocess.run([sys.executable, "tools/turso_peek.py"], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "DONE" in done.stdout and TOKEN not in done.stdout + done.stderr
    broken = {**env, "TURSO_AUTH_TOKEN": "wrong-token-for-script"}
    done = subprocess.run([sys.executable, "tools/turso_peek.py"], cwd=REPO, env=broken, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "FAIL" in done.stdout
    assert "wrong-token-for-script" not in done.stdout + done.stderr


def test_help_works_and_the_script_can_be_started_from_another_folder(tmp_path):
    done = subprocess.run(
        [sys.executable, str(REPO / "tools" / "turso_peek.py"), "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0 and "--show-text" in done.stdout and "--status" in done.stdout


def test_the_script_does_not_wait_for_typing_when_there_is_no_console():
    done = subprocess.run(
        [sys.executable, "tools/turso_peek.py"], cwd=REPO, env={k: v for k, v in os.environ.items() if not k.startswith(("TURSO_", "OFFLINE_SYNC"))},
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert done.returncode == 1 and "Nothing is set up yet" in done.stdout
