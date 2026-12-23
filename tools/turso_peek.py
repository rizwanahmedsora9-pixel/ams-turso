#!/usr/bin/env python3
"""Look at what is in Turso right now: the entries your devices have sent.  READ-ONLY.

Run it in a Bash console from the project folder, with the virtualenv switched on:

    source .venv/bin/activate        (use the path of your own virtualenv)
    python tools/turso_peek.py

It asks for the database ADDRESS and the TOKEN in hidden prompts, exactly like tools/turso_check.py:
nothing you paste shows on the screen, nothing is saved.  (When TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are
already set in the console it asks for nothing.)

What it shows: how many entries Turso holds in each state, and the newest entries (10 unless you ask for more):
the state, the kind, the ERP's own number once the entry was added (for example PP-000123), the user, the
device, and when it was typed and when it arrived.  Times are Pakistan time.

    python tools/turso_peek.py --limit 30         more entries (at most 200)
    python tools/turso_peek.py --status pending   only the entries in one state: pending, posted or rejected
    python tools/turso_peek.py --show-text        also show what was typed (the name, the amount, the note)

It never shows the database address or the token, and by default it does NOT show what was typed either, so the
screen is safe to paste into a chat.  --show-text is for your own eyes: it prints your business data.

It only reads.  It never creates, changes or deletes anything, not even the table.
It ends with DONE (exit code 0) or FAIL (exit code 1) and says what to do next.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from blueprints.offline_sync.config import ENV_TOKEN, ConfigError, clean_value, load_settings
    from blueprints.offline_sync.db import (
        TursoAuthError,
        TursoConnectionError,
        TursoError,
        TursoQueryError,
        open_client,
    )
    from blueprints.offline_sync.schema import schema_status
    from tools.turso_check import Failed, _ask_for_missing, terminal_hidden_prompt  # the same hidden prompts
except ImportError as exc:  # nearly always: the virtualenv is not switched on
    sys.exit(
        f"Could not load the app code ({type(exc).__name__}: {exc}).\n"
        "The usual cause: the virtualenv is not switched on, or Flask is not installed in it.\n"
        "Switch it on (for example:  source .venv/bin/activate ) and run:  pip install flask requests"
    )

PAKISTAN = timezone(timedelta(hours=5))  # the same clock the payment-promise form uses (no daylight saving)
STATES = ("pending", "posted", "rejected")
DEFAULT_LIMIT = 10
MAX_LIMIT = 200
NOTE_WIDTH = 110  # longest reason or typed text shown on one line

HOW_TO_SET = """\
Run this from a console window: it will ask you for the address and the token.
(A script can set the two environment variables TURSO_DATABASE_URL and TURSO_AUTH_TOKEN instead.)
"""

INTRO = """\

To look into Turso I need two things from your Turso account.
They are used for this look only. They are not saved anywhere.
Use the database that your live site uses.

Paste each one when asked, then press Enter.
NOTHING shows on the screen while you paste. That is normal: it keeps your secret safe.
"""

MEANING = """\
What the states mean:
  pending   saved in Turso, not added to the ERP yet (it is added on the next sync)
  posted    added to the ERP (the number is the ERP's own reference)
  rejected  the ERP refused it (the reason is shown); the entry is kept in Turso
"""


# ------------------------------------------------------------ small helpers ----
def pakistan_time(text) -> str:
    """'2026-12-23T10:12:03.456Z' (UTC) -> '2026-12-23 15:12:03' (Pakistan time); other text is left as it is."""
    if not text:
        return "-"
    try:
        moment = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return str(text)
    return moment.astimezone(PAKISTAN).strftime("%Y-%m-%d %H:%M:%S")


def rupees(minor) -> str:
    """125050 -> 'Rs 1,250.50'.  Anything that is not a whole number of paisa is shown as it is."""
    if isinstance(minor, bool) or not isinstance(minor, int):
        return f"Rs {minor}"
    sign = "-" if minor < 0 else ""
    whole, paisa = divmod(abs(minor), 100)
    return f"{sign}Rs {whole:,}.{paisa:02d}"


def shorten(text: str, width: int = NOTE_WIDTH) -> str:
    text = " ".join(str(text).split())  # one line, single spaces
    return text if len(text) <= width else text[: width - 1] + "…"


def describe_payload(kind: str, payload_text) -> str:
    """What was typed, on one line.  Only used with --show-text."""
    try:
        data = json.loads(payload_text)
    except (TypeError, ValueError):
        return shorten(payload_text or "")
    if kind == "payment_promise" and isinstance(data, dict):
        parts = [str(data.get("party_name", "?")), str(data.get("party_type", "?")), rupees(data.get("amount_minor")), f"due {data.get('due_at', '?')}"]
        if data.get("note"):
            parts.append(f"note: {data['note']}")
        return shorten(" - ".join(parts))
    return shorten(json.dumps(data, ensure_ascii=False))


def _fail(say, what: str, hint: str = "") -> None:
    say()
    for line in what.splitlines():
        say(f"      {line}")
    if hint:
        say()
        for line in hint.rstrip().splitlines():
            say(f"      {line}" if line.strip() else "")
    say()
    say("FAIL - could not read Turso. Nothing in your database was changed.")


# ------------------------------------------------------------------- main ----
def main(argv=None, environ=None, stdout=None, ask_hidden=None) -> int:
    """Look into Turso and return the exit code (0 = DONE, 1 = FAIL).

    ``ask_hidden(prompt)`` reads one line without showing it (getpass).  When it is given, a missing address or
    token is asked for; when it is None, a missing setting is a FAIL.
    """
    parser = argparse.ArgumentParser(description="Look at the entries in Turso, read-only (see the top of this file).")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"how many of the newest entries to show (1-{MAX_LIMIT}, default {DEFAULT_LIMIT})")
    parser.add_argument("--status", choices=STATES, help="show only entries in this state")
    parser.add_argument("--show-text", action="store_true", help="also show what was typed (business data: for your own eyes)")
    args = parser.parse_args(argv)
    out = stdout or sys.stdout
    env = os.environ if environ is None else environ
    limit = min(max(args.limit, 1), MAX_LIMIT)

    def say(text: str = "") -> None:
        print(text, file=out, flush=True)

    settings = None
    client = None

    def scrub(text: str) -> str:
        token = getattr(settings, "token", "") or clean_value(env.get(ENV_TOKEN))
        return text.replace(token, "****") if token else text

    say("AMS offline sync - what is in Turso")
    try:
        if ask_hidden is not None:  # asking changes nothing
            env = _ask_for_missing(env, say, ask_hidden, intro=INTRO)
        try:
            settings = load_settings(env)
        except ConfigError as exc:
            raise Failed(str(exc)) from None
        if settings.mode == "off":
            raise Failed("Nothing is set up yet: the two Turso settings are empty in this console.", HOW_TO_SET)
        if settings.mode == "local":
            say("Using: the LOCAL TEST FILE (OFFLINE_SYNC_LOCAL_DB), not Turso. It is only meant for automatic tests.")
        else:
            say("Using: your Turso database (its address and token are not shown here).")

        client = open_client(settings)
        found = schema_status(client)  # reads the list of tables and the counts: nothing is written
        if not found["table_exists"]:
            say()
            say("The table sync_inbox is not in this database yet: no device has sent anything here so far.")
            say("(The first sync creates it, and so does  python tools/turso_check.py .)")
            say()
            say("DONE - read only, nothing was changed.")
            return 0
        if not found["columns_ok"]:
            raise Failed(
                "A table called sync_inbox exists, but its columns are different "
                f"({', '.join(found['columns']) or 'none'}), so it is not read.",
                "This is probably not the database your live site uses, or an old experiment.\n"
                "Run  python tools/turso_check.py  : it explains what is wrong.",
            )

        counts = found["rows_by_status"]
        total = sum(counts.values())
        by_state = ", ".join(f"{counts[name]} {name}" for name in STATES if counts.get(name)) or "empty"
        say()
        say(f"Table sync_inbox: {total} entr{'y' if total == 1 else 'ies'}  ({by_state})")

        columns = "id, client_uuid, entity_type, status, status_note, posted_ref, created_by, device_id, created_at, received_at, posted_at, deleted_at"
        if args.show_text:
            columns += ", payload"
        sql = f"SELECT {columns} FROM sync_inbox" + (" WHERE status = ?" if args.status else "") + " ORDER BY id DESC LIMIT ?"
        rows = client.execute(sql, ([args.status] if args.status else []) + [limit]).rows

        matching = counts.get(args.status, 0) if args.status else total
        label = f"the newest {len(rows)} of {matching}" + (f" {args.status}" if args.status else "")
        if not rows:
            say("Nothing to show" + (f" in the state {args.status}." if args.status else "."))
        else:
            say(f"Showing {label}, newest first. Times are Pakistan time.")
            say()
            for row in rows:
                entry = dict(zip(columns.replace(" ", "").split(","), row))
                say(f"#{entry['id']:<5} {entry['status']:<9} {entry['entity_type']}   ERP number: {entry['posted_ref'] or '-'}")
                line = f"       user {entry['created_by']}, device {entry['device_id'] or '-'}, tag {str(entry['client_uuid'])[:8]}"
                line += f", typed {pakistan_time(entry['created_at'])}, arrived {pakistan_time(entry['received_at'])}"
                if entry["posted_at"]:
                    line += f", added to the ERP {pakistan_time(entry['posted_at'])}"
                if entry["deleted_at"]:
                    line += ", deleted on the device"
                say(line)
                if entry["status_note"]:
                    say(f"       note: {shorten(entry['status_note'])}")
                if args.show_text:
                    say(f"       typed: {describe_payload(entry['entity_type'], entry['payload'])}")
            say()
            say(MEANING.rstrip())
        say()
        say("DONE - read only, nothing was changed.")
        return 0

    except Failed as failure:
        _fail(say, scrub(failure.what), scrub(failure.hint))
        return 1
    except TursoQueryError as exc:  # before TursoError, which it is a kind of
        _fail(say, f"Turso rejected a command: {scrub(exc.message)}")
        return 1
    except (TursoAuthError, TursoConnectionError, TursoError, ConfigError) as exc:
        _fail(say, scrub(str(exc)))
        return 1
    except KeyboardInterrupt:
        say()
        _fail(say, "You stopped it (Ctrl+C).")
        return 1
    except Exception as exc:  # a bug or something unforeseen: still never show the token
        _fail(say, f"Unexpected problem ({type(exc).__name__}): {scrub(str(exc))[:200]}", "Please send me this whole output.")
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    at_a_console = sys.stdin.isatty() and sys.stdout.isatty()
    sys.exit(main(ask_hidden=terminal_hidden_prompt if at_a_console else None))
