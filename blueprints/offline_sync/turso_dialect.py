"""The ERP's SQLAlchemy dialect over our own Turso client (ADR-0009).

The app is written against Flask-SQLAlchemy; the remote database speaks
"Hrana over HTTP" through :mod:`blueprints.offline_sync.db` — plain
``requests``, one short HTTPS call at a time, no threads (the only thing that
works on PythonAnywhere's free plan).  This module is the glue:

* :class:`AmsTursoDialect` — a *SQLite* dialect, because the server is SQLite:
  every statement the ORM compiles stays exactly what SQLite understands.
* a small DBAPI layer whose connection keeps one stateful stream per
  SQLAlchemy transaction (:class:`~blueprints.offline_sync.db.Stream`):
  ``BEGIN``, the statements, ``COMMIT`` — each a short round trip on the same
  server-side connection, so rollback, ``lastrowid`` and read-your-writes
  behave like the real thing.

The switch lives in ``app/__init__.py`` (``APP_DB_BACKEND=turso``) and calls
:func:`register_dialect` before the engine is created.  The resulting URL is
``turso+ams://``: the address part carries nothing — settings come from the
environment through :func:`blueprints.offline_sync.config.load_settings`,
the same ``TURSO_DATABASE_URL`` / ``TURSO_AUTH_TOKEN`` the offline-sync
add-on uses, with the same plain-word error messages.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy.dialects.sqlite.base import SQLiteDialect

from .config import ConfigError
from .db import (
    TursoConnectionError,
    TursoError,
    TursoQueryError,
    _query_error,
    _result_set,
    _wire_statement,
    open_client,
)

# One POST holds at most this many statements — the same rule the import tool
# uses (about 100 statements / 200 KB), so a bulk insert never builds a
# request the server will refuse.
_CHUNK = 100

# Sent once per new stream, before BEGIN: the app enables foreign keys on
# every SQLite connection of its own (app/__init__.py), and a new server-side
# stream starts with the defaults again.  ONLY what the hosted server accepts:
# it refuses file-tuning statements with "SQL not allowed statement" (the
# live error of 2026-12-25 was PRAGMA busy_timeout) and waits for locks
# itself, so a busy timeout has no meaning over HTTPS.
_SETUP_STATEMENTS = (
    "PRAGMA foreign_keys = ON",
)


# ------------------------------------------------------- DBAPI exceptions ----
# SQLAlchemy maps a driver error to its own class by walking the exception's
# MRO and matching these EXACT names (sqlalchemy.exc.DBAPIError.instance), so
# the names below must never change.
class Error(Exception):
    """Base of every error this driver raises (the DBAPI contract)."""


class DatabaseError(Error):
    pass


class InterfaceError(Error):
    """The connection or cursor itself is unusable (closed, not configured)."""


class OperationalError(DatabaseError):
    """The server could not run the statement: unreachable, busy, locked."""

    disconnect = False  # set True on instances that mean "the session is gone"


class ProgrammingError(DatabaseError):
    """The statement was rejected: bad SQL, missing table, wrong types."""


class IntegrityError(DatabaseError):
    """A constraint said no: unique, foreign key, not null, check."""


def _dbapi_error(error: BaseException) -> Error:
    """Turn this driver's error into the DBAPI exception SQLAlchemy expects."""
    if isinstance(error, TursoQueryError):
        code = error.code or ""
        if code.startswith("SQLITE_CONSTRAINT"):
            cls = IntegrityError
        elif code.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
            cls = OperationalError
        else:
            cls = ProgrammingError
        return cls(str(error))
    if isinstance(error, (TursoConnectionError, ConfigError)):
        wrapped = OperationalError(str(error))
        wrapped.disconnect = True  # drop the pooled connection, reconnect fresh
        return wrapped
    return OperationalError(str(error))


def _result_of(result: dict):
    """The ResultSet inside one ``ok`` reply, or a clean driver error."""
    try:
        return _result_set(result["response"]["result"])
    except (KeyError, TypeError, ValueError):
        raise _dbapi_error(
            TursoConnectionError("The database sent a reply this driver cannot read.")
        ) from None


# --------------------------------------------------------------- the DBAPI ----
class _Connection:
    """One SQLAlchemy connection: a client plus one stream per transaction.

    SQLAlchemy calls ``begin_transaction`` (through the dialect), then the
    cursor sends statements, then ``commit`` / ``rollback``.  BEGIN travels
    with the first statement instead of in its own round trip; COMMIT and
    ROLLBACK share their POST with the stream's ``close`` — so a plain
    read-only transaction costs two HTTPS calls, not four.

    A *failed statement* keeps the stream open, like SQLite does: the app (or
    SQLAlchemy) decides whether to roll back, and a savepoint flow must still
    be able to say ``ROLLBACK TO SAVEPOINT``.  Setup failures (the PRAGMAs
    below, or BEGIN itself) drop the stream so the next attempt rebuilds it.
    """

    def __init__(self):
        # Raises ConfigError (plain words) when TURSO_* is missing or half-set;
        # at that point the message is more useful unwrapped.
        client = open_client()
        if not hasattr(client, "stream"):
            raise ConfigError(
                "APP_DB_BACKEND=turso needs the real Turso settings "
                "(TURSO_DATABASE_URL and TURSO_AUTH_TOKEN); the local test file "
                "is for the offline-sync add-on only."
            )
        self._client = client
        self._stream = None
        self._stream_fresh = False  # the next send starts a stream: send setup first
        self._txn = False  # SQLAlchemy called begin (no words sent yet)
        self._begun = False  # BEGIN has reached the server
        self._closed = False

    # -- transactions (called by the dialect) --------------------------------
    def begin_transaction(self) -> None:
        self._txn = True  # BEGIN rides along with the next statement

    def _get_stream(self):
        if self._stream is None:
            self._stream = self._client.stream()
            self._stream_fresh = True
        return self._stream

    def _forget_stream(self) -> None:
        stream, self._stream = self._stream, None
        self._stream_fresh = False
        if stream is not None:
            stream.close()  # best effort; an open transaction rolls back server-side

    # -- DBAPI ---------------------------------------------------------------
    def cursor(self) -> "Cursor":
        if self._closed:
            raise InterfaceError("This database connection is closed.")
        return Cursor(self)

    def commit(self) -> None:
        if self._closed:
            raise InterfaceError("This database connection is closed.")
        try:
            if self._stream is None:
                return
            if self._begun:
                self._stream.send(
                    [{"type": "execute", "stmt": _wire_statement("COMMIT")}], close=True
                )
            else:
                self._stream.close()  # nothing was said: just let the stream go
        except TursoError as exc:
            self._forget_stream()
            raise _dbapi_error(exc) from exc
        finally:
            self._txn = False
            self._begun = False
            self._stream = None
            self._stream_fresh = False

    def rollback(self) -> None:
        if self._closed:
            raise InterfaceError("This database connection is closed.")
        try:
            if self._stream is None:
                return
            if self._begun:
                self._stream.send(
                    [{"type": "execute", "stmt": _wire_statement("ROLLBACK")}], close=True
                )
            else:
                self._stream.close()
        except TursoError as exc:
            self._forget_stream()
            raise _dbapi_error(exc) from exc
        finally:
            self._txn = False
            self._begun = False
            self._stream = None
            self._stream_fresh = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._forget_stream()
        finally:
            self._client.close()

    # -- used by the cursor ---------------------------------------------------
    def _run(self, statements: list) -> list:
        """Send wire statements on this connection's stream; return their results.

        ``statements`` are already wired (``_wire_statement`` output).  Setup
        PRAGMAs and BEGIN are prepended when needed and their results dropped,
        so the caller sees exactly one result per statement it asked for.
        """
        if self._closed:
            raise InterfaceError("This database connection is closed.")
        stream = self._get_stream()
        wire = []
        if self._stream_fresh:
            wire.extend(_wire_statement(sql) for sql in _SETUP_STATEMENTS)
        begin_sent = False
        if self._txn and not self._begun:
            wire.append(_wire_statement("BEGIN"))
            begin_sent = True
        wire.extend(statements)
        offset = len(wire) - len(statements)
        try:
            results = stream.send([{"type": "execute", "stmt": stmt} for stmt in wire])
        except TursoError as exc:
            self._forget_stream()
            raise _dbapi_error(exc) from exc
        self._stream_fresh = False
        if begin_sent:
            # BEGIN itself can be rejected; only count it when it took.
            self._begun = results[offset - 1].get("type") == "ok"
        if self._begun and not stream.opened:
            # The server dropped an idle stream while our transaction was open:
            # the transaction is gone.  Say so loudly instead of pretending.
            self._forget_stream()
            raise _dbapi_error(
                TursoConnectionError(
                    "The database closed the session in the middle of a "
                    "transaction. Nothing was lost — try the save again."
                )
            )
        for index, item in enumerate(results):
            if item.get("type") != "ok":
                if index < offset:
                    # Setup or BEGIN failed: rebuild the stream next time.
                    self._forget_stream()
                statement_index = index - offset if index >= offset else None
                raise _dbapi_error(_query_error(item.get("error"), statement_index))
        return results[offset:]


class Cursor:
    """Runs statements on a connection's stream — one HTTPS round trip each."""

    def __init__(self, connection: _Connection):
        self.connection = connection
        self.description = None  # PEP 249: None until a statement with columns runs
        self.rowcount = -1
        self.lastrowid = None
        self.arraysize = 1
        self._rows: list = []
        self._pos = 0
        self._closed = False

    # -- helpers --------------------------------------------------------------
    @staticmethod
    def _wire(sql: str, parameters) -> dict:
        if parameters is None:
            parameters = ()
        return _wire_statement((sql, parameters))

    def _load(self, result: dict) -> None:
        result_set = _result_of(result)
        columns = result_set.columns
        self.description = (
            tuple((name, None, None, None, None, None, None) for name in columns)
            if columns
            else None
        )
        self.rowcount = -1 if columns else result_set.rows_affected
        self.lastrowid = result_set.last_insert_rowid
        self._rows = result_set.rows
        self._pos = 0

    # -- DBAPI ---------------------------------------------------------------
    def execute(self, sql: str, parameters=None):
        if self._closed:
            raise InterfaceError("This cursor is closed.")
        results = self.connection._run([self._wire(sql, parameters)])
        self._load(results[0])
        return self

    def executemany(self, sql: str, seq_of_parameters):
        if self._closed:
            raise InterfaceError("This cursor is closed.")
        rows = list(seq_of_parameters)
        if not rows:
            self.description = None
            self.rowcount = 0
            self.lastrowid = None
            self._rows, self._pos = [], 0
            return self
        total = 0
        last_insert_rowid = None
        returned_rows: list = []
        description = None
        for start in range(0, len(rows), _CHUNK):
            statements = [self._wire(sql, parameters) for parameters in rows[start : start + _CHUNK]]
            for result in self.connection._run(statements):
                result_set = _result_of(result)
                total += result_set.rows_affected
                if result_set.last_insert_rowid is not None:
                    last_insert_rowid = result_set.last_insert_rowid
                if description is None and result_set.columns:
                    description = tuple(
                        (name, None, None, None, None, None, None) for name in result_set.columns
                    )
                    returned_rows = list(result_set.rows)
                elif description is not None:
                    returned_rows.extend(result_set.rows)
        # An INSERT ... RETURNING batch hands its rows back here; SQLAlchemy
        # reads them from the cursor right after executemany.
        self.description = description
        self.rowcount = total
        self.lastrowid = last_insert_rowid
        self._rows = returned_rows
        self._pos = 0
        return self

    def fetchone(self):
        if self._closed:
            raise InterfaceError("This cursor is closed.")
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: Optional[int] = None):
        if self._closed:
            raise InterfaceError("This cursor is closed.")
        if size is None:
            size = self.arraysize
        chunk = self._rows[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk

    def fetchall(self):
        if self._closed:
            raise InterfaceError("This cursor is closed.")
        chunk = self._rows[self._pos :]
        self._pos = len(self._rows)
        return chunk

    def nextset(self):
        return None  # one statement per round trip: there is never a second set

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row

    def close(self) -> None:
        self._closed = True
        self._rows = []
        self._pos = 0


class _DBAPI:
    """The bits SQLAlchemy expects from a DBAPI module (PEP 249)."""

    paramstyle = "qmark"  # the wire binds a list of values to `?` placeholders
    version = "1.0"

    # What the server runs: libSQL embeds a current SQLite.  These two values
    # only answer SQLAlchemy's capability checks (RETURNING needs >= 3.35).
    sqlite_version = "3.45.0"
    sqlite_version_info = (3, 45, 0)

    Error = Error
    DatabaseError = DatabaseError
    InterfaceError = InterfaceError
    OperationalError = OperationalError
    ProgrammingError = ProgrammingError
    IntegrityError = IntegrityError

    @staticmethod
    def connect(**_kwargs):
        # Engine connect_args are ignored on purpose: the settings live in the
        # environment (TURSO_*), never in a URL or a config file.
        return _Connection()


# --------------------------------------------------------------- the dialect ----
class AmsTursoDialect(SQLiteDialect):
    """SQLite SQL over our HTTPS transport — the ORM's view of Turso."""

    driver = "ams"
    # The URL's backend is "turso", and the app's SQLite-only paths (the
    # connect listener, presence, activity, wipe, ...) check dialect.name
    # before sending file-tuning PRAGMAs or opening the file.  Inherited
    # "sqlite" made the listener run busy_timeout against the server, which
    # refuses it — the live error of 2026-12-25.
    name = "turso"
    # SQLAlchemy looks this flag up on the class itself (not inherited): True
    # enables its compiled-statement cache, same as the sqlite dialect.
    supports_statement_cache = True

    @classmethod
    def import_dbapi(cls):
        return _DBAPI()

    def create_connect_args(self, url):
        return ([], {})  # everything comes from TURSO_* in the environment

    def do_begin(self, dbapi_connection):
        # No round trip here: BEGIN rides along with the first statement.
        dbapi_connection.begin_transaction()

    def get_isolation_level(self, dbapi_connection):
        return "SERIALIZABLE"  # SQLite's only real level

    def get_isolation_level_values(self, dbapi_connection):
        return ["SERIALIZABLE"]

    def set_isolation_level(self, dbapi_connection, level):
        pass  # there is nothing to switch on the server

    def is_disconnect(self, e, connection, cursor):
        return isinstance(e, OperationalError) and bool(getattr(e, "disconnect", False))


def register_dialect() -> None:
    """Make the URL ``turso+ams://`` resolve to :class:`AmsTursoDialect`.

    Idempotent; called from ``app/__init__.py`` before the engine is created
    and from the tests.
    """
    from sqlalchemy.dialects import registry

    registry.register("turso.ams", __name__, "AmsTursoDialect")
