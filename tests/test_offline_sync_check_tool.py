"""Offline sync, step 3: tools/turso_check.py - the 2-minute check you run on PythonAnywhere.

It is run against the fake Turso server (a real https-style client over a real socket
on this machine) and against the local test file.  The most important promises:
it says PASS or FAIL clearly, it never prints the token, it leaves no test row
behind, and it never touches rows or tables that are not its own.
"""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from blueprints.offline_sync import schema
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
    for number in range(1, 6):
        assert f"[{number}/5]" in text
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
    inserts = [s for s in seen if s["sql"].startswith("INSERT INTO sync_inbox")]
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
def test_nothing_set_fails_at_step_1_and_shows_how_to_set_it_without_asking_for_secrets():
    code, text = run_tool({})
    assert code == 1
    assert "FAIL - stopped at step 1 of 5" in text
    assert "export TURSO_DATABASE_URL=" in text and "read -rs" in text  # the token is typed hidden, never on the command line
    assert "Nothing in your database was changed" in text


def test_half_set_fails_at_step_1_with_the_plain_message():
    code, text = run_tool({"TURSO_DATABASE_URL": "libsql://my-db-org.turso.io"})
    assert code == 1
    assert "TURSO_AUTH_TOKEN is missing" in text and "stopped at step 1" in text


def test_a_wrong_token_fails_at_step_2_and_never_shows_either_token(fake):
    code, text = run_tool(turso_env(fake, token="a-wrong-token-9999"))
    assert code == 1
    assert "stopped at step 2 of 5" in text and "refused the token" in text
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
    assert "stopped at step 3 of 5" in text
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
    assert "stopped at step 4 of 5" in text and "no test rows today" in text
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
