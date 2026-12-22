"""Settings for the offline-sync add-on, read from environment variables.

Why environment variables?  The Turso token is a password: it must never sit in
the code or in git.  On PythonAnywhere the web app gets its variables from the
WSGI file, and a Bash console gets them from ``export``.  This module only
*reads* them (nothing is cached), so a changed value is picked up on restart.

Three modes, decided by what is set:

``turso``  TURSO_DATABASE_URL (+ TURSO_AUTH_TOKEN): the real Turso database, over https.
``local``  OFFLINE_SYNC_LOCAL_DB=<file path>: a plain SQLite file that stands in
           for Turso.  For automatic tests and laptop development ONLY.
``off``    nothing set: the add-on stays dormant and the ERP behaves as before.

Anything half-set or mistyped raises ConfigError with a message that says what
to fix, in plain words (the usual copy/paste slips are forgiven or explained).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

ENV_URL = "TURSO_DATABASE_URL"
ENV_TOKEN = "TURSO_AUTH_TOKEN"
ENV_LOCAL_DB = "OFFLINE_SYNC_LOCAL_DB"
ENV_TIMEOUT = "OFFLINE_SYNC_HTTP_TIMEOUT"

CONNECT_TIMEOUT = 5.0  # seconds to wait for the connection to open
DEFAULT_READ_TIMEOUT = 20.0  # seconds to wait for Turso's answer
MIN_READ_TIMEOUT, MAX_READ_TIMEOUT = 2.0, 120.0

# Plain http is refused everywhere except on the machine itself (test servers),
# so the token can never travel unencrypted.
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class ConfigError(Exception):
    """A setting is missing or wrong.  The message says what to fix."""


@dataclass(frozen=True, repr=False)
class Settings:
    mode: str  # "turso" | "local" | "off"
    url: str = ""  # https://host[:port]   (turso mode)
    token: str = ""  # secret: never printed, never logged
    local_path: str = ""  # SQLite file       (local mode)
    connect_timeout: float = CONNECT_TIMEOUT
    read_timeout: float = DEFAULT_READ_TIMEOUT

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    @property
    def host(self) -> str:
        """The server name only (safe to show to people)."""
        return urlsplit(self.url).netloc if self.url else ""

    def summary(self) -> str:
        """One safe line for screens and logs: no token, just its length."""
        if self.mode == "turso":
            n = len(self.token)
            token = f"token set, {n} character{'' if n == 1 else 's'}" if self.token else "no token"
            return f"Turso at {self.url} ({token})"
        if self.mode == "local":
            return f"local test file {self.local_path}"
        return "off (nothing configured)"

    def __repr__(self) -> str:  # the default repr would print the token
        return f"Settings(mode={self.mode!r}, {self.summary()})"


def _clean(value) -> str:
    """Strip spaces, line breaks and the quotes people paste around values."""
    text = (value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


clean_value = _clean  # public name, used by tools/turso_check.py for what a person pastes into a prompt


def _is_loopback(host: str) -> bool:
    return host in _LOOPBACK_HOSTS


def normalize_url(raw: str, what: str = ENV_URL) -> str:
    """Turn what Turso shows you (libsql://...) into the https address we call.

    ``libsql://my-db-my-org.turso.io``  ->  ``https://my-db-my-org.turso.io``

    ``what`` is how the address is named in error messages: the setting's name for the
    environment variable, or a plain word ("That") when a person typed it into a prompt.
    """
    text = _clean(raw)
    if text.startswith("eyJ"):
        raise ConfigError(
            f"{what} looks like the secret token, not the address. "
            f"The address starts with libsql:// or https://. The token belongs in {ENV_TOKEN}."
        )
    if "<" in text or ">" in text:  # the "fill in your own" marks of an example were left in
        raise ConfigError(
            f"{what} still has the fill-in marks < and >. Replace the whole <your-database> part "
            "with your real database address. Example: libsql://my-db-my-org.turso.io"
        )
    if "](" in text:  # a chat or web page turned the address into a link: [text](http://...)
        raise ConfigError(
            f"{what} has link text mixed in ( [ ... ]( ... ) ). Copy only the plain address. "
            "Example: libsql://my-db-my-org.turso.io"
        )
    if "://" not in text:
        text = "https://" + text  # forgive a missing scheme

    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ConfigError(f"{what} is not a valid address. Example: libsql://my-db-my-org.turso.io") from None

    host = (parts.hostname or "").lower()
    if not host:
        raise ConfigError(f"{what} has no server name. Example: libsql://my-db-my-org.turso.io")
    if "." not in host and not _is_loopback(host):  # the database NAME was copied, not the address
        raise ConfigError(
            f"{what} is only a name, not the full address. The full address looks like "
            "libsql://my-db-my-org.turso.io - copy it from your database page on the Turso website."
        )
    if parts.username or parts.password:
        raise ConfigError(f"{what} must not contain a user name or password. Put the token in {ENV_TOKEN}.")
    if "authtoken" in {key.lower() for key in parse_qs(parts.query)}:
        raise ConfigError(
            f"{what} contains '?authToken=...'. Remove that part and put the token in {ENV_TOKEN} instead."
        )

    scheme = parts.scheme.lower()
    if scheme in ("libsql", "turso", "wss", "https"):
        scheme = "https"
    elif scheme in ("http", "ws") and _is_loopback(host):
        scheme = "http"  # a test server on this very machine
    else:
        raise ConfigError(
            f"{what} must start with libsql:// or https:// (plain http is only allowed for localhost)."
        )

    shown_host = f"[{host}]" if ":" in host else host  # IPv6 needs brackets
    return f"{scheme}://{shown_host}" + (f":{port}" if port else "")


def _read_timeout(raw) -> float:
    text = _clean(raw)
    if not text:
        return DEFAULT_READ_TIMEOUT
    try:
        seconds = float(text)
    except ValueError:
        raise ConfigError(f"{ENV_TIMEOUT} must be a number of seconds, for example 20.") from None
    return max(MIN_READ_TIMEOUT, min(MAX_READ_TIMEOUT, seconds))


def load_settings(environ=None) -> Settings:
    """Read the environment and decide the mode.  Raises ConfigError if half-set."""
    env = os.environ if environ is None else environ
    url_raw = _clean(env.get(ENV_URL))
    token = _clean(env.get(ENV_TOKEN))
    local = _clean(env.get(ENV_LOCAL_DB))
    read_timeout = _read_timeout(env.get(ENV_TIMEOUT))

    if url_raw and local:
        raise ConfigError(
            f"Both {ENV_URL} and {ENV_LOCAL_DB} are set. Use only one "
            f"(on the real server remove {ENV_LOCAL_DB}; it is for tests only)."
        )

    if url_raw:
        url = normalize_url(url_raw)
        if not token and not _is_loopback(urlsplit(url).hostname or ""):
            raise ConfigError(
                f"{ENV_TOKEN} is missing. Make one on the Turso website (your database page, Create token)."
            )
        if any(ch.isspace() for ch in token):
            raise ConfigError(f"{ENV_TOKEN} contains a space or line break. Copy it again as one single line.")
        return Settings("turso", url=url, token=token, read_timeout=read_timeout)

    if token:
        raise ConfigError(f"{ENV_TOKEN} is set but {ENV_URL} is missing.")
    if local:
        return Settings("local", local_path=local, read_timeout=read_timeout)
    return Settings("off", read_timeout=read_timeout)
