"""A stand-in for Turso that uses a plain SQLite file.

For automatic tests and laptop development ONLY (it is only ever chosen when
OFFLINE_SYNC_LOCAL_DB is set, see config.py).  It offers the same methods and
the same results/errors as ``TursoClient`` in db.py, so the code above it can
not tell the difference.
"""
from __future__ import annotations

import sqlite3
from typing import List, Mapping

from .db import Outcome, ResultSet, TursoError, TursoQueryError, normalize_statement, to_wire


class LocalClient:
    def __init__(self, path):
        self.path = str(path)
        # isolation_level=None = autocommit, like Turso: every statement is its own
        # transaction unless we start one ourselves (see batch).
        self._con = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        self._closed = False

    # -- same public API as TursoClient -------------------------------------
    def execute(self, sql: str, args=()) -> ResultSet:
        self._check_open()
        return self._run((sql, args), None)

    def execute_each(self, statements) -> List[Outcome]:
        self._check_open()
        outcomes = []
        for index, statement in enumerate(statements):
            try:
                outcomes.append(Outcome(result=self._run(statement, index)))
            except TursoQueryError as error:
                outcomes.append(Outcome(error=error))
        return outcomes

    def batch(self, statements, setup=()) -> List[ResultSet]:
        self._check_open()
        statements = list(statements)
        if not statements:
            return []
        for statement in setup:  # outside the transaction, like TursoClient.batch
            self._run(statement, None)
        self._con.execute("BEGIN IMMEDIATE")
        try:
            results = [self._run(statement, index) for index, statement in enumerate(statements)]
            self._con.execute("COMMIT")
            return results
        except BaseException:
            try:
                self._con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._con.close()
        except sqlite3.Error:
            pass

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def __repr__(self) -> str:
        return f"LocalClient(path={self.path!r})"

    # -- internals ----------------------------------------------------------
    def _check_open(self) -> None:
        if self._closed:
            raise TursoError("This database connection is already closed.")

    def _run(self, statement, index) -> ResultSet:
        sql, args = normalize_statement(statement)
        params = {str(k): v for k, v in args.items()} if isinstance(args, Mapping) else tuple(args)
        for value in params.values() if isinstance(params, dict) else params:
            to_wire(value)  # refuse exactly what the real client refuses (Decimal, datetime, ...)
        try:
            cursor = self._con.execute(sql, params)
            rows = cursor.fetchall()
        except sqlite3.Error as exc:
            raise TursoQueryError(str(exc), getattr(exc, "sqlite_errorname", None), index) from None
        return ResultSet(
            columns=tuple(column[0] for column in (cursor.description or ())),
            rows=[tuple(row) for row in rows],
            rows_affected=max(cursor.rowcount, 0),
            last_insert_rowid=cursor.lastrowid,
        )
