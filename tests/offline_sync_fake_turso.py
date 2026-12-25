"""A tiny stand-in for a Turso database, for the offline-sync tests.

It speaks "Hrana over HTTP" (``POST /v2/pipeline``) on a random port of this
machine and keeps its data in a temporary SQLite file, so the real HTTP client
in ``blueprints/offline_sync/db.py`` can be tested end to end with no internet
and no Turso account.

It is written from the protocol description (libsql docs/HTTP_V2_SPEC.md and
HRANA_3_SPEC.md), NOT from the client code, and it is strict: a malformed
request gets HTTP 400, so a client mistake shows up as a failing test.

    Test knobs:
    fake.requests_seen      every POST received (path, headers, parsed JSON)
    fake.queue_response()   answer the next POST with a canned status/body
    fake.delay              seconds to wait before answering (timeout tests)
    enforce_foreign_keys    True = every new connection starts with ``PRAGMA foreign_keys = ON``.
                            The hosted Turso may do exactly that (reports say it does; the libSQL docs
                            say "off"), so the tools are tested in BOTH worlds.

    Two protocol dialects share this server, told apart by the request body:
    no ``baton`` key   = the stateless client (tools, offline queue): one
                         connection per POST, every pipeline must end with close.
    ``baton`` key      = the stateful stream (the ORM driver): the baton ties
                         POSTs to ONE server-side connection, so BEGIN and
                         COMMIT can be in different POSTs — exactly what the
                         HTTP v2 spec describes.  Unknown/expired batons get
                         HTTP 400, like the real server.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# What the hosted server refuses before the SQL ever reaches SQLite — it
# answers "SQL not allowed statement: ..." (documented in the libSQL
# community 2025-2026; seen live against production 2026-12-25 with
# PRAGMA busy_timeout).  The fake copies that rule so a file-only pragma
# fails the tests the same way it fails the site.
_SERVER_REFUSES = re.compile(
    r"^\s*(?:"
    r"PRAGMA\s+(?:busy_timeout|journal_mode|synchronous|cache_size|temp_store|query_only|ignore_check_constraints|wal_checkpoint|optimize)\b"
    r"|PRAGMA\s+user_version\s*="
    r"|(?:VACUUM|ANALYZE|ATTACH)\b"
    r")",
    re.IGNORECASE,
)


class BadRequest(Exception):
    """The client sent something the protocol does not allow."""


class SqlFailure(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.message, self.code = message, code


# ------------------------------------------------------------- values ----
def _decode_value(value):
    if not isinstance(value, dict):
        raise BadRequest("a value must be an object with a type")
    kind = value.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        if not isinstance(value.get("value"), str):
            raise BadRequest("integer value must be a string")
        return int(value["value"])
    if kind == "float":
        number = value.get("value")
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise BadRequest("float value must be a number")
        # Hosted Turso kept only 15 significant digits of a JSON-number float (found on
        # the first real copy, 2026-12-24: 22692.600000000002 was stored as 22692.6).
        # The fake models that, so a client that sends floats as JSON numbers fails.
        return float(f"{float(number):.15g}")
    if kind == "text":
        if not isinstance(value.get("value"), str):
            raise BadRequest("text value must be a string")
        return value["value"]
    if kind == "blob":
        data = value.get("base64")
        if not isinstance(data, str):
            raise BadRequest("blob needs a base64 string")
        return base64.b64decode(data + "=" * (-len(data) % 4))
    raise BadRequest(f"unknown value type {kind!r}")


def _encode_value(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode().rstrip("=")}
    raise AssertionError(f"cannot encode {type(value)}")


# --------------------------------------------------------- the server ----
class FakeTurso:
    def __init__(self, db_path, token="test-token", enforce_foreign_keys=False):
        self.db_path = str(db_path)
        self.token = token
        self.enforce_foreign_keys = enforce_foreign_keys
        self.requests_seen = []
        self.delay = 0.0
        self._canned = []
        self._httpd = None
        self._thread = None
        self.port = None
        self._streams = {}  # baton -> sqlite3 connection (stateful mode)
        self._streams_lock = threading.Lock()
        # The real server closes a stream after a short idle window (HTTP v2
        # spec: seconds, not minutes).  None = never expire (the default, so
        # ordinary tests stay deterministic); a test that wants to copy the
        # real server sets this to a small number of seconds.
        self.stream_idle_timeout = None
        self._stream_last_used = {}  # id(connection) -> monotonic time

    # -- lifecycle ----------------------------------------------------------
    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # keep test output quiet
                pass

            def _send(self, status, body: bytes, content_type="application/json", headers=None):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/v2":
                    self._send(200, b"{}")
                else:
                    self._send(404, b'{"error":"not found"}')

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen = {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "json": None}
                try:
                    seen["json"] = json.loads(raw)
                except ValueError:
                    pass
                outer.requests_seen.append(seen)
                if outer.delay:
                    time.sleep(outer.delay)
                if outer._canned:
                    status, body, content_type, headers = outer._canned.pop(0)
                    return self._send(status, body, content_type, headers)
                if self.path != "/v2/pipeline":
                    return self._send(404, b'{"error":"not found"}')
                if seen["headers"].get("authorization") != f"Bearer {outer.token}":
                    return self._send(401, b'{"error":"Unauthorized: `The JWT is invalid`"}')
                try:
                    reply = outer._run_pipeline(seen["json"])
                except BadRequest as exc:
                    return self._send(400, json.dumps({"message": str(exc), "code": "BAD_REQUEST"}).encode())
                self._send(200, json.dumps(reply).encode())

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=lambda: self._httpd.serve_forever(poll_interval=0.02), daemon=True)
        self._thread.start()
        return self

    def stop(self):
        with self._streams_lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for con in streams:  # never leave an open handle on the temp file
            try:
                con.close()
            except Exception:
                pass
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._thread.join(5)
            self._httpd = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc_info):
        self.stop()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def queue_response(self, status, body=b"", content_type="application/json", headers=None):
        """Answer the next POST with this instead of running it (simulates a proxy/gateway)."""
        if isinstance(body, str):
            body = body.encode()
        self._canned.append((status, body, content_type, headers))

    def db(self):
        """A direct connection to the data, for assertions."""
        return sqlite3.connect(self.db_path)

    # -- protocol -----------------------------------------------------------
    def _new_connection(self):
        con = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)  # one connection = one stream
        if self.enforce_foreign_keys:
            con.execute("PRAGMA foreign_keys = ON")
        return con

    @staticmethod
    def _new_baton():
        # The spec: baton values must be unpredictable and different every time.
        return secrets.token_urlsafe(24)

    def _drop_stream_locked(self, con):
        """Remove every baton that points at ``con`` (caller holds the lock)."""
        for key, value in list(self._streams.items()):
            if value is con:
                del self._streams[key]
        self._stream_last_used.pop(id(con), None)

    def _run_requests(self, con, requests):
        """Run the pipeline's requests in order; return (results, saw_close)."""
        results = []
        saw_close = False
        for request in requests:
            kind = request.get("type")
            try:
                if kind == "execute":
                    response = {"type": "execute", "result": self._execute(con, request.get("stmt"))}
                elif kind == "batch":
                    response = {"type": "batch", "result": self._batch(con, request.get("batch"))}
                elif kind == "close":
                    response = {"type": "close"}
                    saw_close = True
                else:
                    raise BadRequest(f"unsupported request type {kind!r}")
                results.append({"type": "ok", "response": response})
            except SqlFailure as failure:
                results.append({"type": "error", "error": {"message": failure.message, "code": failure.code}})
        return results, saw_close

    def _run_pipeline(self, body):
        if not isinstance(body, dict) or not isinstance(body.get("requests"), list):
            raise BadRequest("body must be an object with a 'requests' list")
        requests = body["requests"]
        if not requests:
            raise BadRequest("the 'requests' list is empty")

        if "baton" not in body:
            # Stateless mode (the tools, the offline queue): one connection per
            # POST, nothing stays open — every pipeline must end with close.
            if requests[-1].get("type") != "close":
                raise BadRequest("this test server requires every pipeline to end with 'close'")
            con = self._new_connection()
            try:
                results, _saw_close = self._run_requests(con, requests)
                return {"baton": None, "base_url": None, "results": results}
            finally:
                con.close()  # an open transaction is rolled back, like a closed stream

        # Stateful mode (the ORM driver): the baton ties POSTs to ONE
        # connection, so BEGIN and COMMIT may arrive in different POSTs.
        baton = body["baton"]
        if baton is None:
            con = self._new_connection()
        else:
            with self._streams_lock:
                con = self._streams.get(baton)
                if con is not None and self.stream_idle_timeout is not None:
                    last = self._stream_last_used.get(id(con))
                    if last is not None and (time.monotonic() - last) > self.stream_idle_timeout:
                        # The real server's idle window: the stream is gone.
                        self._drop_stream_locked(con)
                        con.close()
                        con = None
            if con is None:
                # The spec says an HTTP error kills the stream: 400, and the
                # client must start over with baton null.
                raise BadRequest("unknown or expired baton (the stream is gone)")
        try:
            results, saw_close = self._run_requests(con, requests)
        except BadRequest:
            with self._streams_lock:
                self._drop_stream_locked(con)
            con.close()
            raise
        with self._streams_lock:
            self._drop_stream_locked(con)  # rotate: never hand out the same baton twice
            token = None if saw_close else self._new_baton()
            if token:
                self._streams[token] = con
                self._stream_last_used[id(con)] = time.monotonic()
        if saw_close:
            con.close()  # close rolls back anything still open, like a real stream
        return {"baton": token, "base_url": None, "results": results}

    def _execute(self, con, stmt):
        if not isinstance(stmt, dict) or not isinstance(stmt.get("sql"), str):
            raise BadRequest("stmt needs an 'sql' string")
        if _SERVER_REFUSES.search(stmt["sql"]):
            raise SqlFailure(f"SQL not allowed statement: {stmt['sql']}", "SQL_PARSE_ERROR")
        if "args" in stmt and "named_args" in stmt:
            raise BadRequest("use args or named_args, not both")
        if "args" in stmt:
            if not isinstance(stmt["args"], list):
                raise BadRequest("args must be a list")
            params = [_decode_value(v) for v in stmt["args"]]
        elif "named_args" in stmt:
            params = {}
            for item in stmt["named_args"]:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    raise BadRequest("named_args items need a 'name'")
                params[item["name"].lstrip(":@$")] = _decode_value(item.get("value"))
        else:
            params = []
        try:
            cursor = con.execute(stmt["sql"], params)
            rows = cursor.fetchall()
        except sqlite3.Error as exc:
            raise SqlFailure(f"SQLite error: {exc}", getattr(exc, "sqlite_errorname", "SQLITE_ERROR")) from None
        return {
            "cols": [{"name": d[0], "decltype": None} for d in (cursor.description or ())],
            "rows": [[_encode_value(v) for v in row] for row in rows],
            "affected_row_count": max(cursor.rowcount, 0),
            "last_insert_rowid": None if cursor.lastrowid is None else str(cursor.lastrowid),
            "rows_read": 0,
            "rows_written": 0,
            "query_duration_ms": 0.0,
        }

    def _batch(self, con, batch):
        if not isinstance(batch, dict) or not isinstance(batch.get("steps"), list):
            raise BadRequest("batch needs a 'steps' list")
        results, errors = [], []

        def holds(cond, current):
            kind = cond.get("type")
            if kind in ("ok", "error"):
                step = cond.get("step")
                if not isinstance(step, int) or not 0 <= step < current:
                    raise BadRequest("a condition may only refer to an EARLIER step")
                return (results[step] is not None) if kind == "ok" else (errors[step] is not None)
            if kind == "not":
                return not holds(cond["cond"], current)
            if kind == "and":
                return all(holds(c, current) for c in cond["conds"])
            if kind == "or":
                return any(holds(c, current) for c in cond["conds"])
            if kind == "is_autocommit":
                return not con.in_transaction
            raise BadRequest(f"unknown condition {kind!r}")

        for index, step in enumerate(batch["steps"]):
            condition = step.get("condition")
            if condition is not None and not holds(condition, index):
                results.append(None)
                errors.append(None)  # skipped: neither a result nor an error
                continue
            try:
                results.append(self._execute(con, step.get("stmt")))
                errors.append(None)
            except SqlFailure as failure:
                results.append(None)
                errors.append({"message": failure.message, "code": failure.code})
        return {"step_results": results, "step_errors": errors}
