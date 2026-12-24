"""Copying an old SQLite file into Turso: tools/turso_import.py.

It is run against the fake Turso server (a real client over a real socket on this machine), in
BOTH worlds: a server that checks the links between tables by itself (as the hosted Turso may) and
one that does not.  The promises that matter most: every value arrives exactly as it was (kind,
digits, bytes), the user's file is never changed, nothing in Turso is ever deleted or overwritten,
a copy that stops half way carries on without doubling rows, a copy that is NOT identical is caught
and named, and the token is never printed.  Many tests break a rule on purpose and expect the tool
to notice.
"""
import hashlib
import io
import json
import math
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from blueprints.offline_sync.db import ResultSet, TursoAuthError, TursoClient, TursoConnectionError, TursoQueryError
from offline_sync_fake_turso import FakeTurso
from tools import turso_import

REPO = Path(__file__).resolve().parent.parent
TOKEN = "eyJ-this-is-a-secret-token-0123456789"
COPY_INSERT = ('INSERT INTO "', 'INSERT OR IGNORE INTO "')  # the rehearsal's own inserts are written without quotes


@pytest.fixture
def fake(request, tmp_path, monkeypatch):
    """The fake Turso.  By default it checks the links between tables by itself (the strict world, as the hosted
    Turso may do); a test marked ``@BOTH_WORLDS`` also runs against one that does not."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setattr(turso_import, "_pause", lambda seconds: None)  # never really wait between retries
    with FakeTurso(tmp_path / "turso.db", token=TOKEN, enforce_foreign_keys=getattr(request, "param", True)) as server:
        yield server


BOTH_WORLDS = pytest.mark.parametrize("fake", [False, True], indirect=True, ids=["links-not-checked", "links-checked"])


def env_for(fake, token=TOKEN):
    return {"TURSO_DATABASE_URL": fake.url, "TURSO_AUTH_TOKEN": token}


def run(args, environ, ask_hidden=None):
    out = io.StringIO()
    code = turso_import.main([str(a) for a in args], environ=environ, stdout=out, ask_hidden=ask_hidden)
    return code, out.getvalue()


# ------------------------------------------------------------ the source ----
def make_source(path, clients=245):
    """A small file that has one of everything an ERP file can have."""
    con = sqlite3.connect(str(path))
    con.executescript(
        """
        CREATE TABLE client (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT, balance REAL, photo BLOB);
        CREATE TABLE "order" (code TEXT PRIMARY KEY, client_id INTEGER REFERENCES client(id), "total amount" INTEGER, note TEXT);
        CREATE TABLE loose (a, b);
        CREATE TABLE kv (k TEXT PRIMARY KEY, v) WITHOUT ROWID;
        CREATE TABLE audit (id INTEGER PRIMARY KEY, what TEXT);
        CREATE TABLE empty_one (id INTEGER PRIMARY KEY, x TEXT);
        CREATE TABLE tree (id INTEGER PRIMARY KEY, up INTEGER REFERENCES tree(id));
        CREATE INDEX idx_client_name ON client(name);
        CREATE UNIQUE INDEX idx_order_client ON "order"(client_id, code);
        CREATE VIEW rich AS SELECT name FROM client WHERE balance > 100;
        """
    )
    for i in range(1, clients + 6):
        con.execute(
            "INSERT INTO client(name, phone, balance, photo) VALUES (?,?,?,?)",
            (f"Client {i} \u0679\u06cc\u0633\u0679", None if i % 7 == 0 else f"03{i:09d}", i * 1.25, bytes([i % 256, 0, 255])),
        )
    con.execute("DELETE FROM client WHERE id > ?", (clients,))  # the AUTOINCREMENT counter is now ABOVE the biggest id
    for i in range(40):  # the orders name clients that are copied LATER in some tables' order: links are only checked if asked
        con.execute('INSERT INTO "order" VALUES (?,?,?,?)', (f"O{i:03d}", 1 + i % 5, 2**40 + i, "x" * (i * 50)))
    for i in range(10):
        con.execute("INSERT INTO loose VALUES (?,?)", (i, f"v{i}"))
    con.execute("DELETE FROM loose WHERE a IN (2, 3)")  # row numbers with gaps
    for key in ("a", "b", "c"):
        con.execute("INSERT INTO kv VALUES (?,?)", (key, 1.5))
    for i in range(5):
        con.execute("INSERT INTO audit(what) VALUES (?)", (f"entry {i}",))
    con.execute("INSERT INTO tree VALUES (1, 2)")  # a child that comes BEFORE its parent, in the same table
    con.execute("INSERT INTO tree VALUES (2, 3)")
    con.execute("INSERT INTO tree VALUES (3, NULL)")
    # The trigger is made LAST: if the tool created it before the rows, every client row would add an audit row.
    con.execute("CREATE TRIGGER client_ai AFTER INSERT ON client BEGIN INSERT INTO audit(what) VALUES ('new client'); END")
    con.commit()
    con.close()
    return Path(path)


@pytest.fixture
def source(tmp_path):
    (tmp_path / "files").mkdir()
    return make_source(tmp_path / "files" / "old data.amsdb")  # a space in the name, like the real folder


def typed(rows):
    """Rows with the KIND of every value attached: 1 and 1.0 and '1' must stay different."""
    return [tuple((type(v).__name__, v) for v in row) for row in rows]


def table_names(con):
    return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")]


def all_rows(con, name):
    q = '"' + name.replace('"', '""') + '"'
    try:
        return typed(con.execute(f"SELECT rowid, * FROM {q} ORDER BY 1").fetchall())
    except sqlite3.OperationalError:  # WITHOUT ROWID
        return typed(sorted(con.execute(f"SELECT * FROM {q}").fetchall(), key=repr))


def differences(src_path, fake):
    """Every table, every row, with row numbers and kinds: which tables differ between the file and the fake Turso."""
    mine = sqlite3.connect(str(src_path))
    theirs = fake.db()
    try:
        return [name for name in table_names(mine) if all_rows(mine, name) != all_rows(theirs, name)]
    finally:
        mine.close()
        theirs.close()


def objects(path_or_con, kind):
    con = path_or_con if isinstance(path_or_con, sqlite3.Connection) else sqlite3.connect(str(path_or_con))
    return dict(con.execute("SELECT name, sql FROM sqlite_master WHERE type = ? AND sql IS NOT NULL", (kind,)).fetchall())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pipeline_requests(fake):
    return [r for seen in fake.requests_seen for r in (seen["json"] or {}).get("requests", [])]


def insert_groups(fake, table=None):
    """The groups of rows the tool sent: a list of lists of INSERT texts (never the rehearsal's)."""
    found = []
    for request in pipeline_requests(fake):
        if request.get("type") != "batch":
            continue
        inserts = [s["stmt"]["sql"] for s in request["batch"]["steps"] if s["stmt"]["sql"].startswith(COPY_INSERT)]
        if inserts and (table is None or f'INTO "{table}"' in inserts[0]):
            found.append(inserts)
    return found


# ----------------------------------------------------------------- PASS ----
@BOTH_WORLDS
def test_a_fresh_database_gets_an_identical_copy(fake, source):
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert "PASS" in text and "FAIL" not in text
    assert differences(source, fake) == []
    for step in range(1, 7):
        assert f"[{step}/6]" in text
    assert "7 tables, 304 rows" in text


@BOTH_WORLDS
def test_the_note_about_checked_links_appears_only_on_a_server_that_does_that(fake, source):
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert ("checks the links between tables by itself" in text) == fake.enforce_foreign_keys


@BOTH_WORLDS
def test_children_may_arrive_before_their_parents_even_when_the_server_checks_links(fake, source):
    """order -> client, and tree -> tree (row 1 names row 2): the file has them; the server must not refuse."""
    assert run([source], env_for(fake))[0] == 0
    theirs = fake.db()
    assert theirs.execute("SELECT id, up FROM tree ORDER BY id").fetchall() == [(1, 2), (2, 3), (3, None)]
    assert theirs.execute('SELECT COUNT(*) FROM "order"').fetchone()[0] == 40
    theirs.close()


def test_every_group_of_rows_is_sent_with_the_link_check_switched_off_before_the_transaction(fake, source):
    assert run([source], env_for(fake))[0] == 0
    groups = [r for r in pipeline_requests(fake) if r.get("type") == "batch"]
    copy_groups = [g for g in groups if any(s["stmt"]["sql"].startswith(COPY_INSERT) for s in g["batch"]["steps"])]
    assert copy_groups
    for group in copy_groups:
        sql = [s["stmt"]["sql"] for s in group["batch"]["steps"]]
        assert sql[0] == "PRAGMA foreign_keys = OFF" and sql[1] == "BEGIN IMMEDIATE" and sql[-2:] == ["COMMIT", "ROLLBACK"]


@BOTH_WORLDS
def test_every_kind_of_value_arrives_exactly_as_it_was(fake, tmp_path):
    path = tmp_path / "values.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE v (id INTEGER PRIMARY KEY, i INTEGER, r REAL, t TEXT, b BLOB, anything)")
    awkward = [
        (1, 0, 0.0, "", b"", None),
        (2, 2**62, 0.1, "it's \"quoted\"\nnew line \\ back\\slash % ? :name @x $y", b"\x00\x01\xfe\xff", "007"),
        (3, -(2**63), -1e300, "\u0679\u06cc\u0633\u0679 \U0001f600 \u00e9", bytes(range(256)), 12345678901234),
        (4, 2**63 - 1, 5e-324, "1e5", b"\x00", 1.0),
        (5, -1, 1.7976931348623157e308, "x" * 100_000, b"\x00" * 1000, b"\x00\x01"),
        (6, None, None, None, None, "text that looks like a number: 42"),
    ]
    con.executemany("INSERT INTO v VALUES (?,?,?,?,?,?)", awkward)
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    assert differences(path, fake) == []
    theirs = fake.db()
    assert theirs.execute("SELECT typeof(i), typeof(r), typeof(t), typeof(b) FROM v WHERE id = 2").fetchone() == ("integer", "real", "text", "blob")
    assert theirs.execute("SELECT typeof(anything) FROM v ORDER BY id").fetchall() == [("null",), ("text",), ("integer",), ("real",), ("blob",), ("text",)]
    theirs.close()


@BOTH_WORLDS
def test_row_numbers_are_kept_for_tables_without_an_integer_key(fake, source):
    assert run([source], env_for(fake))[0] == 0
    mine, theirs = sqlite3.connect(str(source)), fake.db()
    assert theirs.execute("SELECT rowid, a, b FROM loose ORDER BY rowid").fetchall() == mine.execute("SELECT rowid, a, b FROM loose ORDER BY rowid").fetchall()
    assert [r[0] for r in theirs.execute("SELECT rowid FROM loose")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10][:0] + [r[0] for r in mine.execute("SELECT rowid FROM loose")]
    assert theirs.execute('SELECT code, rowid FROM "order" ORDER BY rowid').fetchall() == mine.execute('SELECT code, rowid FROM "order" ORDER BY rowid').fetchall()
    theirs.close()


def test_without_rowid_tables_and_empty_tables_are_copied(fake, source):
    assert run([source], env_for(fake))[0] == 0
    theirs = fake.db()
    assert theirs.execute("SELECT k, v FROM kv ORDER BY k").fetchall() == [("a", 1.5), ("b", 1.5), ("c", 1.5)]
    assert "empty_one" in table_names(theirs)
    assert theirs.execute("SELECT COUNT(*) FROM empty_one").fetchone()[0] == 0
    theirs.close()


def test_autoincrement_counters_are_carried_over_so_old_ids_are_never_reused(fake, source):
    assert run([source], env_for(fake))[0] == 0
    mine = sqlite3.connect(str(source))
    biggest = mine.execute("SELECT MAX(id) FROM client").fetchone()[0]
    counter = mine.execute("SELECT seq FROM sqlite_sequence WHERE name = 'client'").fetchone()[0]
    assert counter > biggest  # the file really has deleted ids above its biggest id
    theirs = fake.db()
    assert theirs.execute("SELECT seq FROM sqlite_sequence WHERE name = 'client'").fetchone()[0] == counter
    theirs.execute("INSERT INTO client(name) VALUES ('new one')")
    assert theirs.execute("SELECT MAX(id) FROM client").fetchone()[0] == counter + 1
    theirs.close()


def test_names_that_need_quoting_work(fake, tmp_path):
    path = tmp_path / "names.db"
    con = sqlite3.connect(str(path))
    con.execute('CREATE TABLE "my ""odd"" table" ("select" TEXT, "from x" INTEGER, "group" REAL)')
    con.execute('CREATE TABLE "group" (id INTEGER PRIMARY KEY, "order" TEXT)')
    con.execute('INSERT INTO "my ""odd"" table" VALUES (?, ?, ?)', ("a", 1, 2.5))
    con.execute("INSERT INTO \"group\" VALUES (1, 'x')")
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    assert differences(path, fake) == []


def test_indexes_views_and_triggers_are_made_after_the_rows_and_never_fire_during_the_copy(fake, source):
    assert run([source], env_for(fake))[0] == 0
    theirs = fake.db()
    assert set(objects(theirs, "index")) == set(objects(source, "index")) == {"idx_client_name", "idx_order_client"}
    assert set(objects(theirs, "view")) == {"rich"} and set(objects(theirs, "trigger")) == {"client_ai"}
    assert theirs.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 5  # the trigger did NOT run for the 245 clients ...
    theirs.execute("INSERT INTO client(name) VALUES ('after the copy')")
    assert theirs.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 6  # ... but it works from now on
    theirs.close()
    kinds = []  # the order of the requests
    for request in pipeline_requests(fake):
        if request.get("type") == "batch":
            kinds += ["rows" if s["stmt"]["sql"].startswith(COPY_INSERT) else "other" for s in request["batch"]["steps"]]
        elif request.get("type") == "execute":
            sql = request["stmt"]["sql"]
            kinds.append("later" if sql.startswith(("CREATE INDEX", "CREATE UNIQUE INDEX", "CREATE VIEW", "CREATE TRIGGER")) else "other")
    assert max(i for i, k in enumerate(kinds) if k == "rows") < min(i for i, k in enumerate(kinds) if k == "later")


def test_the_rows_are_sent_in_groups_of_the_chosen_size(fake, tmp_path):
    path = make_source(tmp_path / "big.db", clients=2350)
    code, text = run([path, "--rows-per-request", "100"], env_for(fake))
    assert code == 0, text
    groups = insert_groups(fake, "client")
    assert len(groups) == 24 and max(len(g) for g in groups) == 100  # 2,350 rows = 23 full groups + 1 of 50
    assert differences(path, fake) == []


def test_big_rows_are_split_by_size_not_only_by_count(fake, tmp_path):
    path = tmp_path / "heavy.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE doc (id INTEGER PRIMARY KEY, body TEXT)")
    con.executemany("INSERT INTO doc VALUES (?, ?)", [(i, "z" * 120_000) for i in range(1, 7)])
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    groups = insert_groups(fake, "doc")
    assert len(groups) == 3 and all(len(g) == 2 for g in groups)  # 2 x 120 KB passes the 200 KB limit
    assert differences(path, fake) == []


def test_rows_with_non_english_text_are_split_by_their_real_size_in_the_request(fake, tmp_path):
    """JSON writes every Urdu letter as 6 bytes, so 100 rows of Urdu must not all go in one request."""
    path = tmp_path / "urdu.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE note (id INTEGER PRIMARY KEY, body TEXT)")
    con.executemany("INSERT INTO note VALUES (?, ?)", [(i, "\u0679" * 1000) for i in range(1, 101)])  # 1,000 letters = 6,000 bytes on the wire
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    groups = insert_groups(fake, "note")
    assert len(groups) >= 3 and max(len(g) for g in groups) <= 34  # 200,000 / ~6,030 bytes per row
    wire = [len(json.dumps(seen["json"], separators=(",", ":"))) for seen in fake.requests_seen if seen["json"] and "INSERT" in json.dumps(seen["json"])[:400]]
    assert wire and max(wire) < 230_000  # a request never grows far past the limit
    assert differences(path, fake) == []


def test_row_size_counts_what_the_request_will_really_hold():
    size = turso_import.row_size
    assert size((1, 2.5, None)) == 12 * 3 + 20 * 3
    assert size(("abc",)) == 12 + 3 and size(("\u0679\u06cc",)) == 12 + 12
    assert size((b"x" * 300,)) == 12 + 404


def test_progress_lines_appear_inside_big_tables(fake, source, monkeypatch):
    monkeypatch.setattr(turso_import, "PROGRESS_EVERY", 50)
    code, text = run([source, "--rows-per-request", "25"], env_for(fake))
    assert code == 0
    assert "client: 50 of 245 rows ..." in text and "client: 200 of 245 rows ..." in text
    assert "client: 50 of 245 rows read back ..." in text and "client: 200 of 245 rows read back ..." in text


# ----------------------------------------------------- the file is safe ----
def test_the_file_is_never_changed(fake, source):
    before, before_files = sha(source), sorted(os.listdir(source.parent))
    assert run([source], env_for(fake))[0] == 0
    assert sha(source) == before
    assert sorted(os.listdir(source.parent)) == before_files  # no -journal, -wal or -shm left beside it


def test_a_read_only_file_can_be_read(fake, source):
    os.chmod(source, 0o444)
    assert run([source], env_for(fake))[0] == 0


def test_dry_run_reads_the_file_only_and_asks_for_nothing(fake, source):
    asked = []
    code, text = run([source, "--dry-run"], {}, ask_hidden=lambda prompt: asked.append(prompt) or "x")
    assert code == 0, text
    assert asked == [] and fake.requests_seen == []
    assert "7 tables" in text and "client" in text and "dry run" in text.lower()
    assert "PASS" not in text and "FAIL" not in text


def test_a_missing_file_fails_before_the_secrets_are_asked(fake, tmp_path):
    asked = []
    code, text = run([tmp_path / "nope.amsdb"], {}, ask_hidden=lambda prompt: asked.append(prompt) or "x")
    assert code == 1 and asked == [] and fake.requests_seen == []
    assert "cannot find the file" in text and "FAIL - stopped at step 1 of 6" in text


def test_a_file_that_is_not_sqlite_fails_in_plain_words(fake, tmp_path):
    junk = tmp_path / "junk.amsdb"
    junk.write_bytes(b"this is not a database " * 100)
    code, text = run([junk], env_for(fake))
    assert code == 1 and "not an SQLite database" in text and "step 1 of 6" in text
    assert fake.requests_seen == []


def test_a_file_without_tables_fails(fake, tmp_path):
    path = tmp_path / "empty.db"
    sqlite3.connect(str(path)).close()
    code, text = run([path], env_for(fake))
    assert code == 1 and "nothing to copy" in text


def test_virtual_tables_are_refused_before_anything_is_sent(fake, tmp_path):
    path = tmp_path / "fts.db"
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE VIRTUAL TABLE notes USING fts5(body)")
    except sqlite3.OperationalError:
        pytest.skip("this SQLite has no full-text search")
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 1 and "virtual" in text and fake.requests_seen == []


def test_only_copies_just_those_tables_and_leaves_views_and_triggers_out(fake, source):
    code, text = run([source, "--only", "client,loose"], env_for(fake))
    assert code == 0, text
    theirs = fake.db()
    assert set(table_names(theirs)) == {"client", "loose"}
    assert set(objects(theirs, "index")) == {"idx_client_name"}  # only the indexes of the tables that were copied
    assert not objects(theirs, "view") and not objects(theirs, "trigger")  # they might use tables that were left out
    assert "view(s) and trigger(s) are not copied" in text
    theirs.close()


def test_skip_leaves_the_named_tables_out_and_the_trigger_that_needs_one_of_them(fake, source):
    code, text = run([source, "--skip", "audit,kv"], env_for(fake))
    assert code == 0, text
    theirs = fake.db()
    assert {"audit", "kv"}.isdisjoint(table_names(theirs))
    assert not objects(theirs, "trigger")  # client_ai writes into audit: copying it would break every new client later
    theirs.execute("INSERT INTO client(name) VALUES ('works')")  # which proves it
    theirs.close()


def test_an_unknown_table_name_is_refused(fake, source):
    code, text = run([source, "--only", "clinet"], env_for(fake))
    assert code == 1 and 'no table called "clinet"' in text


# ---------------------------------------------------------- the secrets ----
def test_the_address_and_token_are_asked_in_hidden_prompts_and_never_shown(fake, source):
    answers = iter([fake.url, TOKEN])
    prompts = []

    def ask_hidden(prompt):
        prompts.append(prompt)
        return next(answers)

    code, text = run([source], {}, ask_hidden=ask_hidden)
    assert code == 0, text
    assert len(prompts) == 2 and "Address" in prompts[0] and "Token" in prompts[1]
    assert TOKEN not in text
    assert "used for this copy only" in text and "NEW, EMPTY" in text


def test_nothing_set_up_and_nothing_to_ask_is_a_plain_fail(fake, source):
    code, text = run([source], {})
    assert code == 1 and "Nothing is set up yet" in text and "step 2 of 6" in text
    assert "Nothing in your Turso database was changed" in text


def test_a_wrong_token_fails_at_step_2_and_changes_nothing(fake, source):
    code, text = run([source], env_for(fake, token="eyJ-wrong-token-9999999999"))
    assert code == 1 and "step 2 of 6" in text
    assert "eyJ-wrong-token-9999999999" not in text and TOKEN not in text
    assert table_names(fake.db()) == []


def test_the_local_test_file_mode_is_refused(fake, source, tmp_path):
    code, text = run([source], {"OFFLINE_SYNC_LOCAL_DB": str(tmp_path / "x.db")})
    assert code == 1 and "local test file" in text and "step 2 of 6" in text
    assert fake.requests_seen == []


def test_the_client_waits_long_enough_for_a_big_request(fake, source, monkeypatch):
    seen = []
    real = TursoClient.__init__

    def spy(self, url, token, connect_timeout=5.0, read_timeout=20.0):
        seen.append(read_timeout)
        real(self, url, token, connect_timeout, read_timeout)

    monkeypatch.setattr(TursoClient, "__init__", spy)
    assert run([source], env_for(fake))[0] == 0
    assert seen and min(seen) >= 90


def test_an_unexpected_crash_is_reported_without_the_token(fake, source, monkeypatch):
    def boom(client, plan):
        raise RuntimeError(f"internal trouble with {TOKEN}")

    monkeypatch.setattr(turso_import, "look_at_target", boom)
    code, text = run([source], env_for(fake))
    assert code == 1 and "Unexpected problem" in text and "Please send me this whole output" in text
    assert TOKEN not in text and "****" in text


# ---------------------------------------------------- what is in Turso ----
def test_a_database_that_already_holds_a_foreign_table_is_refused_and_not_touched(fake, source):
    """A table nobody here made means this is not the database of this file: refuse it, touch nothing."""
    con = fake.db()
    con.execute("CREATE TABLE someone_elses (id INTEGER PRIMARY KEY, note TEXT)")
    con.execute("INSERT INTO someone_elses VALUES (1, 'not mine')")
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 3 of 6" in text
    assert "already holds other tables: someone_elses" in text and "new, empty database" in text
    theirs = fake.db()
    assert table_names(theirs) == ["someone_elses"]  # nothing was added
    assert theirs.execute("SELECT * FROM someone_elses").fetchall() == [(1, "not mine")]
    theirs.close()


def test_the_offline_inbox_may_share_the_database_with_the_business_data(fake, source):
    """ADR-0009: the ERP tables and sync_inbox live in ONE database, so the copy must not refuse the inbox."""
    con = fake.db()
    con.execute("CREATE TABLE sync_inbox (client_uuid TEXT PRIMARY KEY, payload TEXT)")
    con.execute("INSERT INTO sync_inbox VALUES ('abc', 'keep me')")
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert "PASS - the copy in Turso matches your file." in text
    theirs = fake.db()
    assert theirs.execute("SELECT * FROM sync_inbox").fetchall() == [("abc", "keep me")]  # the inbox is untouched
    assert "client" in table_names(theirs)  # and the business data arrived
    theirs.close()
    assert differences(source, fake) == []


def test_a_table_with_more_rows_than_the_file_is_refused_and_nothing_is_added(fake, source):
    con = fake.db()
    con.execute("CREATE TABLE audit (id INTEGER PRIMARY KEY, what TEXT)")
    con.executemany("INSERT INTO audit(what) VALUES (?)", [(f"other {i}",) for i in range(9)])  # the file has 5
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 3 of 6" in text
    assert '"audit" already holds 9 rows, but your file has only 5' in text and "new, empty database" in text
    theirs = fake.db()
    assert table_names(theirs) == ["audit"] and theirs.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 9
    theirs.close()


@BOTH_WORLDS
def test_running_it_again_changes_nothing_and_passes(fake, source):
    assert run([source], env_for(fake))[0] == 0
    fake.requests_seen.clear()
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert "0 rows to copy" in text and "already complete" in text and "(already there)" in text
    assert insert_groups(fake) == []
    assert differences(source, fake) == []


def test_the_rehearsal_leaves_nothing_behind(fake, source):
    assert run([source], env_for(fake))[0] == 0
    assert not [n for n in table_names(fake.db()) if n.startswith("_ams_import_rehearsal")]


def test_a_leftover_rehearsal_table_is_not_mistaken_for_foreign_data(fake, source):
    con = fake.db()
    con.execute("CREATE TABLE _ams_import_rehearsal (id INTEGER)")
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 0, text


@BOTH_WORLDS
def test_a_refused_rehearsal_command_is_a_plain_fail_at_step_4(fake, source):
    con = fake.db()
    con.execute("CREATE VIEW _ams_import_rehearsal AS SELECT 1")  # DROP TABLE on a view is refused by the database
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 4 of 6" in text
    assert "Turso refused one of the commands the copy uses" in text and "Turso said:" in text and "send me this whole output" in text
    assert "client" not in table_names(fake.db())  # no data table was made


def test_a_rehearsal_that_comes_back_different_is_a_plain_fail_at_step_4(fake, source, monkeypatch):
    real = TursoClient.execute

    def altered(self, sql, args=()):
        result = real(self, sql, args)
        if "FROM _ams_import_rehearsal ORDER BY id" in sql:  # the server "forgets" a character of the first text
            rows = [list(r) for r in result.rows]
            rows[0][2] = rows[0][2][:-1]
            return ResultSet(result.columns, [tuple(r) for r in rows], result.rows_affected, result.last_insert_rowid)
        return result

    monkeypatch.setattr(TursoClient, "execute", altered)
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 4 of 6" in text and "came back different" in text and "send me this whole output" in text
    assert "client" not in table_names(fake.db())


def test_a_refused_create_is_a_plain_fail_at_step_5_and_names_what_turso_said(fake, source):
    con = fake.db()
    con.execute("CREATE VIEW client AS SELECT 1 AS x")  # a view already has the name of a table in the file
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 5 of 6" in text
    assert "Turso refused to create the tables" in text and "Turso said:" in text and "client" in text
    assert "Rows already copied stay in Turso" in text


def test_a_server_that_refuses_the_switch_is_a_plain_fail_at_step_4_and_nothing_is_copied(fake, source, monkeypatch):
    monkeypatch.setattr(turso_import, "FK_OFF", "THIS IS NOT SQL")  # a server that does not accept the command
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 4 of 6" in text and "Turso refused one of the commands the copy uses" in text
    assert "client" not in table_names(fake.db())


def test_a_server_that_checks_links_and_ignores_the_switch_is_noticed_in_the_rehearsal(fake, source, monkeypatch):
    monkeypatch.setattr(turso_import, "FK_OFF", "SELECT 1")  # runs, but changes nothing
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 4 of 6" in text
    assert "would not switch that off" in text and "send me this whole output" in text
    assert "client" not in table_names(fake.db())


# ----------------------------------------------------------- resilience ----
def _wrap_batch(monkeypatch, decide):
    """Wrap TursoClient.batch.  decide(n, statements) -> None | 'before' | 'after' | an Exception to raise.

    ``n`` counts only the groups of ROWS of the real copy (not the rehearsal, not the creating of tables).
    """
    real = TursoClient.batch
    state = {"inserts": 0}

    def wrapper(self, statements, setup=()):
        statements = list(statements)
        first = statements[0] if statements else ""
        is_copy = isinstance(first, tuple) and first[0].startswith(COPY_INSERT)
        verdict = None
        if is_copy:
            state["inserts"] += 1
            verdict = decide(state["inserts"], statements)
        if isinstance(verdict, BaseException):
            raise verdict
        if verdict == "before":  # the request never reached Turso
            raise TursoConnectionError("simulated: the connection dropped before sending")
        result = real(self, statements, setup=setup)
        if verdict == "after":  # Turso saved it, but the answer never came back
            raise TursoConnectionError("simulated: the answer was lost")
        return result

    monkeypatch.setattr(TursoClient, "batch", wrapper)
    return state


@BOTH_WORLDS
def test_a_lost_answer_is_retried_and_never_doubles_rows(fake, source, monkeypatch):
    _wrap_batch(monkeypatch, lambda n, s: "after" if n in (2, 6) else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 0, text
    assert differences(source, fake) == []
    theirs = fake.db()
    assert theirs.execute("SELECT COUNT(*) FROM client").fetchone()[0] == 245
    theirs.close()


def test_a_request_that_never_arrived_is_sent_again(fake, source, monkeypatch):
    _wrap_batch(monkeypatch, lambda n, s: "before" if n in (1, 3) else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 0, text
    assert differences(source, fake) == []


def test_it_gives_up_after_the_retries_and_says_to_run_it_again(fake, source, monkeypatch):
    _wrap_batch(monkeypatch, lambda n, s: "before" if n >= 3 else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 1 and "step 5 of 6" in text
    assert "Run the same command again" in text and "carries on where it stopped" in text
    assert "Rows already copied stay in Turso" in text


@BOTH_WORLDS
def test_a_stopped_copy_carries_on_where_it_stopped_without_doubling_rows(fake, source, monkeypatch):
    refuse = {"on": True}
    _wrap_batch(monkeypatch, lambda n, s: TursoQueryError("disk is full", "SQLITE_FULL") if refuse["on"] and n == 4 else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 1 and "step 5 of 6" in text and "Turso said: disk is full" in text
    theirs = fake.db()
    stopped_at = theirs.execute("SELECT COUNT(*) FROM client").fetchone()[0]
    theirs.close()
    assert stopped_at == 150  # three finished groups of 50, the fourth refused as a whole
    refuse["on"] = False
    fake.requests_seen.clear()
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 0, text
    assert differences(source, fake) == []
    assert "half-copied: carrying on" in text
    assert sum(len(g) for g in insert_groups(fake, "client")) == 245 - stopped_at  # only the missing rows were sent


def test_a_half_copied_table_carries_on_after_its_last_row(fake, source):
    mine = sqlite3.connect(str(source))
    con = fake.db()
    con.execute(mine.execute("SELECT sql FROM sqlite_master WHERE name = 'client'").fetchone()[0])
    con.executemany("INSERT INTO client VALUES (?,?,?,?,?)", mine.execute("SELECT id, name, phone, balance, photo FROM client WHERE id <= 100 ORDER BY id").fetchall())
    con.commit()
    con.close()
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert "1 table half-copied: carrying on" in text
    assert differences(source, fake) == []
    assert sum(len(g) for g in insert_groups(fake, "client")) == 145


def test_a_refused_token_in_the_middle_is_not_retried(fake, source, monkeypatch):
    state = _wrap_batch(monkeypatch, lambda n, s: TursoAuthError("Turso refused the token") if n == 2 else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 1 and "step 5 of 6" in text and "refused the token" in text
    assert state["inserts"] == 2  # one try, no repeats


def test_ctrl_c_is_reported_in_plain_words(fake, source, monkeypatch):
    _wrap_batch(monkeypatch, lambda n, s: KeyboardInterrupt() if n == 2 else None)
    code, text = run([source, "--rows-per-request", "50"], env_for(fake))
    assert code == 1 and "You stopped the copy" in text and "Run the same command again" in text


def test_a_value_turso_cannot_hold_is_named_by_table_never_shown(fake, tmp_path):
    path = tmp_path / "inf.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE m (id INTEGER PRIMARY KEY, x REAL)")
    con.execute("INSERT INTO m VALUES (1, 1e999)")  # SQLite stores this as infinity
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 1 and 'in the table "m"' in text and "infinity" in text.lower() and "step 5 of 6" in text


# ------------------------------------------------- the copy is checked ----
def _corrupt(monkeypatch, table, change, which=3):
    """Silently alter one row on its way to Turso (what a bug or a bad network might do)."""
    real = TursoClient.batch
    done = {"yes": False}

    def wrapper(self, statements, setup=()):
        statements = list(statements)
        first = statements[0] if statements else ""
        if not done["yes"] and isinstance(first, tuple) and f'INTO "{table}"' in first[0]:
            done["yes"] = True
            statements = [(sql, change(list(args))) if i == which else (sql, args) for i, (sql, args) in enumerate(statements)]
        return real(self, statements, setup=setup)

    monkeypatch.setattr(TursoClient, "batch", wrapper)


@pytest.mark.parametrize(
    "table, which, change, expected",
    [
        ("client", 3, lambda a: a[:1] + [a[1] + "!"] + a[2:], 'column "name": both are text, but they are not the same'),  # name gets one character longer
        ("client", 3, lambda a: a[:3] + [a[3] + 0.5] + a[4:], 'column "balance": both are a decimal number, but they are not the same'),  # balance 5.0 -> 5.5
        ("client", 3, lambda a: a[:2] + [str(a[2]).encode()] + a[3:], "your file has text, Turso has a blob"),  # a phone number stored as bytes
        ("client", 3, lambda a: a[:4] + [b"\x01\x02\x03\x04"] + a[5:], 'column "photo": both are a blob, but they are not the same'),  # photo 3 bytes -> 4 bytes
        ("client", 3, lambda a: a[:2] + [None] + a[3:], "your file has text, Turso has empty (NULL)"),  # a phone number lost
        ("kv", 0, lambda a: [a[0], 1], 'column "v": both are a decimal number, but they are not the same'),  # CAST(? AS REAL) keeps the column REAL: 1.5 became 1.0
    ],
    ids=["longer-text", "other-decimal", "text-became-blob", "longer-blob", "lost-value", "decimal-became-whole"],
)
def test_a_copy_that_differs_by_one_value_is_caught_and_named(fake, source, monkeypatch, table, which, change, expected):
    _corrupt(monkeypatch, table, change, which=which)
    code, text = run([source], env_for(fake))
    assert code == 1, text
    assert "step 6 of 6" in text and "NOT identical" in text and f'"{table}"' in text and expected in text
    assert "do not use this database" in text and "PASS" not in text


def test_a_real_number_stored_as_a_whole_number_in_a_decimal_column_is_not_a_difference(fake, source, monkeypatch):
    """SQLite itself turns 5 into 5.0 in a REAL column, so the data is identical and the check must not cry wolf."""
    _corrupt(monkeypatch, "client", lambda a: a[:3] + [int(a[3])] + a[4:], which=3)  # balance 5.0 sent as 5
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert differences(source, fake) == []


def test_amounts_that_need_every_digit_survive_the_copy(fake, tmp_path):
    """A value the ERP produced by arithmetic (22692.600000000002) must arrive in Turso
    exactly: hosted Turso read JSON-number floats as 15 significant digits (2026-12-24).
    The fake models that, so this fails if floats are sent as JSON numbers again."""
    path = tmp_path / "files" / "artifacts.amsdb"
    path.parent.mkdir()
    con = sqlite3.connect(str(path))
    con.executescript(
        """
        CREATE TABLE amount (id INTEGER PRIMARY KEY, note TEXT, value REAL);
        CREATE TABLE num (id INTEGER PRIMARY KEY, value NUMERIC);
        """
    )
    for i, v in enumerate([22692.600000000002, 1583.9999999999975, 9.094947017729282e-13, 0.1, 1.5, 5.0], 1):
        con.execute("INSERT INTO amount(note, value) VALUES (?, ?)", (f"row {i}", v))
        con.execute("INSERT INTO num(value) VALUES (?)", (v,))
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    assert "PASS - the copy in Turso matches your file." in text
    assert differences(path, fake) == []


def _perturb_sums(monkeypatch):
    """Make Turso's sum query answer one more than the file's, without touching a single row.

    This is what the first real run ran into on 2026-12-24: the two database engines add up decimal
    columns differently even though every value is identical.  The fake can only fake it by force.
    """
    real = FakeTurso._execute

    def wrapper(self, con, stmt):
        result = real(self, con, stmt)
        sql = stmt.get("sql", "") if isinstance(stmt, dict) else ""
        if "SUM(typeof(" in sql and result["rows"]:
            for cell in reversed(result["rows"][0]):
                if isinstance(cell, dict) and cell.get("type") == "integer":
                    cell["value"] = str(int(cell["value"]) + 1)
                    break
                if isinstance(cell, dict) and cell.get("type") == "float":
                    cell["value"] = cell["value"] + 1
                    break
        return result

    monkeypatch.setattr(FakeTurso, "_execute", wrapper)


def test_a_float_in_an_untyped_column_is_stored_as_real_even_if_the_wire_sends_text(fake, source, monkeypatch):
    """CAST(? AS REAL) pins the file's kind: hosted Turso read JSON-number floats as 15
    significant digits (2026-12-24), and an untyped column has no affinity to convert a
    text param - so the CAST does it, and the copy stays identical."""
    _corrupt(monkeypatch, "kv", lambda a: [a[0], "1.5"], which=0)  # the float arrives as the text "1.5"
    code, text = run([source], env_for(fake))
    assert code == 0, text  # CAST turns it back into the file's real 1.5: the copy is identical
    assert differences(source, fake) == []


def test_reset_drops_the_previous_copy_and_copies_everything_again(fake, source):
    """--reset: the owner keeps the same address and token, but gets a fresh copy (after a
    copy that failed its check).  Views go too, so they can be created again."""
    code, text = run([source], env_for(fake))
    assert code == 0, text
    code, text = run([source, "--reset"], env_for(fake))
    assert code == 0, text
    assert "Reset: dropped 7 table(s) and 1 view(s) of the previous copy." in text
    assert "304 rows to copy" in text  # re-read: nothing of this file is left, so it copies again
    assert "PASS - the copy in Turso matches your file." in text
    assert differences(source, fake) == []
    # the second run really sent the rows again (the fake saw copy inserts in both runs)
    assert len(insert_groups(fake)) >= 2


def test_reset_keeps_the_offline_inbox(fake, source):
    """ADR-0009: sync_inbox shares the database; --reset must never touch it.
    The owner's real sequence: copy, the check creates sync_inbox, then --reset re-copies."""
    code, text = run([source], env_for(fake))
    assert code == 0, text
    con = fake.db()
    con.execute("CREATE TABLE sync_inbox (client_uuid TEXT PRIMARY KEY, payload TEXT)")
    con.execute("INSERT INTO sync_inbox VALUES ('abc', 'keep me')")
    con.commit()
    con.close()
    code, text = run([source, "--reset"], env_for(fake))
    assert code == 0, text
    assert "Reset: dropped 7 table(s) and 1 view(s) of the previous copy. sync_inbox was kept." in text
    theirs = fake.db()
    assert theirs.execute("SELECT * FROM sync_inbox").fetchall() == [("abc", "keep me")]
    theirs.close()
    assert differences(source, fake) == []


def test_reset_refuses_a_database_that_holds_a_foreign_table(fake, source):
    """--reset cannot become a way to destroy somebody else's table: the refusal comes first."""
    con = fake.db()
    con.execute("CREATE TABLE someone_elses (id INTEGER PRIMARY KEY, note TEXT)")
    con.execute("INSERT INTO someone_elses VALUES (1, 'not mine')")
    con.commit()
    con.close()
    code, text = run([source, "--reset"], env_for(fake))
    assert code == 1 and "step 3 of 6" in text
    assert "already holds other tables: someone_elses" in text
    theirs = fake.db()
    assert table_names(theirs) == ["someone_elses"]  # nothing was dropped
    theirs.close()


def test_a_sum_difference_alone_reads_every_row_back_and_still_passes(fake, source, monkeypatch):
    """Rows are the proof; a sum is only a shortcut.  Found on real Turso on 2026-12-24."""
    _perturb_sums(monkeypatch)
    code, text = run([source], env_for(fake))
    assert code == 0, text
    assert "sum difference(s) to check row by row" in text
    assert "Reading every row back from Turso" in text
    assert "rows compared, value by value, kind by kind" in text
    assert "NOTE: every row is identical" in text and "The rows are the proof" in text
    assert "PASS - the copy in Turso matches your file." in text
    assert differences(source, fake) == []


def test_quick_refuses_to_pass_when_the_sums_differ(fake, source, monkeypatch):
    """--quick skips the rows, so with a sum difference there is no proof left to give."""
    _perturb_sums(monkeypatch)
    code, text = run([source, "--quick"], env_for(fake))
    assert code == 1 and "step 6 of 6" in text
    assert "WITHOUT --quick" in text
    assert "PASS" not in text


# What the totals cannot see - the same length, the same sums - only reading every row back can:
@pytest.mark.parametrize(
    "table, which, change, expected",
    [
        ("client", 3, lambda a: [a[0], "K" + a[1][1:]] + a[2:], 'row number 4, column "name": both are text, but they are not the same'),
        ("client", 3, lambda a: a[:3] + [math.nextafter(a[3], math.inf)] + a[4:], 'column "balance": both are a decimal number, but they are not the same'),
        ("client", 3, lambda a: a[:4] + [bytes([a[4][0] ^ 1]) + a[4][1:]], 'column "photo": both are a blob, but they are not the same'),
        ("kv", 1, lambda a: ["z", a[1]], 'column "k": both are text, but they are not the same'),
    ],
    ids=["same-length-text", "float-one-binary-digit-off", "blob-one-bit-flipped", "key-of-a-without-rowid-table"],
)
def test_a_change_the_totals_cannot_see_is_caught_by_reading_every_row_back(fake, source, monkeypatch, table, which, change, expected):
    _corrupt(monkeypatch, table, change, which=which)
    code, text = run([source], env_for(fake))
    assert code == 1, text
    assert "step 6 of 6" in text and "NOT identical" in text and f'"{table}"' in text and expected in text
    assert "Tables, indexes and totals" in text and "OK   (7 tables" in text  # the totals really were fine
    assert "do not use this database" in text and "PASS" not in text


def test_two_values_that_swapped_kinds_are_caught(fake, tmp_path, monkeypatch):
    """7 and 7.0 swap places: every count and every total stays the same, but the data is not the same data."""
    path = tmp_path / "kinds.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE m (id INTEGER PRIMARY KEY, a)")  # a column without a type keeps the kind it is given
    con.executemany("INSERT INTO m VALUES (?, ?)", [(1, 7), (2, 7.0), (3, "x")])
    con.commit()
    con.close()
    _corrupt(monkeypatch, "m", lambda a: [a[0], 7.0], which=0)  # the first row's 7 becomes 7.0 ...
    real = TursoClient.batch

    def second(self, statements, setup=()):
        statements = list(statements)
        first = statements[0] if statements else ""
        if isinstance(first, tuple) and 'INTO "m"' in first[0]:
            statements[1] = (statements[1][0], [2, 7])  # ... and the second row's 7.0 becomes 7
        return real(self, statements, setup=setup)

    monkeypatch.setattr(TursoClient, "batch", second)
    code, text = run([path], env_for(fake))
    assert code == 1 and "step 6 of 6" in text
    assert "Tables, indexes and totals" in text and "OK   (1 table, 3 rows" in text  # the totals really were identical
    assert 'column "a": your file has a whole number, Turso has text' in text  # 7 became 7.0, and a float travels as text now


def test_two_rows_that_swapped_their_contents_are_caught(fake, source, monkeypatch):
    real = TursoClient.batch
    done = {"yes": False}

    def wrapper(self, statements, setup=()):
        statements = list(statements)
        first = statements[0] if statements else ""
        if not done["yes"] and isinstance(first, tuple) and 'INTO "client"' in first[0]:
            done["yes"] = True
            (sql3, a3), (sql4, a4) = statements[3], statements[4]
            statements[3], statements[4] = (sql3, [a3[0]] + a4[1:]), (sql4, [a4[0]] + a3[1:])  # keep the ids, swap the rest
        return real(self, statements, setup=setup)

    monkeypatch.setattr(TursoClient, "batch", wrapper)
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 6 of 6" in text and "Tables, indexes and totals" in text and "OK   (7 tables" in text
    assert "NOT identical" in text and '"client", row number 4' in text


def test_the_totals_alone_notice_an_empty_blob_that_turned_into_nothing(fake, tmp_path, monkeypatch):
    path = tmp_path / "blobs.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE b (id INTEGER PRIMARY KEY, x BLOB)")
    con.executemany("INSERT INTO b VALUES (?, ?)", [(1, b""), (2, b"ab")])
    con.commit()
    con.close()
    _corrupt(monkeypatch, "b", lambda a: [a[0], None], which=0)
    code, text = run([path, "--quick"], env_for(fake))  # --quick: only the totals look
    assert code == 1 and "step 6 of 6" in text and 'column "x": blobs differs' in text


def test_quick_skips_the_row_by_row_check_and_says_so(fake, source, monkeypatch):
    _corrupt(monkeypatch, "client", lambda a: [a[0], "K" + a[1][1:]] + a[2:])  # only the row-by-row check can see this
    code, text = run([source, "--quick"], env_for(fake))
    assert code == 0, text
    assert "Reading every row back: skipped (you asked for --quick)" in text and "PASS" in text


def test_rows_are_read_back_in_pages_and_big_rows_make_pages_smaller(fake, tmp_path):
    path = tmp_path / "heavy.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE doc (id INTEGER PRIMARY KEY, body TEXT)")
    con.executemany("INSERT INTO doc VALUES (?, ?)", [(i, "z" * 120_000) for i in range(1, 7)])
    con.commit()
    con.close()
    assert run([path], env_for(fake))[0] == 0
    reads = [r for r in pipeline_requests(fake) if r.get("type") == "execute" and r["stmt"]["sql"].startswith('SELECT "id", "body" FROM "doc"')]
    assert [r["stmt"]["args"][0]["value"] for r in reads] == ["3", "3"]  # 400,000 bytes per request / ~120,000 per row = 3 rows, twice


def test_a_table_bigger_than_one_page_is_read_back_completely(fake, source):
    assert run([source], env_for(fake))[0] == 0
    reads = [r for r in pipeline_requests(fake) if r.get("type") == "execute" and r["stmt"]["sql"].startswith('SELECT "id", "name"')]
    assert len(reads) == 2  # 245 clients: a page of 200, then 45


def test_the_key_of_a_without_rowid_table_with_two_columns_puts_the_rows_in_order(fake, tmp_path):
    path = tmp_path / "pair.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE pair (a TEXT, b INTEGER, v, PRIMARY KEY (b, a)) WITHOUT ROWID")
    con.executemany("INSERT INTO pair VALUES (?,?,?)", [(chr(100 - i % 5), i // 5, i) for i in range(25)])
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    reads = [r for r in pipeline_requests(fake) if r.get("type") == "execute" and 'FROM "pair" ORDER BY' in r["stmt"]["sql"]]
    assert reads and 'ORDER BY "b", "a"' in reads[0]["stmt"]["sql"]
    assert differences(path, fake) == []


def test_read_back_notices_when_turso_has_fewer_or_more_rows_than_expected(source, tmp_path):
    con = sqlite3.connect(str(source))
    plan = turso_import.read_plan(con, str(source))
    table = next(t for t in plan.tables if t.name == "audit")  # 5 rows

    class Stub:
        def __init__(self, pages):
            self.pages = list(pages)

        def execute(self, sql, args=()):
            from blueprints.offline_sync.db import ResultSet

            return ResultSet(rows=self.pages.pop(0) if self.pages else [])

    rows = con.execute('SELECT rowid, "id", "what" FROM audit ORDER BY rowid').fetchall()
    rows = [r[1:] for r in rows]  # an INTEGER PRIMARY KEY table: the key column IS the row number
    turso_import.read_back(Stub([rows]), con, table, lambda text="": None, 100)  # exactly right: no complaint
    with pytest.raises(turso_import.Failed, match="fewer rows"):
        turso_import.read_back(Stub([rows[:3]]), con, table, lambda text="": None, 100)
    with pytest.raises(turso_import.Failed, match="fewer rows"):
        turso_import.read_back(Stub([rows[:3], []]), con, table, lambda text="": None, 100)
    with pytest.raises(turso_import.Failed, match="more rows in Turso"):
        turso_import.read_back(Stub([rows + [(99, "extra")]]), con, table, lambda text="": None, 100)


def test_a_wrong_row_number_is_caught(fake, source, monkeypatch):
    _corrupt(monkeypatch, "loose", lambda a: [a[0] + 1000] + a[1:], which=0)  # the table has no key column: only the row number is copied
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 6 of 6" in text and '"loose"' in text
    # A sum difference defers to the rows (they are the proof), and the rows name the wrong row number.
    assert 'column "rowid": both are a whole number, but they are not the same' in text


def test_a_missing_row_is_caught_by_the_count(fake, source, monkeypatch):
    real = TursoClient.batch
    done = {"yes": False}

    def wrapper(self, statements, setup=()):
        statements = list(statements)
        first = statements[0] if statements else ""
        if not done["yes"] and isinstance(first, tuple) and 'INTO "order"' in first[0]:
            done["yes"] = True
            statements = statements[1:]
        return real(self, statements, setup=setup)

    monkeypatch.setattr(TursoClient, "batch", wrapper)
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 6 of 6" in text and '"order"' in text
    # The missing row shifts every row number after it: the row-by-row check names it
    # (the totals' row count difference is only a shortcut, and defers to the rows).
    assert 'column "rowid": both are a whole number, but they are not the same' in text


def test_a_missing_index_is_caught(fake, source, monkeypatch):
    real = turso_import.create_all

    def without_indexes(client, statements, what, stats):
        return None if what == "the indexes" else real(client, statements, what, stats)

    monkeypatch.setattr(turso_import, "create_all", without_indexes)
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 6 of 6" in text and "missing in Turso" in text and "index idx_client_name" in text


def test_a_lost_id_counter_is_caught(fake, source, monkeypatch):
    real = TursoClient.execute_each

    def without_counters(self, statements):  # drop only the WRITES to the counters, not the check that reads them
        statements = list(statements)
        kept = [s for s in statements if not (not isinstance(s, str) and s[0].split()[0] in ("UPDATE", "INSERT") and "sqlite_sequence" in s[0])]
        return real(self, kept) if kept else []

    monkeypatch.setattr(TursoClient, "execute_each", without_counters)
    code, text = run([source], env_for(fake))
    assert code == 1 and "step 6 of 6" in text and "next-number counter" in text and '"client"' in text


def test_whole_numbers_too_big_to_add_up_do_not_fail_the_check(fake, tmp_path):
    path = tmp_path / "huge.db"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE h (id INTEGER PRIMARY KEY, n INTEGER)")
    con.executemany("INSERT INTO h VALUES (?, ?)", [(1, 2**62), (2, 2**62), (3, 2**62)])  # the total passes 2**63
    con.commit()
    con.close()
    code, text = run([path], env_for(fake))
    assert code == 0, text
    assert differences(path, fake) == []


# -------------------------------------------------- from the command line ----
def _script(args, source_env=None, **kwargs):
    env = {k: v for k, v in os.environ.items() if k not in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "OFFLINE_SYNC_LOCAL_DB")}
    env.update(source_env or {})
    return subprocess.run(
        [sys.executable, "tools/turso_import.py", *[str(a) for a in args]],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120, **kwargs,
    )


def test_the_script_runs_from_a_real_command_line_as_a_dry_run(source):
    result = _script([source, "--dry-run"], stdin=subprocess.DEVNULL)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[1/6] Reading your file" in result.stdout and "dry run" in result.stdout.lower()


def test_the_script_without_a_console_and_without_settings_fails_plainly(source):
    result = _script([source], stdin=subprocess.DEVNULL)  # no console: it cannot ask, so it must say so instead of hanging
    assert result.returncode == 1 and "Nothing is set up yet" in result.stdout and "FAIL - stopped at step 2 of 6" in result.stdout


def test_the_script_can_copy_when_the_settings_are_in_the_environment(fake, source):
    result = _script([source], source_env=env_for(fake), stdin=subprocess.DEVNULL)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS - the copy in Turso matches your file." in result.stdout and TOKEN not in result.stdout + result.stderr
    assert differences(source, fake) == []


# ------------------------------------------------------ small functions ----
def test_quote_doubles_inner_quotes():
    assert turso_import.quote('a"b') == '"a""b"'
    assert turso_import.quote("plain") == '"plain"'


def test_human_text():
    assert turso_import.human_bytes(500) == "500 bytes"
    assert turso_import.human_bytes(2048) == "2.0 KB"
    assert turso_import.human_bytes(25_075_712) == "23.9 MB"
    assert turso_import.human_time(5) == "5 s" and turso_import.human_time(125) == "2 min 05 s"


def test_the_check_tool_still_uses_its_own_intro_text(tmp_path):
    from tools import turso_check

    out = io.StringIO()
    turso_check._ask_for_missing({}, lambda text="": print(text, file=out), lambda prompt: "libsql://x.turso.io" if "Address" in prompt else TOKEN)
    assert "used for this check only" in out.getvalue() and "NEW, EMPTY" not in out.getvalue()
