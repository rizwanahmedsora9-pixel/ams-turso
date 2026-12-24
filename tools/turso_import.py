#!/usr/bin/env python3
"""Copy an SQLite file (for example an AMS_FULL ... .amsdb backup) into a Turso database.

Run it in a Bash console (on PythonAnywhere, or on your own computer) from the project
folder, with the virtualenv switched on - the same place you run tools/turso_check.py:

    source .venv/bin/activate
    python tools/turso_import.py "old data bases/AMS_FULL_20261216-080313.amsdb"

Try first with --dry-run: it only READS your file and says what it would copy. Nothing is
sent anywhere and no address or token is asked for:

    python tools/turso_import.py "old data bases/AMS_FULL_20261216-080313.amsdb" --dry-run

(--quick skips the last part of step 6, reading every row back: it is faster and a little less sure.)

Like the check, the real run asks for the database ADDRESS (libsql://...) and the TOKEN in
hidden prompts: nothing you paste shows on the screen, is saved or lands in the console
history.  Use a NEW, EMPTY Turso database for the copy.

What it does, in order:

    1  reads your file (read-only: your file is never changed)
    2  connects to Turso
    3  looks at what is already in the Turso database
    4  rehearses the copy commands on a tiny test table (made and removed again)
    5  copies: the tables first, then the rows, then indexes, views and triggers
    6  checks the copy: the tables, indexes and totals must be identical on both sides, and then
       EVERY row is read back from Turso and compared with your file, value by value

Safe to repeat: it never deletes or overwrites anything of yours in Turso (the only things it
removes are its own two little test tables, made in step 4) - unless you ask for it with --reset,
which drops THIS FILE'S tables and views first and copies everything again (never sync_inbox,
never another table).  Use --reset after a copy that failed its check.  If it stops half way
(a bad connection, the console closed), run the same command again and it carries on
where it stopped.  It refuses to touch a table that already holds MORE rows than your
file, because that is not a copy of this file.

The tool refuses a database that already holds tables it does not expect.  Your business data
and the offline add-on's table sync_inbox may live together in one database (ADR-0009); any other
table means this is not the database of this file.  Your data is copied
exactly as it is: no value is changed, and no value is ever printed.
It ends with PASS (exit code 0) or FAIL (exit code 1) and says what to do next.
"""
from __future__ import annotations

import argparse
import math
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field, replace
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
    from tools.turso_check import Failed, _ask_for_missing, terminal_hidden_prompt  # the same hidden prompts
except ImportError as exc:  # nearly always: the virtualenv is not switched on
    sys.exit(
        f"Could not load the app code ({type(exc).__name__}: {exc}).\n"
        "The usual cause: the virtualenv is not switched on, or Flask is not installed in it.\n"
        "Switch it on (for example:  source .venv/bin/activate ) and run:  pip install flask requests"
    )

STEPS = 6
FK_OFF = "PRAGMA foreign_keys = OFF"  # sent with every group of rows: the copy must not stop because a child row arrives before its parent
ROWS_PER_REQUEST = 100  # rows sent to Turso in one request (one all-or-nothing group)
BYTES_PER_REQUEST = 200_000  # ... or fewer, when the rows are big
PROGRESS_EVERY = 5000  # a progress line inside big tables
GROUP = 20  # CREATE statements sent in one request
RETRIES = 3  # a request whose answer never came is repeated this many times
READBACK_ROWS = 200  # rows read back from Turso per request (fewer when the rows are big)
READBACK_BYTES = 400_000
LONG_READ_TIMEOUT = 90.0  # seconds to wait for one answer (a big index can take a while)
REHEARSAL = "_ams_import_rehearsal"  # the only tables this tool ever makes and drops by itself
SHARED_TABLES = frozenset({"sync_inbox"})  # the offline add-on's inbox shares the database (ADR-0009)

INTRO = """\

Before I start copying, I need two things from your Turso account.
They are used for this copy only. They are not saved anywhere.
Use a NEW, EMPTY database for this copy (create one on the Turso website).

Paste each one when asked, then press Enter.
NOTHING shows on the screen while you paste. That is normal: it keeps your secret safe.
"""


def _pause(seconds: float) -> None:  # a function of its own so the tests do not really wait
    time.sleep(seconds)


# ------------------------------------------------------------ small helpers ----
def quote(name: str) -> str:
    """An SQL name, safely quoted (spaces, quotes and reserved words are fine)."""
    return '"' + name.replace('"', '""') + '"'


def human_bytes(number: float) -> str:
    if number < 1024:
        return f"{number:,.0f} bytes"
    for unit in ("KB", "MB", "GB"):
        number /= 1024
        if number < 1024 or unit == "GB":
            return f"{number:,.1f} {unit}"
    return ""  # pragma: no cover


def plural(number: int, word: str) -> str:
    return f"{number:,} {word}" + ("" if number == 1 else "s")


def human_time(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02d} s"


# -------------------------------------------------------------- the file ----
@dataclass
class Table:
    name: str
    sql: str  # the original CREATE TABLE text
    columns: list  # the ordinary columns, in order (generated columns are not copied)
    rows: int
    rowid: str = ""  # the name SQLite gives this table's row number ("" = a WITHOUT ROWID table)
    rowid_pos: int = -1  # where the row number sits in a row we read
    copy_rowid: bool = False  # True: the row number is NOT one of the columns, so it is copied too
    order: str = ""  # how to put the rows in one fixed order: the row number, or the key of a WITHOUT ROWID table
    untyped: tuple = ()  # positions (in `columns`) with no declared type: no affinity, so a float needs CAST

    @property
    def insert_names(self) -> list:
        return ([self.rowid] if self.copy_rowid else []) + [quote(c) for c in self.columns]

    @property
    def insert_sql(self) -> str:
        # A WITHOUT ROWID table has no row number to resume from, so a repeated row is simply skipped.
        verb = "INSERT" if self.rowid else "INSERT OR IGNORE"
        marks = ", ".join("?" for _ in self.insert_names)
        return f"{verb} INTO {quote(self.name)} ({', '.join(self.insert_names)}) VALUES ({marks})"

    def insert_statement(self, values: list) -> tuple:
        """(sql, args) for one row.  A float in an untyped column is wrapped in CAST(? AS REAL):
        such a column has no affinity, so a text param would stay text there (the digits are kept
        either way - hosted Turso read JSON-number floats as only 15 significant digits, 2026-12-24)."""
        if not self.untyped:
            return self.insert_sql, values
        offset = 1 if self.copy_rowid else 0
        marks = ["?"] * len(self.insert_names)
        for position in self.untyped:
            if isinstance(values[offset + position], float):
                marks[offset + position] = "CAST(? AS REAL)"
        if all(mark == "?" for mark in marks):
            return self.insert_sql, values
        verb = "INSERT" if self.rowid else "INSERT OR IGNORE"
        sql = f"{verb} INTO {quote(self.name)} ({', '.join(self.insert_names)}) VALUES ({', '.join(marks)})"
        return sql, values

    @property
    def select_sql(self) -> str:
        return f"SELECT {', '.join(self.insert_names)} FROM {quote(self.name)}"


@dataclass
class Plan:
    path: str
    size: int
    tables: list = field(default_factory=list)
    indexes: list = field(default_factory=list)  # (name, table, sql)
    views: list = field(default_factory=list)  # (name, sql)
    triggers: list = field(default_factory=list)  # (name, table, sql)
    sequences: dict = field(default_factory=dict)  # table name -> its AUTOINCREMENT counter
    notes: list = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(t.rows for t in self.tables)


def open_source(path: str):
    """Open the file read-only.  A missing or foreign file is a plain-words Failed."""
    file = Path(path)
    if not file.is_file():
        raise Failed(
            f"I cannot find the file: {path}",
            "Check the spelling and the folder. Put the whole name in quotes if it contains spaces.",
        )
    try:
        con = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)
        con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.DatabaseError as exc:
        raise Failed("That file is not an SQLite database, or it is damaged.", f"SQLite said: {exc}") from None
    return con


def read_plan(con, path: str, only=(), skip=()) -> Plan:
    """Look through the file (names, columns, row counts).  Reads no row contents."""
    plan = Plan(path=path, size=Path(path).stat().st_size)
    try:
        master = con.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY rowid"
        ).fetchall()
        has_counters = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'").fetchone() is not None
    except sqlite3.DatabaseError as exc:
        raise Failed("That file is not an SQLite database, or it is damaged.", f"SQLite said: {exc}") from None
    sources = {name: sql for kind, name, _table, sql in master if kind == "table"}
    for name, sql in sources.items():
        if (sql or "").lstrip().upper().startswith("CREATE VIRTUAL"):
            raise Failed(
                f'The table "{name}" is a special "virtual" table (for example full-text search).',
                "This tool cannot copy those safely, so it stops before sending anything.",
            )
        if name.startswith(REHEARSAL):
            raise Failed(f'The file has a table named "{name}", a name this tool keeps for its own test.')
    for wanted in list(only) + list(skip):
        if wanted not in sources:
            raise Failed(f'Your file has no table called "{wanted}".', "Table names are spelled exactly as in the file.")
    chosen = [n for n in sources if (not only or n in only) and n not in skip]
    if not chosen:
        raise Failed("There is nothing to copy: the file has no tables" + (" left after --only / --skip." if only or skip else "."))
    for name in chosen:
        plan.tables.append(_describe_table(con, name, sources[name]))
    names = set(chosen)
    left_out = 0
    for kind, name, table, sql in master:
        if not sql:
            continue  # the automatic indexes of PRIMARY KEY / UNIQUE come with their table
        if kind == "index" and table in names:
            plan.indexes.append((name, table, sql))
        elif kind in ("view", "trigger"):
            if only or skip:
                left_out += 1  # they may use tables that were not chosen, so they would break later
            elif kind == "view":
                plan.views.append((name, sql))
            elif table in names:
                plan.triggers.append((name, table, sql))
    if left_out:
        plan.notes.append(
            f"{left_out} view(s) and trigger(s) are not copied, because you chose some tables only "
            "(they may use the tables you left out)."
        )
    if has_counters:
        for name, seq in con.execute("SELECT name, seq FROM sqlite_sequence").fetchall():
            if name in names:
                plan.sequences[name] = seq
    return plan


def _describe_table(con, name: str, sql: str) -> Table:
    info = con.execute(f"PRAGMA table_info({quote(name)})").fetchall()  # cid, name, type, notnull, default, pk
    columns = [row[1] for row in info]
    table = Table(
        name=name,
        sql=sql,
        columns=columns,
        rows=con.execute(f"SELECT COUNT(*) FROM {quote(name)}").fetchone()[0],
        untyped=tuple(i for i, row in enumerate(info) if not (row[2] or "").strip()),
    )
    taken = {c.lower() for c in columns}
    for alias in ("rowid", "_rowid_", "oid"):
        if alias in taken:
            continue  # a real column has that name: SQLite would give us the column, not the row number
        try:
            con.execute(f"SELECT {alias} FROM {quote(name)} LIMIT 0")
        except sqlite3.OperationalError:  # WITHOUT ROWID: there is no row number, the key puts the rows in order
            table.order = ", ".join(quote(row[1]) for row in sorted((r for r in info if r[5] > 0), key=lambda r: r[5]))
            return table
        table.rowid = alias
        break
    else:
        raise Failed(f'The table "{name}" has columns named rowid, _rowid_ and oid, so its row numbers cannot be read.')
    keys = [row for row in info if row[5] > 0]
    is_alias = len(keys) == 1 and (keys[0][2] or "").strip().upper() == "INTEGER"  # INTEGER PRIMARY KEY *is* the row number
    table.copy_rowid = not is_alias
    table.rowid_pos = 0 if table.copy_rowid else columns.index(keys[0][1])
    table.order = table.rowid
    return table


# ------------------------------------------------------------ fingerprints ----
def fingerprint_parts(table: Table, sums: bool = True) -> list:
    """What a table is summed up by: ``(what, SQL expression)`` pairs - the row count, and for every
    column how many values of each kind it holds, the text/blob lengths and (``sums``) whole-number and
    decimal totals; for a table whose row numbers are copied too, their smallest, largest and total.
    The same SQL runs on both sides; none of it depends on float formatting or row order."""
    parts = [("the row count", "COUNT(*)")]
    for column in table.columns:
        c = quote(column)
        for kind, label in (("integer", "whole numbers"), ("real", "decimal numbers"), ("text", "texts"), ("blob", "blobs")):
            parts.append((f'column "{column}": {label}', f"SUM(typeof({c}) = '{kind}')"))
        parts.append((f'column "{column}": text length', f"SUM(CASE WHEN typeof({c}) IN ('text', 'blob') THEN length(CAST({c} AS BLOB)) ELSE 0 END)"))
        if sums:
            parts.append((f'column "{column}": whole-number total', f"SUM(CASE WHEN typeof({c}) = 'integer' THEN {c} ELSE 0 END)"))
            parts.append((f'column "{column}": decimal total', f"SUM(CASE WHEN typeof({c}) = 'real' THEN CAST({c} * 1000 AS INTEGER) ELSE 0 END)"))
    if table.copy_rowid:
        parts += [("the smallest row number", f"MIN({table.rowid})"), ("the largest row number", f"MAX({table.rowid})")]
        if sums:
            parts.append(("the row numbers added up", f"SUM({table.rowid})"))
    return parts


def fingerprint_sql(table: Table, sums: bool = True) -> str:
    return f"SELECT {', '.join(sql for _what, sql in fingerprint_parts(table, sums))} FROM {quote(table.name)}"


def fingerprint_local(con, table: Table):
    """The fingerprint of the table in YOUR file, and whether it includes the totals."""
    for sums in (True, False):
        try:
            return [int(v or 0) for v in con.execute(fingerprint_sql(table, sums)).fetchone()], sums
        except sqlite3.OperationalError:  # a gigantic whole-number total overflows: compare without the totals
            continue
    raise Failed(f'The table "{table.name}" could not be summed up in your file.')


def describe_difference(table: Table, mine, theirs, sums: bool) -> str:
    labels = [what for what, _sql in fingerprint_parts(table, sums)]
    if mine[0] != theirs[0]:
        return f'"{table.name}": your file has {mine[0]:,} rows, Turso has {theirs[0]:,}'
    for label, a, b in zip(labels, mine, theirs):
        if a != b:
            return f'"{table.name}", {label} differs ({a:,} in your file, {b:,} in Turso)'
    return f'"{table.name}": the two sides differ'


# --------------------------------------------------------------- the copy ----
@dataclass
class Stats:
    requests: int = 0
    rows: int = 0


def row_size(row) -> int:
    """About how many bytes this row takes inside a request (a rough size, to keep one request from growing
    too big): the request is JSON, which writes every non-English letter as 6 bytes and a blob in base64."""
    total = 12 * len(row)  # the repeated column names and ?-marks of the INSERT text
    for value in row:
        if isinstance(value, str):
            total += len(value) if value.isascii() else 6 * len(value)
        elif isinstance(value, bytes):
            total += len(value) * 4 // 3 + 4
        else:
            total += 20  # a number
    return total


def read_groups(cursor, max_rows: int, max_bytes: int):
    group, size = [], 0
    for row in cursor:
        group.append(row)
        size += row_size(row)
        if len(group) >= max_rows or size >= max_bytes:
            yield group
            group, size = [], 0
    if group:
        yield group


def already_saved(client, table: Table, rows) -> bool:
    """After a lost answer: did the earlier try reach Turso and get saved?  (Tables with a row number only.)"""
    if not table.rowid:
        return False
    at = table.rowid_pos
    found = client.execute(
        f"SELECT COUNT(*) FROM {quote(table.name)} WHERE {table.rowid} BETWEEN ? AND ?", [rows[0][at], rows[-1][at]]
    ).scalar()
    return found == len(rows)


def send_group(client, table: Table, rows, stats: Stats) -> None:
    statements = [table.insert_statement(list(row)) for row in rows]
    attempt = 0
    while True:
        try:
            stats.requests += 1
            client.batch(statements, setup=[FK_OFF])
            return
        except TursoAuthError:
            raise
        except TursoConnectionError:
            attempt += 1
            if attempt > RETRIES:
                raise
            _pause(min(2**attempt, 10))
            if already_saved(client, table, rows):  # saved although the answer never came
                return


def copy_table(client, con, table: Table, say, stats: Stats, rows_per_request: int, existing: int) -> None:
    sql, params = table.select_sql, ()
    if table.rowid:
        if existing:  # carry on after the last row that is already in Turso
            after = client.execute(f"SELECT MAX({table.rowid}) FROM {quote(table.name)}").scalar()
            if after is not None:
                sql, params = sql + f" WHERE {table.rowid} > ?", (after,)
        sql += f" ORDER BY {table.rowid}"
    done = 0
    try:
        for rows in read_groups(con.execute(sql, params), rows_per_request, BYTES_PER_REQUEST):
            try:
                send_group(client, table, rows, stats)
            except ValueError as problem:  # a value Turso cannot hold (infinity, ...): never print it
                raise Failed(f'A value in the table "{table.name}" cannot be sent to Turso ({problem}).') from None
            except TursoQueryError as exc:
                where = f" (the group of rows from row number {rows[0][table.rowid_pos]})" if table.rowid else ""
                raise Failed(
                    f'Turso refused rows of the table "{table.name}"{where}.',
                    f"Turso said: {exc.message}\nNothing was deleted. Please send me this whole output.",
                ) from None
            before, done = done, done + len(rows)
            stats.rows += len(rows)
            if done < table.rows and done // PROGRESS_EVERY > before // PROGRESS_EVERY and table.rows >= 2 * PROGRESS_EVERY:
                say(f"        {table.name}: {done:,} of {table.rows:,} rows ...")
    except sqlite3.DatabaseError as exc:
        raise Failed(f'Your file could not be read in the table "{table.name}".', f"SQLite said: {exc}") from None


def create_all(client, statements, what: str, stats: Stats) -> None:
    """Send CREATE statements a few at a time; the first refusal stops everything."""
    for start in range(0, len(statements), GROUP):
        stats.requests += 1
        for outcome in client.execute_each(statements[start : start + GROUP]):
            if not outcome.ok:
                raise Failed(f"Turso refused to create {what}.", f"Turso said: {outcome.error.message}")


# -------------------------------------------------------------- rehearsal ----
def rehearse(client):
    """Try the exact commands of the copy on tiny made-up tables, then remove them again.

    Returns ``(what happened, links_are_checked)``: ``links_are_checked`` is True when this server
    checks the links between tables on its own (the copy switches that off for each group of rows).
    """
    parent, child = REHEARSAL + "_parent", REHEARSAL
    cleanup = [f"DROP TABLE IF EXISTS {child}", f"DROP TABLE IF EXISTS {parent}"]
    sample = [  # rows 1-2 name a parent that does not exist: exactly what a copy in table order does
        [1, 7, "ٹیسٹ 😀", 12.5, b"\x00\x01\xff", None],
        [2, 7, "", -0.25, b"", "it's \"quoted\"\nsecond line"],
        [3, None, "007", 1e-9, None, "x" * 5000],
        [2**62, 1, "end", 0.0, b"z", "-"],
    ]
    checked = False
    try:
        client.batch(cleanup)
        client.batch([
            f"CREATE TABLE {parent} (id INTEGER PRIMARY KEY)",
            f"CREATE TABLE {child} (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES {parent}(id), "
            "name TEXT, amount REAL, data BLOB, note TEXT)",
        ])  # fmt: skip
        try:  # does this server check the links on its own?
            client.batch([f"INSERT INTO {child} (id, parent_id) VALUES (1000, 424242)"])
            client.batch([f"DELETE FROM {child} WHERE id = 1000"])
        except TursoQueryError as exc:
            if "FOREIGN KEY" not in exc.message.upper():
                raise
            checked = True
        try:  # the real copy path
            client.batch([(f"INSERT INTO {child} VALUES (?, ?, ?, ?, ?, ?)", row) for row in sample], setup=[FK_OFF])
        except TursoQueryError as exc:
            if "FOREIGN KEY" in exc.message.upper():
                raise Failed(
                    "This Turso database checks the links between tables and would not switch that off for the copy, "
                    "which would make the copy stop part-way.",
                    "Nothing was copied. The fix is in my code. Please send me this whole output.",
                ) from None
            raise
        back = client.execute(f"SELECT id, parent_id, name, amount, data, note FROM {child} ORDER BY id").rows
        if [list(r) for r in back] != sample:
            raise Failed(
                "The test rows came back different from what was sent.",
                "Nothing was copied. The fix is in my code. Please send me this whole output.",
            )
    except TursoQueryError as exc:
        raise Failed(
            "Turso refused one of the commands the copy uses.",
            f"Turso said: {exc.message}\nNothing was copied. The fix is in my code. Please send me this whole output.",
        ) from None
    finally:
        try:
            client.batch(cleanup)
        except Exception:  # the clean-up must never hide the real problem
            pass
    return f"{len(sample)} test rows sent and read back identical, then removed", checked


# ------------------------------------------------------------ main program ----
def main(argv=None, environ=None, stdout=None, ask_hidden=None) -> int:
    """Run the copy and return the exit code (0 = PASS, 1 = FAIL).

    ``ask_hidden(prompt)`` reads one line without showing it (getpass).  When it is given, a missing
    address or token is asked for; when it is None, a missing setting is a FAIL.
    """
    parser = argparse.ArgumentParser(description="Copy an SQLite file into a Turso database (see the top of this file).")
    parser.add_argument("file", help="the SQLite file to copy, for example an AMS_FULL ... .amsdb backup")
    parser.add_argument("--dry-run", action="store_true", help="only read the file and say what would be copied")
    parser.add_argument("--only", default="", help="copy only these tables (comma separated), e.g. to try a small one first")
    parser.add_argument("--skip", default="", help="do not copy these tables (comma separated)")
    parser.add_argument("--quick", action="store_true", help="skip the last check (reading every row back): faster, a little less sure")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="drop this file's tables and views in the target first, then copy everything again "
        "(for a copy that failed its check); other tables, including sync_inbox, are never touched",
    )
    parser.add_argument("--rows-per-request", type=int, default=ROWS_PER_REQUEST, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    out = stdout or sys.stdout
    env = os.environ if environ is None else environ
    rows_per_request = max(1, args.rows_per_request)
    only = [n.strip() for n in args.only.split(",") if n.strip()]
    skip = [n.strip() for n in args.skip.split(",") if n.strip()]

    line_open = [False]  # a step label has been printed and its OK/FAILED has not

    def say(text: str = "") -> None:
        print(text, file=out, flush=True)

    def begin(number: int, label: str) -> None:
        print(f"[{number}/{STEPS}] {label} ".ljust(46, "."), end=" ", file=out, flush=True)
        line_open[0] = True

    def good(detail: str = "") -> None:
        say("OK" + (f"   ({detail})" if detail else ""))
        line_open[0] = False

    settings = None
    client = None
    con = None
    step = 0
    stats = Stats()
    started = time.monotonic()

    def scrub(text: str) -> str:
        token = getattr(settings, "token", "") or clean_value(env.get(ENV_TOKEN))
        return text.replace(token, "****") if token else text

    def fail(what: str, hint: str = "") -> int:
        if line_open[0]:
            say("FAILED")
            line_open[0] = False
        _report_failure(say, step, scrub(what), scrub(hint))
        return 1

    say("AMS - copy an SQLite file into Turso")
    try:
        # 1 ---------------------------------------------------------------
        step = 1
        begin(1, "Reading your file")
        con = open_source(args.file)
        plan = read_plan(con, args.file, only, skip)
        good(f"{plural(len(plan.tables), 'table')}, {plural(plan.total_rows, 'row')}, {human_bytes(plan.size)}")
        for note in plan.notes:
            say(f"      NOTE: {note}")
        if args.dry_run:
            _print_plan(say, plan, rows_per_request)
            return 0

        # 2 ---------------------------------------------------------------
        step = 2
        if ask_hidden is not None:  # ask for what is missing (asking changes nothing)
            env = _ask_for_missing(env, say, ask_hidden, intro=INTRO)
        begin(2, "Connecting to Turso")
        try:
            settings = load_settings(env)
        except ConfigError as exc:
            raise Failed(str(exc)) from None
        if settings.mode == "off":
            raise Failed(
                "Nothing is set up yet: the two Turso settings are empty in this console.",
                "Run this from a console window: it will ask you for the address and the token.\n"
                "(A script can set the two environment variables TURSO_DATABASE_URL and TURSO_AUTH_TOKEN instead.)",
            )
        if settings.mode == "local":
            raise Failed(
                "This copy goes to Turso, but a local test file is set (OFFLINE_SYNC_LOCAL_DB).",
                "Run  unset OFFLINE_SYNC_LOCAL_DB  and start this again.",
            )
        client = open_client(replace(settings, read_timeout=max(settings.read_timeout, LONG_READ_TIMEOUT)))
        first = time.monotonic()
        client.execute("SELECT 1")
        good(f"answered in {(time.monotonic() - first) * 1000:.0f} ms")

        # 3 ---------------------------------------------------------------
        step = 3
        begin(3, "Looking at the Turso database")
        target = look_at_target(client, plan)
        reset_note = reset_previous_copy(client, target, plan) if args.reset else ""
        if reset_note:
            target = look_at_target(client, plan)  # everything of this file is gone now
            target.notes.insert(0, reset_note)
        good(target.summary)
        for line in target.notes:
            say(f"      {line}")

        # 4 ---------------------------------------------------------------
        step = 4
        begin(4, "Rehearsal on a test table")
        done, links_checked = rehearse(client)
        good(done)
        if links_checked:
            say("      NOTE: this Turso database checks the links between tables by itself.")
            say("            The copy switches that check off while it copies; the last step proves nothing was lost.")

        # 5 ---------------------------------------------------------------
        step = 5
        requests = sum(math.ceil(t.rows / rows_per_request) for t in plan.tables if t.rows)
        say(f"[5/{STEPS}] Copying   (about {requests:,} requests; it can take a few minutes - please keep this window open)")
        copy_everything(client, con, plan, target, say, stats, rows_per_request)
        say(f"      OK   ({stats.rows:,} rows in {stats.requests:,} requests)")

        # 6 ---------------------------------------------------------------
        step = 6
        say(f"[6/{STEPS}] Checking the copy")
        print("      Tables, indexes and totals ".ljust(40, ".") + " ", end="", file=out, flush=True)
        line_open[0] = True
        detail, sizes, sums = check_totals(client, con, plan)
        if sums and args.quick:
            raise Failed(
                f"The two sides add up {len(sums)} thing(s) differently:\n"
                + "\n".join(f"  - {p}" for p in sums[:6])
                + "\nWith --quick nothing reads the rows back, so this copy cannot be proven.",
                "Run the same command again WITHOUT --quick: every row is read back and compared, and that is the real proof.",
            )
        good(detail)
        if args.quick:
            say("      Reading every row back: skipped (you asked for --quick)")
        else:
            say("      Reading every row back from Turso and comparing it with your file")
            check_rows(client, con, plan, sizes, say)
            say(f"      OK   ({plan.total_rows:,} rows compared, value by value, kind by kind)")
            if sums:
                say("      NOTE: every row is identical, yet these sums answered differently on the two sides:")
                for problem in sums:
                    say(f"        - {problem}")
                say("            The rows are the proof; a sum is only a shortcut. The copy is correct.")

    except Failed as failure:
        return fail(failure.what, failure.hint)
    except TursoQueryError as exc:
        return fail(f"Turso rejected a command: {exc.message}", _again(step))
    except (TursoError, ConfigError) as exc:  # unreachable, refused token, ...
        return fail(str(exc), _again(step))
    except KeyboardInterrupt:  # Ctrl+C
        say()
        return fail("You stopped the copy (Ctrl+C).", _again(step))
    except Exception as exc:  # a bug or something unforeseen: still never show the token
        return fail(f"Unexpected problem ({type(exc).__name__}): {scrub(str(exc))[:200]}", "Please send me this whole output.")
    finally:
        if client is not None:
            client.close()
        if con is not None:
            con.close()

    say()
    say("PASS - the copy in Turso matches your file.")
    say(f"Copied {plural(len(plan.tables), 'table')} with {plural(plan.total_rows, 'row')} in {human_time(time.monotonic() - started)}. Your file was not changed.")
    say("Your Turso database now holds your real business data: keep its token private.")
    return 0


def reset_previous_copy(client, target, plan: Plan) -> str:
    """Drop this file's tables and views in the target - only when the owner asked for it
    (``--reset``), for example after a copy that failed its check.  ``sync_inbox`` and any
    other table are kept: a foreign table already refused earlier, in ``look_at_target``.

    Returns a line to print after step 3's OK, or "" when there was nothing to drop.
    """
    mine = {t.name for t in plan.tables}
    views = {name for name, _sql in plan.views}
    doomed_views = sorted(n for n, kind in target.present.items() if kind == "view" and n in views)
    doomed_tables = sorted(n for n, kind in target.present.items() if kind == "table" and n in mine)
    if not doomed_views and not doomed_tables:
        return ""
    statements = [f"DROP VIEW IF EXISTS {quote(n)}" for n in doomed_views]
    statements += [f"DROP TABLE IF EXISTS {quote(n)}" for n in doomed_tables]
    for start in range(0, len(statements), GROUP):
        try:
            client.batch(statements[start : start + GROUP], setup=[FK_OFF])
        except TursoQueryError as exc:
            raise Failed("Turso refused to drop the previous copy.", f"Turso said: {exc.message}") from None
    line = f"Reset: dropped {len(doomed_tables)} table(s) and {len(doomed_views)} view(s) of the previous copy."
    if "sync_inbox" in target.present:
        line += " sync_inbox was kept."
    return line


# ------------------------------------------------------------- step helpers ----
@dataclass
class Target:
    summary: str = ""
    present: dict = field(default_factory=dict)  # every object name in Turso -> "table" / "index" / "view" / "trigger"
    rows: dict = field(default_factory=dict)  # tables of the file that are already in Turso -> rows there
    notes: list = field(default_factory=list)


def look_at_target(client, plan: Plan) -> Target:
    target = Target()
    found = client.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\'").rows
    target.present = {name: kind for kind, name in found}
    mine = {t.name: t for t in plan.tables}
    there = [n for n, kind in target.present.items() if kind == "table" and n in mine]
    for name, outcome in zip(there, client.execute_each([f"SELECT COUNT(*) FROM {quote(n)}" for n in there])):
        if not outcome.ok:
            raise Failed(f'Turso could not count the rows of the table "{name}".', f"Turso said: {outcome.error.message}")
        target.rows[name] = outcome.result.scalar()
    too_many = [(n, c) for n, c in target.rows.items() if c > mine[n].rows]
    if too_many:
        name, count = too_many[0]
        raise Failed(
            f'The Turso table "{name}" already holds {count:,} rows, but your file has only {mine[name].rows:,}.',
            "That is not a copy of this file, so I will not add to it.\n"
            "Create a new, empty database on the Turso website and run this again with its address and token.",
        )
    needed = sum(t.rows - target.rows.get(t.name, 0) for t in plan.tables)
    complete = sum(1 for n, c in target.rows.items() if c == mine[n].rows)
    partly = sum(1 for n, c in target.rows.items() if 0 < c < mine[n].rows)
    parts = [f"{needed:,} rows to copy"]
    if partly:
        parts.append(f"{partly} table{'' if partly == 1 else 's'} half-copied: carrying on")
    if complete:
        parts.append(f"{complete} table{'' if complete == 1 else 's'} already complete")
    target.summary = ", ".join(parts)
    extras = sorted(
        n
        for n, kind in target.present.items()
        if kind == "table" and n not in mine and not n.startswith(REHEARSAL) and n not in SHARED_TABLES
    )
    if extras:
        raise Failed(
            "This Turso database already holds other tables: " + ", ".join(extras[:8]) + (" ..." if len(extras) > 8 else "") + ".",
            "Only your business data and the offline add-on's table sync_inbox belong in this database (they share it on purpose).\n"
            "Any other table means this is not the database of this file: create a new, empty database on the "
            "Turso website and run this again with its address and token.",
        )
    return target


def copy_everything(client, con, plan: Plan, target: Target, say, stats: Stats, rows_per_request: int) -> None:
    new = [t for t in plan.tables if t.name not in target.rows and target.present.get(t.name) != "table"]
    if new:
        create_all(client, [t.sql for t in new], "the tables", stats)
    for table in plan.tables:
        existing = target.rows.get(table.name, 0)
        if existing == table.rows:
            if table.rows:
                say(f"      {table.name}: {table.rows:,} rows (already there)")
            continue
        began = time.monotonic()
        copy_table(client, con, table, say, stats, rows_per_request, existing)
        say(f"      {table.name}: {table.rows:,} rows ({human_time(time.monotonic() - began)})")
    # Indexes, views and triggers come AFTER the rows: it is faster, and a trigger must never fire during the copy.
    for kind, items, what in (
        ("index", [(n, sql) for n, _t, sql in plan.indexes], "the indexes"),
        ("view", plan.views, "the views"),
        ("trigger", [(n, sql) for n, _t, sql in plan.triggers], "the triggers"),
    ):
        missing = [sql for name, sql in items if target.present.get(name) != kind]
        if missing:
            create_all(client, missing, what, stats)
            say(f"      {len(missing):,} {kind}{'' if len(missing) == 1 else 'es' if kind == 'index' else 's'} created")
    if plan.sequences:
        # AUTOINCREMENT counters: never hand out an id that was used (and later deleted) in your file.
        statements = []
        for name, seq in plan.sequences.items():
            statements.append(("UPDATE sqlite_sequence SET seq = ? WHERE name = ? AND seq < ?", [seq, name, seq]))
            statements.append((
                "INSERT INTO sqlite_sequence (name, seq) SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = ?)",
                [name, seq, name],
            ))  # fmt: skip
        stats.requests += 1
        for outcome in client.execute_each(statements):
            if not outcome.ok:
                say(f"      NOTE: could not set an id counter ({outcome.error.message}); new records may reuse an old id.")
                break


def check_totals(client, con, plan: Plan):
    """Names and totals.  Returns ``(what to say, {table name: average bytes per row}, sum problems)``.

    A missing object or a query Turso refuses still raises Failed: that is proof of damage.  A
    difference in the sums alone is only returned, because reading every row back - the real proof -
    runs next and settles it: the two database engines can add up decimal columns differently even
    when every value is the same (seen on real Turso, 2026-12-24).
    """
    wanted = (
        {("table", t.name) for t in plan.tables}
        | {("index", n) for n, _t, _s in plan.indexes}
        | {("view", n) for n, _s in plan.views}
        | {("trigger", n) for n, _t, _s in plan.triggers}
    )
    found = {(kind, name) for kind, name in client.execute("SELECT type, name FROM sqlite_master").rows}
    if wanted - found:
        lost = sorted(wanted - found)
        raise Failed(
            "These are missing in Turso: " + ", ".join(f"{kind} {name}" for kind, name in lost[:6]) + (" ..." if len(lost) > 6 else ""),
            "Nothing was deleted. Send me this whole output, and do not use this database for anything yet.",
        )
    problems, sizes = [], {}
    counters_wrong = []
    if plan.sequences:
        counters = dict(client.execute("SELECT name, seq FROM sqlite_sequence").rows)
        for name, seq in plan.sequences.items():
            if counters.get(name) != seq:
                counters_wrong.append(f'"{name}": the next-number counter is {counters.get(name)} in Turso, {seq} in your file')
    if counters_wrong:
        # The id counters are not part of any row, so reading the rows back would never see this.
        raise Failed(
            "The copy is NOT identical to your file in "
            f"{len(counters_wrong)} table(s):\n" + "\n".join(f"  - {p}" for p in counters_wrong),
            "Nothing was deleted. Send me this whole output, and do not use this database for anything yet.",
        )
    for start in range(0, len(plan.tables), 10):
        group = plan.tables[start : start + 10]
        mine = [fingerprint_local(con, t) for t in group]
        answers = client.execute_each([fingerprint_sql(t, sums) for t, (_values, sums) in zip(group, mine)])
        for table, (values, sums), outcome in zip(group, mine, answers):
            lengths = sum(v for (what, _sql), v in zip(fingerprint_parts(table, sums), values) if what.endswith("text length"))
            sizes[table.name] = 12 * (len(table.columns) + 1) + lengths / max(table.rows, 1)
            if not outcome.ok:
                raise Failed(f'Turso could not sum up the table "{table.name}".', f"Turso said: {outcome.error.message}")
            theirs = [int(v or 0) for v in outcome.result.first()]
            if values != theirs:
                problems.append(describe_difference(table, values, theirs, sums))
    if problems:
        detail = (
            f"{plural(len(plan.tables), 'table')}, {plural(plan.total_rows, 'row')}: counts, kinds, lengths and indexes equal; "
            f"{len(problems)} sum difference(s) to check row by row"
        )
    else:
        detail = f"{plural(len(plan.tables), 'table')}, {plural(plan.total_rows, 'row')}: counts, kinds, lengths, totals and indexes equal"
    return detail, sizes, problems


def check_rows(client, con, plan: Plan, sizes: dict, say) -> None:
    for table in plan.tables:
        read_back(client, con, table, say, sizes.get(table.name, 100))


KIND_WORDS = {int: "a whole number", float: "a decimal number", str: "text", bytes: "a blob", type(None): "empty (NULL)"}


def explain_row_difference(table: Table, mine, theirs) -> str:
    """Say WHERE a row differs (table, row, column, kinds) - never WHAT the values are."""
    names = ([table.rowid] if table.copy_rowid else []) + table.columns
    where = f'row number {mine[table.rowid_pos]}' if table.rowid else "a row"
    for name, a, b in zip(names, mine, theirs):
        if type(a) is not type(b):
            return f'"{table.name}", {where}, column "{name}": your file has {KIND_WORDS.get(type(a), "something else")}, Turso has {KIND_WORDS.get(type(b), "something else")}'
        if a != b:
            return f'"{table.name}", {where}, column "{name}": both are {KIND_WORDS.get(type(a), "something else")}, but they are not the same'
    return f'"{table.name}", {where}: the two rows differ'


def same_row(mine, theirs) -> bool:
    return len(mine) == len(theirs) and all(type(a) is type(b) and a == b for a, b in zip(mine, theirs))


def read_back(client, con, table: Table, say, average_row_bytes: float) -> None:
    """Read every row of the table back from Turso, in a fixed order, and compare it with your file."""
    if not table.rows:
        return
    names = ", ".join(table.insert_names)
    order = f" ORDER BY {table.order}" if table.order else ""
    page = int(max(1, min(READBACK_ROWS, READBACK_BYTES // max(average_row_bytes, 1))))
    mine = con.execute(f"SELECT {names} FROM {quote(table.name)}{order}")
    sql = f"SELECT {names} FROM {quote(table.name)}{order} LIMIT ? OFFSET ?"
    done = 0
    while done < table.rows:
        rows = client.execute(sql, [page, done]).rows
        if not rows:
            raise Failed(f'Turso has fewer rows in "{table.name}" than your file ({done:,} of {table.rows:,}).', _KEEP)
        for theirs in rows:
            mine_row = mine.fetchone()
            if mine_row is None or not same_row(mine_row, theirs):
                raise Failed(
                    "The copy is NOT identical to your file:\n  - " + (explain_row_difference(table, mine_row, theirs) if mine_row else f'"{table.name}" has more rows in Turso'),
                    _KEEP,
                )
            done += 1
            if done % PROGRESS_EVERY == 0 and done < table.rows:
                say(f"        {table.name}: {done:,} of {table.rows:,} rows read back ...")
    if mine.fetchone() is not None:
        raise Failed(f'Turso has fewer rows in "{table.name}" than your file.', _KEEP)


_KEEP = "Nothing was deleted. Send me this whole output, and do not use this database for anything yet."


def _print_plan(say, plan: Plan, rows_per_request: int) -> None:
    say()
    say("Largest tables:")
    for table in sorted(plan.tables, key=lambda t: -t.rows)[:12]:
        say(f"    {table.name:<40} {table.rows:>9,} rows")
    if len(plan.tables) > 12:
        say(f"    ... and {len(plan.tables) - 12} more tables")
    requests = sum(math.ceil(t.rows / rows_per_request) for t in plan.tables if t.rows)
    say()
    say(f"Also: {len(plan.indexes)} indexes, {len(plan.views)} views, {len(plan.triggers)} triggers.")
    say(f"A real run would send the rows in about {requests:,} requests to Turso (the checks add more). Nothing was sent: this was a dry run.")


def _again(step: int) -> str:
    return "Nothing was deleted. Run the same command again: it carries on where it stopped." if step >= 5 else ""


def _report_failure(say, step: int, what: str, hint: str) -> None:
    say()
    for line in what.splitlines():
        say(f"      {line}")
    if hint:
        say()
        for line in hint.rstrip().splitlines():
            say(f"      {line}" if line.strip() else "")
    say()
    say(f"FAIL - stopped at step {step} of {STEPS}.")
    if step >= 5:
        say("Rows already copied stay in Turso. Nothing was deleted, and your file was not changed.")
    elif step == 4:
        say("Nothing was copied. (A test table named _ams_import_rehearsal, if one is left, is harmless.)")
    else:
        say("Nothing in your Turso database was changed.")


if __name__ == "__main__":
    at_a_console = sys.stdin.isatty() and sys.stdout.isatty()
    sys.exit(main(ask_hidden=terminal_hidden_prompt if at_a_console else None))
