"""M1: APP_DB_BACKEND — the ORM talks to Turso (the switch from ADR-0009).

Two layers are checked against a fake Turso server over real HTTP, exactly as
on PythonAnywhere:

* the dialect alone (a bare engine): transactions span several POSTs on one
  baton, rollback really undoes, a transaction sees its own uncommitted rows,
  constraints raise SQLAlchemy's own IntegrityError, bulk inserts chunk into
  small requests, savepoints work, and foreign keys are on for every stream;
* the whole app booted with APP_DB_BACKEND=turso: the schema bootstrap, the
  default admin and BOTH database binds (business + tracking) land in the one
  fake database — the one-database promise of ADR-0009 — while the default
  (no APP_DB_BACKEND) still uses the SQLite file exactly as before.
"""
import pytest
from werkzeug.security import generate_password_hash

from offline_sync_fake_turso import FakeTurso

TOKEN = "dialect-test-token-0123456789"
ENV_NAMES = (
    "APP_DB_BACKEND",
    "TURSO_DATABASE_URL",
    "TURSO_AUTH_TOKEN",
    "OFFLINE_SYNC_LOCAL_DB",
    "OFFLINE_SYNC_HTTP_TIMEOUT",
)


# ------------------------------------------------------------- fixtures ----
@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A fake Turso, with the environment pointing the driver at it."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")  # a proxy on the developer's machine must not catch the fake
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        monkeypatch.setenv("TURSO_DATABASE_URL", server.url)
        monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)
        yield server


@pytest.fixture
def engine(fake):
    from blueprints.offline_sync.turso_dialect import register_dialect
    from sqlalchemy import create_engine

    register_dialect()
    eng = create_engine("turso+ams://")
    yield eng
    eng.dispose()


def _app_env(monkeypatch, tmp_path, turso=False, fake_server=None):
    """The environment every create_app test shares (same as the API tests)."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "erp.db"))
    monkeypatch.setenv("AMS_SCHEMA_VERSION", "v44")
    monkeypatch.setenv("DB_HEALTH_SNAPSHOT_PATH", str(tmp_path / "health.json"))
    monkeypatch.setenv("SECRET_KEY", "turso-dialect-tests")
    monkeypatch.setenv("DEFAULT_ADMIN_USER", "TursoAdmin")
    monkeypatch.setenv("DEFAULT_ADMIN_PASSWORD", "turso-admin-pass-1")
    if turso:
        monkeypatch.setenv("APP_DB_BACKEND", "turso")
        monkeypatch.setenv("TURSO_DATABASE_URL", fake_server.url)
        monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)


def _make_app(tmp_path, monkeypatch, **kwargs):
    from app import create_app

    return create_app(
        {
            "TESTING": True,
            "INSTANCE_PATH": tmp_path / "instance",
            "ENABLE_BACKGROUND_WORKERS": False,
            "DAILY_BACKUP_SCHEDULER": False,
            "SESSION_COOKIE_SECURE": False,
        }
    )


# ------------------------------------------- the dialect on its own ----
def test_insert_select_commit_roundtrip(engine):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(
            text(
                "CREATE TABLE probe ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " label TEXT UNIQUE,"
                " amount REAL)"
            )
        )
        con.commit()
        con.execute(text("INSERT INTO probe (label, amount) VALUES (:l, :a)"), {"l": "a", "a": 12.5})
        con.commit()
        row = con.execute(text("SELECT label, amount FROM probe")).fetchone()
    assert row[0] == "a"
    assert isinstance(row[1], float) and row[1] == 12.5


def test_rollback_undoes_everything(engine):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, label TEXT)"))
        con.execute(text("INSERT INTO probe (id, label) VALUES (1, 'first')"))
        con.commit()

        con.execute(text("UPDATE probe SET label = 'changed' WHERE id = 1"))
        con.rollback()
        assert con.execute(text("SELECT label FROM probe WHERE id = 1")).fetchone()[0] == "first"

        con.execute(text("INSERT INTO probe (id, label) VALUES (2, 'never')"))
        con.rollback()
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 1


def test_a_transaction_sees_its_own_uncommitted_rows(engine):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, label TEXT)"))
        con.commit()
        con.execute(text("INSERT INTO probe (id, label) VALUES (1, 'here')"))
        # No commit yet — the same transaction must still see the row.
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 1
        con.rollback()
        # After rollback it is gone for good.
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 0


def test_unique_violation_is_sqlalchemy_integrity_error(engine):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, label TEXT UNIQUE)"))
        con.execute(text("INSERT INTO probe (id, label) VALUES (1, 'dup')"))
        con.commit()
        with pytest.raises(IntegrityError):
            con.execute(text("INSERT INTO probe (id, label) VALUES (2, 'dup')"))
            con.commit()
        con.rollback()
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 1


def test_bulk_insert_chunks_but_commits_as_one(engine):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, amount REAL)"))
        con.commit()
        con.execute(
            text("INSERT INTO probe (label, amount) VALUES (:l, :a)"),
            [{"l": f"row-{i}", "a": i * 1.5} for i in range(250)],  # 3 chunks of <= 100
        )
        con.rollback()  # one transaction: all 250 or none
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 0

        con.execute(
            text("INSERT INTO probe (label, amount) VALUES (:l, :a)"),
            [{"l": f"row-{i}", "a": i * 1.5} for i in range(250)],
        )
        con.commit()
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 250


def test_one_transaction_spans_posts_on_one_baton(engine, fake):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, label TEXT)"))
        con.commit()
        con.execute(text("INSERT INTO probe (label) VALUES ('x')"))
        con.commit()

    bodies = [entry["json"] for entry in fake.requests_seen]
    assert bodies, "the fake saw nothing"
    assert all("baton" in body for body in bodies), "every ORM POST must be in stream mode"
    assert bodies[0]["baton"] is None, "the first POST opens the stream"
    batons = [body["baton"] for body in bodies if body["baton"]]
    assert batons, "later POSTs must carry the baton"
    assert len(set(batons)) == len(batons), "the baton must rotate, never repeat"
    # BEGIN travels with the first statement of each transaction, COMMIT ends it:
    # one CREATE + one INSERT with their commits is at least four POSTs.
    assert len(bodies) >= 4


def test_foreign_keys_are_on_for_every_new_stream(engine):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with engine.connect() as con:
        con.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
        con.execute(text("CREATE TABLE child (id INTEGER PRIMARY KEY, pid INTEGER REFERENCES parent(id))"))
        con.commit()
        with pytest.raises(IntegrityError):
            con.execute(text("INSERT INTO child (id, pid) VALUES (1, 999)"))
            con.commit()
        con.rollback()
        assert con.execute(text("SELECT count(*) FROM child")).scalar() == 0


def test_savepoints_survive_on_the_same_stream(engine):
    from sqlalchemy import text

    with engine.connect() as con:
        con.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, label TEXT UNIQUE)"))
        con.execute(text("INSERT INTO probe (id, label) VALUES (1, 'kept')"))
        con.commit()
        with con.begin_nested():
            con.execute(text("INSERT INTO probe (id, label) VALUES (2, 'nested')"))
        # The savepoint released: the outer transaction keeps the row.
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 2
        try:
            with con.begin_nested():
                con.execute(text("INSERT INTO probe (id, label) VALUES (3, 'nested-then-dropped')"))
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        # Rolled back to the savepoint: only the first two rows remain.
        assert con.execute(text("SELECT count(*) FROM probe")).scalar() == 2
        con.rollback()


def test_missing_settings_fail_with_plain_words(fake, monkeypatch):
    from blueprints.offline_sync.config import ConfigError
    from sqlalchemy import create_engine, text

    monkeypatch.delenv("TURSO_DATABASE_URL")
    monkeypatch.delenv("TURSO_AUTH_TOKEN")
    from blueprints.offline_sync.turso_dialect import register_dialect

    register_dialect()
    eng = create_engine("turso+ams://")
    try:
        with pytest.raises(ConfigError, match="TURSO_DATABASE_URL"):
            with eng.connect() as con:
                con.execute(text("SELECT 1"))
    finally:
        eng.dispose()


# ------------------------------------------- the whole app, both worlds ----
def test_default_backend_is_still_the_sqlite_file(tmp_path, monkeypatch):
    from sqlalchemy import text

    _app_env(monkeypatch, tmp_path, turso=False)
    flask_app = _make_app(tmp_path, monkeypatch)
    assert not flask_app.config.get("AMS_BOOTSTRAP_ERROR")
    assert flask_app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:///")
    assert flask_app.config["SQLALCHEMY_BINDS"]["tracking"].startswith("sqlite:///")

    from models import db

    with flask_app.app_context():
        dialect_module = type(db.engines[None].dialect).__module__
        assert "pysqlite" in dialect_module, "the default must keep the plain SQLite driver"
        # The default admin exists in the local file, as always.
        username = db.session.execute(text("SELECT username FROM user")).scalar()
        assert username == "TursoAdmin"


def test_turso_backend_boots_the_whole_app_into_the_fake(tmp_path, monkeypatch):
    from sqlalchemy import text

    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        _app_env(monkeypatch, tmp_path, turso=True, fake_server=server)
        flask_app = _make_app(tmp_path, monkeypatch)

        # The bootstrap itself ran through the dialect: schema, admin, all of it.
        assert not flask_app.config.get("AMS_BOOTSTRAP_ERROR"), flask_app.config.get("AMS_BOOTSTRAP_ERROR")
        assert flask_app.config["SQLALCHEMY_DATABASE_URI"] == "turso+ams://"
        assert flask_app.config["SQLALCHEMY_BINDS"]["tracking"] == "turso+ams://"

        from models import User, db

        with flask_app.app_context():
            # Both engines are the dialect (one database behind them, ADR-0009).
            assert type(db.engines[None].dialect).__name__ == "AmsTursoDialect"
            assert type(db.engines["tracking"].dialect).__name__ == "AmsTursoDialect"
            # The dialect says "turso", so the app's SQLite-only paths (the
            # connect listener, presence, activity, wipe, ...) stay out of the
            # way instead of sending file-tuning PRAGMAs at the server.
            assert db.engines[None].dialect.name == "turso"
            assert not getattr(db.engines[None], "_ams_fk_listener", False)
            assert not getattr(db.engines["tracking"], "_ams_fk_listener", False)
            # The ORM reads what the bootstrap wrote into the fake...
            admin = db.session.execute(
                text("SELECT username FROM user WHERE username = 'TursoAdmin'")
            ).scalar()
            assert admin == "TursoAdmin"
            # ...and a new ORM row lands in the fake's file directly.
            db.session.add(
                User(
                    username="TursoWriter",
                    password_hash=generate_password_hash("writer-pass-1"),
                    role="user",
                    status="active",
                    access_mode="read_write",
                )
            )
            db.session.commit()

        direct = server.db()
        try:
            writer = direct.execute("SELECT username FROM user WHERE username = 'TursoWriter'").fetchone()
            assert writer is not None, "the ORM row must be in the Turso file"
            # The tracking bind shares the same one database: its tables are there too.
            tracking_table = direct.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'payment_promise'"
            ).fetchone()
            assert tracking_table is not None, "the tracking bind must point at the same database"
        finally:
            direct.close()


def test_turso_backend_without_settings_reports_what_to_set(tmp_path, monkeypatch):
    _app_env(monkeypatch, tmp_path, turso=False)
    monkeypatch.setenv("APP_DB_BACKEND", "turso")  # TURSO_* deliberately absent
    flask_app = _make_app(tmp_path, monkeypatch)
    error = flask_app.config.get("AMS_BOOTSTRAP_ERROR") or ""
    assert "TURSO_DATABASE_URL" in error, error


def test_unknown_backend_value_fails_loudly(tmp_path, monkeypatch):
    _app_env(monkeypatch, tmp_path, turso=False)
    monkeypatch.setenv("APP_DB_BACKEND", "postgres")
    with pytest.raises(RuntimeError, match="APP_DB_BACKEND"):
        _make_app(tmp_path, monkeypatch)


def test_a_connection_taken_again_works_after_the_server_closes_an_idle_stream(tmp_path, monkeypatch):
    """The engine must never hold a stream open across a quiet gap.

    The real server closes an idle stream after seconds (HTTP v2 spec).  A
    pooled connection would hand the next request that dead baton — boot
    works, the login a minute later fails with "the database could not be
    read".  NullPool closes the stream on release, so every checkout opens
    a fresh one.
    """
    import time

    from sqlalchemy import text

    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    with FakeTurso(tmp_path / "turso.db", token=TOKEN) as server:
        _app_env(monkeypatch, tmp_path, turso=True, fake_server=server)
        flask_app = _make_app(tmp_path, monkeypatch)
        server.stream_idle_timeout = 0.4  # copy the real server's short idle window

        from models import db

        with flask_app.app_context():
            engine = db.engines[None]
            assert type(engine.pool).__name__ == "NullPool", "turso mode must not pool streams"
            with engine.connect() as first:
                assert first.execute(text("SELECT count(*) FROM user")).scalar() is not None
            time.sleep(0.6)  # longer than the idle window
            with engine.connect() as second:
                assert second.execute(text("SELECT count(*) FROM user")).scalar() is not None


def test_a_file_only_pragma_is_refused_with_the_servers_own_words(engine):
    """The hosted server refuses file-tuning statements; the fake now does too.

    2026-12-25: ``PRAGMA busy_timeout`` in the stream setup made every first
    query against production fail with "SQL not allowed statement" — the app
    showed "the database could not be read" on login.
    """
    import pytest
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError) as caught:
        with engine.connect() as con:
            con.exec_driver_sql("PRAGMA busy_timeout = 15000")
    assert "not allowed" in str(caught.value)
