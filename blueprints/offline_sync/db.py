"""Talk to Turso over plain https.  No background threads, no extra driver.

Turso (libSQL) speaks "Hrana over HTTP": you POST JSON to ``<database url>/v2/pipeline``
and get JSON back.  That is all this file does, using the ``requests`` package::

    client = open_client()                    # reads the environment (config.py)
    client.execute("SELECT ?", [1])           # one statement
    client.batch([sql_a, (sql_b, args)])      # several, ALL-or-NOTHING (one transaction)
    client.execute_each([...])                # several, each on its own, one round trip
    client.close()                            # always (or use ``with``)

Why this suits a PythonAnywhere free web app (one worker, no background threads):
every call is one short, finished HTTPS request.  The server-side "stream" is
closed in that same request, so nothing is left open between requests, and
nothing in here ever starts a thread.

A client belongs to ONE request (one thread).  In Flask use ``get_client()``:
it makes one client per request and ``close_client`` (registered as a teardown
hook) always closes it, even when the view crashes.

Statements are written as ``"SQL"`` or ``("SQL", args)``.  ``args`` is a list
for ``?`` placeholders, or a dict for ``:name`` placeholders.  Values may be
None, bool, int, float, str or bytes.  Anything else (Decimal, datetime ...)
is refused on purpose: store money as whole paisa and times as UTC text.
"""
from __future__ import annotations

import base64
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional
from urllib.parse import urlsplit

from .config import ConfigError, Settings, load_settings

log = logging.getLogger("offline_sync.db")

PIPELINE_PATH = "/v2/pipeline"
USER_AGENT = "ams-offline-sync/0.1"
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1


# ---------------------------------------------------------------- errors ----
class TursoError(Exception):
    """Base class: anything that went wrong while talking to the database."""


class TursoConnectionError(TursoError):
    """Could not reach Turso, or it answered with something unusable."""


class TursoAuthError(TursoConnectionError):
    """Turso was reached, but it refused the token."""


class TursoQueryError(TursoError):
    """The database understood the request but rejected a statement."""

    def __init__(self, message: str, code: Optional[str] = None, statement_index: Optional[int] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.statement_index = statement_index  # which statement of a batch (0-based)


# --------------------------------------------------------------- results ----
@dataclass(frozen=True)
class ResultSet:
    columns: tuple = ()
    rows: List[tuple] = field(default_factory=list)
    rows_affected: int = 0  # INSERT/UPDATE/DELETE: how many rows changed
    last_insert_rowid: Optional[int] = None

    def first(self) -> Optional[tuple]:
        return self.rows[0] if self.rows else None

    def scalar(self) -> Any:
        """The first column of the first row, or None."""
        row = self.first()
        return row[0] if row else None

    def as_dicts(self) -> List[dict]:
        return [dict(zip(self.columns, row)) for row in self.rows]


@dataclass(frozen=True)
class Outcome:
    """What happened to one statement of ``execute_each``: a result OR an error."""

    result: Optional[ResultSet] = None
    error: Optional[TursoQueryError] = None

    @property
    def ok(self) -> bool:
        return self.error is None


# ------------------------------------------------- values and statements ----
def to_wire(value: Any) -> dict:
    """A Python value -> the typed JSON value Turso expects."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):  # must come before int: True is an int in Python
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        if not _INT64_MIN <= value <= _INT64_MAX:
            raise ValueError("That whole number is too large for the database (64-bit limit).")
        return {"type": "integer", "value": str(value)}  # sent as text so no digit is lost
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("NaN and infinity cannot be stored.")
        # Sent as text: hosted Turso read a JSON-number float as only 15 significant
        # digits (first real copy, 2026-12-24: 22692.600000000002 was stored as 22692.6).
        # repr() is the shortest text that reads back as the same double, and the
        # column's affinity converts it exactly like a native bind would.
        return {"type": "text", "value": repr(value)}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii").rstrip("=")}
    raise TypeError(
        f"Cannot send a {type(value).__name__} to the database. "
        "Convert it to text, a whole number, a decimal number, bytes or None first."
    )


def from_wire(value: dict) -> Any:
    """A typed JSON value from Turso -> a Python value."""
    kind = value.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(value["value"])
    if kind == "float":
        return float(value["value"])
    if kind == "text":
        return value["value"]
    if kind == "blob":
        data = value["base64"]
        return base64.b64decode(data + "=" * (-len(data) % 4))  # accept padded or not
    raise TursoConnectionError(f"Turso sent a value of an unknown type ({kind!r}).")


def normalize_statement(statement) -> tuple:
    """Accept ``"SQL"`` or ``("SQL", args)``; return ``(sql, args)``."""
    if isinstance(statement, str):
        sql, args = statement, ()
    else:
        try:
            sql, args = statement
        except (TypeError, ValueError):
            raise TypeError('A statement is "SQL" or ("SQL", args).') from None
    if args is None:
        args = ()
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("The SQL text is empty.")
    if isinstance(args, (str, bytes, bytearray)):
        raise TypeError("Statement arguments must be a list, tuple or dict (not a single string).")
    return sql, args


def _wire_statement(statement) -> dict:
    sql, args = normalize_statement(statement)
    if isinstance(args, Mapping):
        return {"sql": sql, "named_args": [{"name": str(k), "value": to_wire(v)} for k, v in args.items()]}
    return {"sql": sql, "args": [to_wire(v) for v in args]}


def _result_set(raw: dict) -> ResultSet:
    last = raw.get("last_insert_rowid")
    return ResultSet(
        columns=tuple((col.get("name") or "") for col in raw.get("cols") or ()),
        rows=[tuple(from_wire(v) for v in row) for row in raw.get("rows") or ()],
        rows_affected=int(raw.get("affected_row_count") or 0),
        last_insert_rowid=int(last) if last not in (None, "") else None,
    )


def _query_error(error: Any, index: Optional[int]) -> TursoQueryError:
    error = error if isinstance(error, dict) else {}
    return TursoQueryError(str(error.get("message") or "The database rejected the statement."), error.get("code"), index)


# ----------------------------------------------------------- the client ----
class TursoClient:
    """One short-lived connection to a Turso database."""

    def __init__(self, url: str, token: str, connect_timeout: float = 5.0, read_timeout: float = 20.0):
        try:
            import requests
            from requests.adapters import HTTPAdapter
            from urllib3.util.retry import Retry
        except ImportError:
            raise TursoError(
                "The 'requests' package is not installed. Run:  pip install -r requirements.txt"
            ) from None
        self._requests = requests
        self.url = url.rstrip("/")
        self.host = urlsplit(self.url).netloc
        self._token = token
        self._timeout = (connect_timeout, read_timeout)
        self._closed = False

        session = requests.Session()
        session.headers.update(
            {"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"}
        )
        if token:
            # Set through ``auth`` (not a header) so a ~/.netrc entry can never replace it.
            def bearer(request):
                request.headers["Authorization"] = f"Bearer {token}"
                return request

            session.auth = bearer
        # Retry ONLY while opening the connection (the request was never sent, so
        # this is always safe).  Never retry after sending: it could run twice.
        retry = Retry(total=None, connect=2, read=0, redirect=0, status=0, other=0, backoff_factor=0.25)
        session.mount("https://", HTTPAdapter(max_retries=retry))
        session.mount("http://", HTTPAdapter(max_retries=retry))
        self._session = session

    # -- public API ---------------------------------------------------------
    def execute(self, sql: str, args=()) -> ResultSet:
        """Run one statement.  Raises TursoQueryError if the database rejects it."""
        outcome = self.execute_each([(sql, args)])[0]
        if outcome.error is not None:
            raise outcome.error
        return outcome.result

    def execute_each(self, statements) -> List[Outcome]:
        """Run several statements, EACH ON ITS OWN, in one round trip.

        One failing statement does not stop or undo the others; look at
        ``outcome.ok`` / ``outcome.error`` for each.  Network problems raise.
        """
        wire = [{"type": "execute", "stmt": _wire_statement(s)} for s in statements]
        if not wire:
            return []
        outcomes = []
        for index, item in enumerate(self._pipeline(wire)):
            if item.get("type") == "ok":
                outcomes.append(Outcome(result=self._parse(lambda: _result_set(item["response"]["result"]))))
            else:
                outcomes.append(Outcome(error=_query_error(item.get("error"), index)))
        return outcomes

    def batch(self, statements, setup=()) -> List[ResultSet]:
        """Run several statements as ONE transaction: all happen, or none do.

        On failure everything is rolled back and TursoQueryError is raised;
        ``statement_index`` says which statement (0-based) was the problem.

        ``setup`` statements run first, on the same connection but OUTSIDE the transaction
        (a PRAGMA such as ``PRAGMA foreign_keys = OFF`` does nothing inside one).  The
        transaction only starts if every setup statement worked; when one fails, nothing
        is run and TursoQueryError is raised (its ``statement_index`` is None).
        """
        statements = list(statements)
        if not statements:
            return []
        setup = list(setup)
        lead = len(setup)  # BEGIN is step ``lead``; the statements are steps lead+1 .. lead+count
        count = len(statements)
        steps: list = []
        for i, statement in enumerate(setup):
            step = {"stmt": _wire_statement(statement)}
            if i:
                step["condition"] = {"type": "ok", "step": i - 1}
            steps.append(step)
        begin = {"stmt": {"sql": "BEGIN IMMEDIATE"}}
        if lead:
            begin["condition"] = {"type": "ok", "step": lead - 1}
        steps.append(begin)
        # Each step runs only if the previous one worked.  COMMIT comes last, then a ROLLBACK
        # that only runs if COMMIT did not succeed.
        for i, statement in enumerate(statements):
            steps.append({"condition": {"type": "ok", "step": lead + i}, "stmt": _wire_statement(statement)})
        commit = lead + count + 1
        steps.append({"condition": {"type": "ok", "step": commit - 1}, "stmt": {"sql": "COMMIT"}})
        steps.append({"condition": {"type": "not", "cond": {"type": "ok", "step": commit}}, "stmt": {"sql": "ROLLBACK"}})

        item = self._pipeline([{"type": "batch", "batch": {"steps": steps}}])[0]
        if item.get("type") != "ok":
            raise _query_error(item.get("error"), None)

        def read():
            result = item["response"]["result"]
            return result["step_results"], result["step_errors"]

        step_results, step_errors = self._parse(read)
        # the statements first (the most useful error), then the setup, BEGIN and COMMIT
        for step in list(range(lead + 1, lead + count + 1)) + list(range(lead)) + [lead, commit]:
            if step_errors[step]:
                raise _query_error(step_errors[step], step - lead - 1 if lead < step <= lead + count else None)
        return [self._parse(lambda i=i: _result_set(step_results[i])) for i in range(lead + 1, lead + count + 1)]

    def stream(self) -> "Stream":
        """A stateful stream on this client's session: one transaction, many POSTs.

        Unlike the client itself (which closes its stream in every request), the
        stream keeps a baton so BEGIN ... COMMIT can span several round trips —
        what SQLAlchemy needs.  See :class:`Stream`.
        """
        return Stream(self)

    def close(self) -> None:
        """Release the connection.  Safe to call any number of times."""
        if self._closed:
            return
        self._closed = True
        try:
            self._session.close()
        except Exception:  # closing must never be the thing that crashes a request
            log.debug("ignored an error while closing the Turso session", exc_info=True)

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def __repr__(self) -> str:
        return f"TursoClient(url={self.url!r}, token='****')"

    # -- internals ----------------------------------------------------------
    @staticmethod
    def _parse(read):
        """Run a reader over Turso's JSON; a reply of the wrong shape is a connection-level problem."""
        try:
            return read()
        except TursoError:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise TursoConnectionError("Turso sent a reply this program cannot read.") from None

    def _pipeline(self, wire_requests: list) -> list:
        """POST the requests plus a final ``close``; return one result per request."""
        if self._closed:
            raise TursoError("This database connection is already closed.")
        body = {"requests": wire_requests + [{"type": "close"}]}  # close = nothing stays open on the server
        results, _reply = self._post(self.url + PIPELINE_PATH, body)
        return results[: len(wire_requests)]  # one result per request, not counting close

    def _post(self, url: str, body: dict) -> tuple:
        """POST one pipeline body; return ``(results, reply)``.

        Shared by the stateless pipeline above and by :class:`Stream` — same
        timeouts, same retries-while-opening, same token-safe error messages.
        """
        started = time.monotonic()
        try:
            response = self._session.post(
                url, json=body, timeout=self._timeout, allow_redirects=False
            )
        except self._requests.exceptions.RequestException as exc:
            raise self._connection_problem(exc) from exc
        log.debug(
            "turso %s: %d request(s) in %.0f ms",
            self.host,
            len(body.get("requests") or ()),
            (time.monotonic() - started) * 1000,
        )

        if response.status_code != 200:
            raise self._http_problem(response)
        try:
            data = response.json()
        except ValueError:
            raise TursoConnectionError(
                f"{self.host} did not answer in the expected format. Is that the database address (TURSO_DATABASE_URL)?"
            ) from None
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list) or len(results) < len(body.get("requests") or ()):
            raise TursoConnectionError(f"{self.host} sent an unexpected reply. {self._detail(response)}".strip())
        return results[: len(body["requests"])], data

    def _connection_problem(self, exc: Exception) -> TursoConnectionError:
        errors = self._requests.exceptions
        host = self.host
        if isinstance(exc, errors.ProxyError):
            return TursoConnectionError(
                f"The network proxy refused the connection to {host}. On a PythonAnywhere free account "
                "only allow-listed sites work (*.turso.io is allowed): check the address ends in .turso.io."
            )
        if isinstance(exc, errors.SSLError):
            return TursoConnectionError(
                f"The secure connection to {host} failed (certificate problem). "
                "Check the address and that this machine's clock is right."
            )
        if isinstance(exc, errors.ConnectTimeout):
            return TursoConnectionError(f"Timed out connecting to {host} after {self._timeout[0]:g} seconds.")
        if isinstance(exc, errors.ReadTimeout):
            return TursoConnectionError(f"{host} did not answer within {self._timeout[1]:g} seconds.")
        if isinstance(exc, errors.ConnectionError):
            return TursoConnectionError(
                f"Could not connect to {host}. Check the database address (TURSO_DATABASE_URL) and the internet connection."
            )
        return TursoConnectionError(f"Could not talk to {host} ({type(exc).__name__}).")

    def _detail(self, response) -> str:
        """A short, token-free excerpt of an error reply (never raw HTML)."""
        text = ""
        try:
            data = response.json()
            if isinstance(data, dict):
                text = str(data.get("message") or data.get("error") or "")
        except ValueError:
            if response.headers.get("Content-Type", "").startswith("text/plain"):
                text = response.text
        text = " ".join(text.split())
        if self._token:
            text = text.replace(self._token, "****")
        return text[:200]

    def _http_problem(self, response) -> TursoConnectionError:
        status, host, detail = response.status_code, self.host, self._detail(response)
        if status in (401, 403):
            return TursoAuthError(
                f"Turso refused the token (HTTP {status}). Copy it again from the Turso website, or make a new one (your database page, Create token). It must be a token of THIS database."
            )
        if status == 404:
            return TursoConnectionError(f"{host} says there is no such database (HTTP 404). Check the database address (TURSO_DATABASE_URL).")
        if status == 429:
            return TursoConnectionError(f"Turso says too many requests or the plan limit is reached (HTTP 429). {detail}".strip())
        if 300 <= status < 400:
            return TursoConnectionError(f"{host} redirected the request (HTTP {status}); the address is probably wrong.")
        if status >= 500:
            return TursoConnectionError(f"Turso had a server problem (HTTP {status}). {detail}".strip())
        return TursoConnectionError(f"Turso answered HTTP {status}. {detail}".strip())


# ------------------------------------------- one transaction, many POSTs ----
class Stream:
    """A stateful server stream (a "baton") so one transaction can span POSTs.

    The plain client closes its stream in every request: perfect for the
    offline queue, impossible for SQLAlchemy, which sends ``BEGIN``, then the
    statements, then ``COMMIT`` as separate round trips.  The HTTP v2 spec ties
    a stream together with a baton — the server returns one, the client sends
    it back, and everything said on that stream lands on the same server-side
    connection (and therefore inside one transaction).

    The baton rotates on every response, so requests must go one at a time:
    this class is single-threaded on purpose, exactly like the connection it
    belongs to.  It belongs to one DBAPI connection; SQLAlchemy drives it from
    a single request thread.
    """

    def __init__(self, client: "TursoClient"):
        self._client = client
        self._baton = None
        self._base = None  # sticky address, when the server names one for this stream

    @property
    def opened(self) -> bool:
        """True while the server still holds this stream."""
        return self._baton is not None

    def send(self, requests: list, close: bool = False) -> list:
        """Run ``requests`` on the stream in one POST; ``close=True`` ends it.

        Returns one result per request, like ``_pipeline``.  The first call
        starts the stream (``baton: null``); every later call carries the baton
        the server handed back.  An HTTP error means the stream is gone
        (the spec says so); the caller decides whether to start over.
        """
        client = self._client
        if client.closed:
            raise TursoError("This database connection is already closed.")
        wire = list(requests)
        if close:
            wire.append({"type": "close"})
        if not wire:
            return []
        body = {"baton": self._baton, "requests": wire}
        url = (self._base or client.url) + PIPELINE_PATH
        results, reply = client._post(url, body)
        baton = reply.get("baton")
        base = reply.get("base_url")
        if close or not baton:  # baton None = the server closed the stream
            self._baton = None
            self._base = None
        else:
            self._baton = baton
            if base:
                self._base = base
        return results[: len(requests)]  # one result per request, not counting close

    def close(self) -> None:
        """End the stream, best effort — used when a connection is cleaned up.

        An open transaction on the stream is rolled back by the server, which
        is exactly what "close" should mean here.
        """
        if self._baton is None:
            return
        try:
            self.send([], close=True)
        except TursoError:
            # The server may have expired the stream already; nothing to keep.
            self._baton = None
            self._base = None


# ------------------------------------------------ choosing the right client ----
def open_client(settings: Optional[Settings] = None):
    """A new client for the configured mode.  Raises ConfigError if the add-on is off or half-set."""
    settings = settings or load_settings()
    if settings.mode == "turso":
        return TursoClient(settings.url, settings.token, settings.connect_timeout, settings.read_timeout)
    if settings.mode == "local":
        from .local_db import LocalClient  # only needed for tests/laptops

        return LocalClient(settings.local_path)
    raise ConfigError("Offline sync is not set up on this server: set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN.")


# --------------------------------------------------- one client per request ----
_G_KEY = "offline_sync_db"


def get_client():
    """The database client for the current Flask request (made on first use)."""
    from flask import g

    client = g.get(_G_KEY)
    if client is None:
        client = open_client()
        setattr(g, _G_KEY, client)
    return client


def close_client(exc=None) -> None:
    """Close the current request's client, if any.  Register with ``teardown_appcontext``."""
    from flask import g

    client = g.pop(_G_KEY, None)
    if client is not None:
        client.close()
