#!/usr/bin/env python3
"""Two-minute check: can this computer use your Turso database?

Run it in a Bash console (on PythonAnywhere, or on your own computer) from the
project folder, with the virtualenv switched on:

    cd ~/ams
    source venv/bin/activate
    export TURSO_DATABASE_URL='libsql://<your-database>.turso.io'
    read -rs -p "Paste the token (nothing shows), then Enter: " TURSO_AUTH_TOKEN; export TURSO_AUTH_TOKEN; echo
    python tools/turso_check.py

What it does, in order:

    1  reads the two settings above (and never prints the token)
    2  connects to Turso and says hello
    3  creates the table "sync_inbox" if it is not there yet  <- the ONLY lasting change
    4  writes one marked test row and reads it back
    5  deletes the test row again

It touches nothing else: the contents of your other tables are never read or changed
(it only looks at the list of table names, to see whether sync_inbox is already there).
It ends with PASS (exit code 0) or FAIL (exit code 1) and says what to do next.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from blueprints.offline_sync.config import ConfigError, load_settings
    from blueprints.offline_sync.db import (
        TursoAuthError,
        TursoConnectionError,
        TursoError,
        TursoQueryError,
        open_client,
    )
    from blueprints.offline_sync.schema import ensure_schema, schema_status
except ImportError as exc:  # nearly always: the virtualenv is not switched on
    sys.exit(
        f"Could not load the app code ({type(exc).__name__}: {exc}).\n"
        "Did you switch on the virtualenv first?   cd ~/ams && source venv/bin/activate"
    )

STEPS = 5
MARK = "_selfcheck"  # entity_type of the test row: the only kind of row this tool ever deletes

HOW_TO_SET = """\
Set the two settings like this, then run this check again (the token is typed without showing on screen):

    export TURSO_DATABASE_URL='libsql://<your-database>.turso.io'
    read -rs -p "Paste the token, then press Enter: " TURSO_AUTH_TOKEN; export TURSO_AUTH_TOKEN; echo

Get the address with:   turso db show <your-database> --url
Make a token with:      turso db tokens create <your-database>
"""


class Failed(Exception):
    """A step did not work.  ``what`` is plain words; ``hint`` says what to try."""

    def __init__(self, what: str, hint: str = ""):
        super().__init__(what)
        self.what, self.hint = what, hint


def _now() -> str:
    moment = datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def main(argv=None, environ=None, stdout=None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that this computer can use your Turso database (see the top of this file)."
    )
    parser.parse_args(argv)  # no options: this only gives you --help
    out = stdout or sys.stdout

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
        token = getattr(settings, "token", "")
        return text.replace(token, "****") if token else text

    say("AMS offline sync - Turso check")
    try:
        # 1 ---------------------------------------------------------------
        step = 1
        begin(1, "Reading the settings")
        try:
            settings = load_settings(environ)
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
        begin(5, "Removing the test row")
        # Also sweeps a leftover test row from an earlier run that was interrupted.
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


def _report_failure(say, step, total, what, hint, created_table, already_shown=False) -> None:
    """Print a FAILED line (unless the step line was already closed) and what to do."""
    if not already_shown:
        say("FAILED")
    say()
    for line in what.splitlines():
        say(f"      {line}")
    if hint:
        say()
        for line in hint.rstrip().splitlines():
            say(f"      {line}" if line.strip() else "")
    say()
    say(f"FAIL - stopped at step {step} of {total}.")
    if created_table and step >= 3:
        say("The table sync_inbox was created before the problem; it is harmless and is reused next time.")
    else:
        say("Nothing in your database was changed.")


if __name__ == "__main__":
    sys.exit(main())
