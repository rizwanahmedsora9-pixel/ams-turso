#!/usr/bin/env python3
"""Two-minute check: can this computer use your Turso database?

Run it in a Bash console (on PythonAnywhere, or on your own computer) from the
project folder, with the virtualenv switched on:

    source .venv/bin/activate        (use the path of your own virtualenv)
    python tools/turso_check.py

It asks for the two things it needs from your Turso account: the database ADDRESS
(starts with libsql://) and the TOKEN (the secret).  Both go into hidden prompts, so
nothing you paste shows on the screen, nothing lands in the console history and nothing
is saved.  (When TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are already set in the
environment it asks for nothing, which is also how a script can run it.)

What it does, in order:

    1  reads the two settings (and never prints the token)
    2  connects to Turso and says hello
    3  creates the table "sync_inbox" if it is not there yet  <- the ONLY lasting change
    4  writes one marked test row and reads it back
    5  tries the commands the offline sync uses (save, send twice, newer edit, older edit,
       "already in the ERP" lock, 25 entries at once) on marked test rows
    6  deletes the test rows again

It touches nothing else: the contents of your other tables are never read or changed
(it only looks at the list of table names, to see whether sync_inbox is already there).
The test rows carry the marker "_selfcheck" and the owner number 0, so no real sync can
ever pick them up; step 6 removes them.
It ends with PASS (exit code 0) or FAIL (exit code 1) and says what to do next.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import uuid
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from blueprints.offline_sync.config import (
        ENV_LOCAL_DB,
        ENV_TOKEN,
        ENV_URL,
        ConfigError,
        clean_value,
        load_settings,
        normalize_url,
    )
    from blueprints.offline_sync.db import (
        TursoAuthError,
        TursoConnectionError,
        TursoError,
        TursoQueryError,
        open_client,
    )
    from blueprints.offline_sync import inbox
    from blueprints.offline_sync.schema import ensure_schema, schema_status
except ImportError as exc:  # nearly always: the virtualenv is not switched on
    sys.exit(
        f"Could not load the app code ({type(exc).__name__}: {exc}).\n"
        "The usual cause: the virtualenv is not switched on, or Flask is not installed in it.\n"
        "Switch it on (for example:  source .venv/bin/activate ) and run:  pip install flask requests"
    )

STEPS = 6
MARK = "_selfcheck"  # entity_type of the test rows: the only kind of row this tool ever deletes
SYNC_USER = 0  # no real person has number 0, so a real sync can never see or pick up the test rows

# Shown only when this check cannot ask (no console window to type into, e.g. it runs inside a script).
HOW_TO_SET = """\
Run this check from a console window: it will ask you for the address and the token.
(A script can set the two environment variables TURSO_DATABASE_URL and TURSO_AUTH_TOKEN instead.)
"""

MAX_TRIES = 3  # a person gets this many tries per question

INTRO = """\

Before I start, I need two things from your Turso account.
They are used for this check only. They are not saved anywhere.
Open your database on the Turso website and copy them from there.

Paste each one when asked, then press Enter.
NOTHING shows on the screen while you paste. That is normal: it keeps your secret safe.
"""


class Failed(Exception):
    """A step did not work.  ``what`` is plain words; ``hint`` says what to try."""

    def __init__(self, what: str, hint: str = ""):
        super().__init__(what)
        self.what, self.hint = what, hint


def _now() -> str:
    moment = datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def main(argv=None, environ=None, stdout=None, ask_hidden=None) -> int:
    """Run the check and return the exit code (0 = PASS, 1 = FAIL).

    ``ask_hidden(prompt)`` reads one line without showing it (getpass).  When it is given,
    a missing address or token is asked for; when it is None, a missing setting is a FAIL.
    """
    parser = argparse.ArgumentParser(
        description="Check that this computer can use your Turso database (see the top of this file)."
    )
    parser.parse_args(argv)  # no options: this only gives you --help
    out = stdout or sys.stdout
    env = os.environ if environ is None else environ

    def say(text: str = "") -> None:
        print(text, file=out, flush=True)

    def begin(number: int, label: str) -> None:
        print(f"[{number}/{STEPS}] {label} ".ljust(46, "."), end=" ", file=out, flush=True)

    def good(detail: str = "") -> None:
        say("OK" + (f"   ({detail})" if detail else ""))

    settings = None
    client = None
    step = 0
    test_row_may_exist = False
    created_table = False

    def scrub(text: str) -> str:
        token = getattr(settings, "token", "") or clean_value(env.get(ENV_TOKEN))
        return text.replace(token, "****") if token else text

    say("AMS offline sync - Turso check")
    try:
        if ask_hidden is not None:  # 0 - ask for what is missing (step 0 changes nothing)
            env = _ask_for_missing(env, say, ask_hidden)
        # 1 ---------------------------------------------------------------
        step = 1
        begin(1, "Reading the settings")
        try:
            settings = load_settings(env)
        except ConfigError as exc:
            raise Failed(str(exc)) from None
        if settings.mode == "off":
            raise Failed("Nothing is set up yet: the two Turso settings are empty in this console.", HOW_TO_SET)
        good()
        say(f"      Using: {settings.summary()}")
        if settings.mode == "local":
            say("      NOTE: this is the LOCAL TEST FILE, not Turso. It is only meant for automatic tests.")

        # 2 ---------------------------------------------------------------
        step = 2
        begin(2, "Connecting to Turso")
        client = open_client(settings)
        started = time.monotonic()
        client.execute("SELECT 1")
        good(f"answered in {(time.monotonic() - started) * 1000:.0f} ms")

        # 3 ---------------------------------------------------------------
        step = 3
        begin(3, "Checking the table sync_inbox")
        found = schema_status(client)
        if found["table_exists"] and not found["columns_ok"]:
            raise Failed(
                "A table called sync_inbox already exists, but its columns are different "
                f"({', '.join(found['columns']) or 'none'}).",
                "If it is an old experiment you do not need, remove it in the Turso shell with:\n"
                "    DROP TABLE sync_inbox;\n"
                "and run this check again. (Never do this if it holds data you want to keep.)",
            )
        created_table = not found["table_exists"]
        ensure_schema(client)
        after = schema_status(client)
        if not (after["table_exists"] and after["columns_ok"]):
            raise Failed("The table sync_inbox was not created correctly.", "Run this check again; if it repeats, send me the output.")
        if created_table:
            good("created just now")
        else:
            waiting = ", ".join(f"{n} {name}" for name, n in sorted(after["rows_by_status"].items())) or "empty"
            good(f"already there, correct, {waiting}")

        # 4 ---------------------------------------------------------------
        step = 4
        begin(4, "Writing and reading a test row")
        tag = f"selfcheck-{uuid.uuid4()}"
        payload = json.dumps({"selfcheck": True, "urdu": "ٹیسٹ", "number": 12345678901234}, ensure_ascii=False)
        moment = _now()
        test_row_may_exist = True
        client.execute(
            "INSERT INTO sync_inbox (client_uuid, entity_type, payload, created_by, device_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [tag, MARK, payload, 0, "turso_check", moment, moment],
        )
        row = client.execute(
            "SELECT payload, status, created_by, received_at FROM sync_inbox WHERE client_uuid = ?", [tag]
        ).first()
        if row is None:
            raise Failed("The test row was written but could not be read back.")
        if row[0] != payload or row[1] != "pending" or row[2] != 0 or not row[3]:
            raise Failed("The test row came back different from what was written.", f"Wrote {payload!r}, got {row!r}.")
        good("written, read back, identical")

        # 5 ---------------------------------------------------------------
        step = 5
        begin(5, "Trying the sync commands")
        proved = _try_sync_commands(client)
        good(proved)

        # 6 ---------------------------------------------------------------
        step = 6
        begin(6, "Removing the test rows")
        # Also sweeps leftover test rows from an earlier run that was interrupted.
        client.execute("DELETE FROM sync_inbox WHERE entity_type = ?", [MARK])
        left = client.execute("SELECT COUNT(*) FROM sync_inbox WHERE entity_type = ?", [MARK]).scalar()
        if left:
            raise Failed(f"{left} test row(s) are still there after deleting.")
        test_row_may_exist = False
        good()

    except Failed as failure:
        _report_failure(say, step, STEPS, scrub(failure.what), scrub(failure.hint), created_table)
        return 1
    except TursoAuthError as exc:
        say("FAILED")
        _report_failure(say, step, STEPS, scrub(str(exc)), "", created_table, already_shown=True)
        return 1
    except TursoConnectionError as exc:
        say("FAILED")
        _report_failure(say, step, STEPS, scrub(str(exc)), "", created_table, already_shown=True)
        return 1
    except TursoQueryError as exc:
        say("FAILED")
        _report_failure(say, step, STEPS, f"Turso rejected a command: {scrub(exc.message)}", "", created_table, already_shown=True)
        return 1
    except (TursoError, ConfigError) as exc:
        say("FAILED")
        _report_failure(say, step, STEPS, scrub(str(exc)), "", created_table, already_shown=True)
        return 1
    except KeyboardInterrupt:  # Ctrl+C: the finally block below still removes any test row
        say()
        _report_failure(say, step, STEPS, "You stopped the check (Ctrl+C).", "", created_table, already_shown=True)
        return 1
    except Exception as exc:  # a bug or something unforeseen: still never show the token
        say("FAILED")
        _report_failure(
            say, step, STEPS, f"Unexpected problem ({type(exc).__name__}): {scrub(str(exc))[:200]}",
            "Please send me this whole output.", created_table, already_shown=True,
        )  # fmt: skip
        return 1
    finally:
        if client is not None:
            if test_row_may_exist:  # best effort: never leave the marked test row behind
                try:
                    client.execute("DELETE FROM sync_inbox WHERE entity_type = ?", [MARK])
                except Exception:
                    pass
            client.close()

    say()
    if settings.mode == "local":
        say("PASS (local test file only) - this did NOT check Turso.")
        say("To check the real thing: unset OFFLINE_SYNC_LOCAL_DB, set the two Turso settings and run this again.")
    else:
        say("PASS - Turso is ready for the offline-sync add-on.")
    say("The only lasting change is the table sync_inbox" + (" (created just now)." if created_table else " (it was already there)."))
    return 0


def _try_sync_commands(client) -> str:
    """Run the exact commands ``POST /api/sync`` uses, on marked test rows, and check what comes back.

    These are the commands the fake server and the local file have already passed; this is the
    first time they meet the real Turso.  Everything here is written for owner number 0 with the
    marker ``_selfcheck``; step 6 deletes it all.  Raises ``Failed`` with a plain-words reason.
    """
    client.execute("DELETE FROM sync_inbox WHERE entity_type = ?", [MARK])  # leftovers of an interrupted run
    base = datetime.now(timezone.utc).replace(microsecond=0)

    def make(client_uuid, payload, minutes):
        moment = inbox.format_time(base + timedelta(minutes=minutes))
        return inbox.Record(client_uuid, MARK, payload, inbox.canonical_json(payload), moment, moment, None)

    def save(*records):
        answers = inbox.store_records(client, SYNC_USER, "turso_check", list(records))
        for answer in answers:
            if answer.kind == "error":
                raise Failed(
                    "Turso refused one of the commands the offline sync uses (saving an entry).",
                    f"Turso said: {answer.detail or 'no reason given'}\n"
                    "Nothing is wrong with your account: the fix is in my code. Please send me this whole output.",
                )
        return answers

    def expect(condition, what):
        if not condition:
            raise Failed(
                f"The sync commands did not behave as they should: {what}.",
                "Nothing is wrong with your account: the fix is in my code. Please send me this whole output.",
            )

    def one(sql, *args):
        return client.execute(sql, list(args)).scalar()

    first = str(uuid.uuid4())
    old_edit = make(first, {"version": 1, "urdu": "ٹیسٹ"}, -3)
    new_edit = make(first, {"version": 2}, -2)

    answer = save(old_edit)[0]
    expect(answer.kind == "synced" and answer.status == "pending", "a new entry should be saved as waiting")
    answer = save(old_edit)[0]
    expect(answer.kind == "synced", "sending the same entry again should be accepted")
    answer = save(new_edit)[0]
    expect(answer.kind == "synced", "a newer edit should be accepted")
    answer = save(old_edit)[0]
    expect(answer.kind == "conflict" and answer.code == "newer_on_server", "an older edit should be refused")
    mine = [e for e in inbox.pending_for(client, SYNC_USER) if e.client_uuid == first]
    expect(
        len(mine) == 1 and mine[0].payload == new_edit.payload,
        "the list of waiting entries should show the entry as it was last edited",
    )
    expect(
        inbox.mark_results(client, SYNC_USER, [(first, "posted", "SELFCHECK-1")]) == 1,
        "marking an entry as added to the ERP should change one row",
    )
    answer = save(make(first, {"version": 3}, -1))[0]
    expect(answer.kind == "conflict" and answer.code == "already_posted", "an entry already in the ERP should be locked")
    expect(
        inbox.mark_results(client, SYNC_USER, [(first, "rejected", "too late")]) == 0,
        "an answer that was given once should not be overwritten",
    )
    expect(
        first not in [e.client_uuid for e in inbox.pending_for(client, SYNC_USER)],
        "an entry already added should leave the waiting list",
    )

    many = [make(str(uuid.uuid4()), {"n": number}, 0) for number in range(inbox.PENDING_BATCH)]
    answers = save(*many)
    expect(
        len(answers) == len(many) and all(a.kind == "synced" for a in answers),
        f"{len(many)} entries sent in one request should all be saved",
    )
    expect(
        one("SELECT COUNT(*) FROM sync_inbox WHERE entity_type = ?", MARK) == len(many) + 1,
        f"{len(many)} entries in one request should become {len(many)} rows",
    )
    return f"saved, repeated, edited, locked, {len(many)} at once"


def _read(ask_hidden, prompt: str) -> str:
    """One hidden answer.  Ctrl+D (end of input) counts as an empty answer."""
    try:
        return ask_hidden(prompt) or ""
    except EOFError:
        return ""


def _ask_address(say, ask_hidden) -> str:
    """Ask for the database address (hidden too: if the TOKEN is pasted here by mistake it must not show)."""
    say("  1) The database ADDRESS. It starts with libsql://")
    for _ in range(MAX_TRIES):
        answer = clean_value(_read(ask_hidden, "     Address: "))
        if not answer:
            say("     Nothing arrived. Paste the address (right-click, Paste - or Ctrl+V), then press Enter.")
            continue
        if answer.startswith("eyJ"):
            say("     That is the TOKEN, not the address. The address comes first and starts with libsql://")
            continue
        try:
            url = normalize_url(answer, what="That")
        except ConfigError as problem:
            say(f"     {problem}")
            continue
        say(f"     Got it: {url}")
        return url
    raise Failed(
        f"No usable address was given after {MAX_TRIES} tries.",
        "Copy the address again from your database page on the Turso website (it starts with libsql://) "
        "and run this check again.",
    )


def _ask_token(say, ask_hidden) -> str:
    """Ask for the token (hidden).  Says how long it is, never what it is."""
    say("  2) The TOKEN. It is one very long line of letters and numbers.")
    for _ in range(MAX_TRIES):
        answer = clean_value(_read(ask_hidden, "     Token: "))
        if not answer:
            say("     Nothing arrived. Paste the token (right-click, Paste - or Ctrl+V), then press Enter.")
            continue
        if "://" in answer:
            say("     That looks like the ADDRESS, not the token. The token is a long line that starts with eyJ")
            continue
        if any(ch.isspace() for ch in answer):
            say("     That has a space or a line break inside. The token is ONE long line: copy all of it again.")
            continue
        say(f"     Got it: the token has {len(answer)} characters (it is not shown).")
        if not answer.startswith("eyJ") or len(answer) < 100:
            say(
                "     Note: Turso tokens usually start with eyJ and are several hundred characters long. "
                "If the check says the token was refused, copy it again."
            )
        return answer
    raise Failed(
        f"No usable token was given after {MAX_TRIES} tries.",
        "Copy the token again (select all of it) and run this check again.",
    )


def _ask_for_missing(env, say, ask_hidden, intro: str = INTRO) -> dict:
    """Return a copy of ``env`` in which the address and the token are filled in by asking.

    Only what is missing is asked.  Nothing is asked in local-test-file mode, or when both are set.
    Nothing is saved: the answers live in this copy, for this run only.
    ``intro`` is the explanation printed before the first question (tools/turso_import.py has its own).
    """
    env = dict(env)
    if clean_value(env.get(ENV_LOCAL_DB)):
        return env
    need_url = not clean_value(env.get(ENV_URL))
    need_token = not clean_value(env.get(ENV_TOKEN))
    if not (need_url or need_token):
        say()
        say("Using the address and the token that are already set in this console.")
        say("(To type new ones instead, run  unset TURSO_DATABASE_URL TURSO_AUTH_TOKEN  and start this check again.)")
        say()
        return env
    say(intro)
    if need_url:
        env[ENV_URL] = _ask_address(say, ask_hidden)
    else:
        say(f"  Using the address already set in this console: {clean_value(env[ENV_URL])}")
    say()
    if need_token:
        env[ENV_TOKEN] = _ask_token(say, ask_hidden)
    else:
        say("  Using the token already set in this console.")
    say()
    return env


def terminal_hidden_prompt(prompt: str) -> str:
    """getpass, but refuse to carry on if the terminal cannot hide what is typed (it would show the token)."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise Failed(
                "This console cannot hide what you paste, so the token would show on the screen.",
                "Use the normal Bash console. Do not start this check from a script or a pipe.",
            ) from None


def _report_failure(say, step, total, what, hint, created_table, already_shown=False) -> None:
    """Print a FAILED line (unless the step line was already closed) and what to do.

    ``step`` 0 means it stopped while asking questions, before the first step began.
    """
    if step and not already_shown:
        say("FAILED")
    say()
    for line in what.splitlines():
        say(f"      {line}")
    if hint:
        say()
        for line in hint.rstrip().splitlines():
            say(f"      {line}" if line.strip() else "")
    say()
    say(f"FAIL - stopped at step {step} of {total}." if step else "FAIL - stopped before step 1.")
    if created_table and step >= 3:
        say("The table sync_inbox was created before the problem; it is harmless and is reused next time.")
    else:
        say("Nothing in your database was changed.")


if __name__ == "__main__":
    at_a_console = sys.stdin.isatty() and sys.stdout.isatty()
    sys.exit(main(ask_hidden=terminal_hidden_prompt if at_a_console else None))
