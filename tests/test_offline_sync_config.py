"""Offline sync, step 3: reading the settings (config.py)."""
import pytest

from blueprints.offline_sync.config import (
    ConfigError,
    DEFAULT_READ_TIMEOUT,
    load_settings,
    normalize_url,
)

TOKEN = "eyJhbGciOiJFZERTQSJ9.payload.signature"


def env(**values):
    return {key: val for key, val in values.items()}


def test_nothing_set_means_off():
    settings = load_settings({})
    assert settings.mode == "off"
    assert not settings.enabled


@pytest.mark.parametrize(
    "raw",
    [
        "libsql://my-db-my-org.turso.io",
        "https://my-db-my-org.turso.io",
        "turso://my-db-my-org.turso.io",
        "wss://my-db-my-org.turso.io",
        "my-db-my-org.turso.io",  # missing scheme is forgiven
        "  'libsql://my-db-my-org.turso.io/'  ",  # quotes, spaces, trailing slash
        '"libsql://MY-DB-my-org.turso.io"',  # quotes, capitals
        "https://my-db-my-org.turso.io/v2/pipeline",  # pasted with the API path
    ],
)
def test_turso_address_forms_all_become_the_https_address(raw):
    assert normalize_url(raw).lower() == "https://my-db-my-org.turso.io"
    settings = load_settings({"TURSO_DATABASE_URL": raw, "TURSO_AUTH_TOKEN": TOKEN})
    assert settings.mode == "turso"
    assert settings.url.lower() == "https://my-db-my-org.turso.io"
    assert settings.token == TOKEN


def test_quotes_and_line_break_around_the_token_are_stripped():
    settings = load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io", "TURSO_AUTH_TOKEN": f' "{TOKEN}"\n'})
    assert settings.token == TOKEN


@pytest.mark.parametrize("raw", ["http://127.0.0.1:8080", "http://localhost:9", "http://[::1]:7", "ws://127.0.0.1:5"])
def test_plain_http_is_allowed_only_on_this_machine(raw):
    assert normalize_url(raw).startswith("http://")
    # a local test server needs no token
    assert load_settings({"TURSO_DATABASE_URL": raw}).mode == "turso"


@pytest.mark.parametrize("raw", ["http://example.com", "http://my-db.turso.io", "ftp://x.turso.io"])
def test_plain_http_to_other_machines_is_refused(raw):
    with pytest.raises(ConfigError, match="libsql:// or https://"):
        normalize_url(raw)


def test_token_is_required_for_real_servers():
    with pytest.raises(ConfigError, match="TURSO_AUTH_TOKEN is missing"):
        load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io"})


def test_token_without_address_is_an_error():
    with pytest.raises(ConfigError, match="TURSO_DATABASE_URL is missing"):
        load_settings({"TURSO_AUTH_TOKEN": TOKEN})


def test_token_pasted_into_the_address_is_explained_and_not_echoed():
    with pytest.raises(ConfigError) as caught:
        load_settings({"TURSO_DATABASE_URL": TOKEN, "TURSO_AUTH_TOKEN": TOKEN})
    assert "looks like the secret token" in str(caught.value)
    assert TOKEN not in str(caught.value)


def test_authtoken_in_the_address_is_refused_and_not_echoed():
    with pytest.raises(ConfigError) as caught:
        normalize_url(f"libsql://a.turso.io?authToken={TOKEN}")
    assert "authToken" in str(caught.value)
    assert TOKEN not in str(caught.value)


def test_user_and_password_in_the_address_are_refused():
    with pytest.raises(ConfigError, match="user name or password"):
        normalize_url("https://me:secret@a.turso.io")


def test_token_with_a_line_break_inside_is_refused():
    with pytest.raises(ConfigError, match="space or line break"):
        load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io", "TURSO_AUTH_TOKEN": "abc\ndef"})


def test_address_without_a_server_name_is_refused():
    with pytest.raises(ConfigError):
        normalize_url("https://")


def test_local_mode_and_turso_mode_cannot_both_be_set():
    with pytest.raises(ConfigError, match="Use only one"):
        load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io", "TURSO_AUTH_TOKEN": TOKEN, "OFFLINE_SYNC_LOCAL_DB": "/tmp/x.db"})


def test_local_mode():
    settings = load_settings({"OFFLINE_SYNC_LOCAL_DB": "/tmp/x.db"})
    assert (settings.mode, settings.local_path) == ("local", "/tmp/x.db")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, DEFAULT_READ_TIMEOUT), ("", DEFAULT_READ_TIMEOUT), ("7", 7.0), ("0.1", 2.0), ("9999", 120.0)],
)
def test_read_timeout_default_and_limits(raw, expected):
    values = {"OFFLINE_SYNC_LOCAL_DB": "/tmp/x.db"}
    if raw is not None:
        values["OFFLINE_SYNC_HTTP_TIMEOUT"] = raw
    assert load_settings(values).read_timeout == expected


def test_read_timeout_must_be_a_number():
    with pytest.raises(ConfigError, match="number of seconds"):
        load_settings({"OFFLINE_SYNC_LOCAL_DB": "/tmp/x.db", "OFFLINE_SYNC_HTTP_TIMEOUT": "soon"})


def test_summary_says_character_in_the_singular_for_a_one_character_token():
    url = "libsql://a.turso.io"
    one = load_settings({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": "x"})
    assert "token set, 1 character)" in one.summary()
    two = load_settings({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": "xy"})
    assert "token set, 2 characters)" in two.summary()


def test_the_token_never_appears_in_repr_or_summary():
    settings = load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io", "TURSO_AUTH_TOKEN": TOKEN})
    for text in (repr(settings), str(settings), settings.summary()):
        assert TOKEN not in text
    assert str(len(TOKEN)) in settings.summary()
    assert settings.host == "a.turso.io"


def test_reads_the_real_environment_when_none_is_given(monkeypatch):
    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("OFFLINE_SYNC_LOCAL_DB", raising=False)
    assert load_settings().mode == "off"
    monkeypatch.setenv("OFFLINE_SYNC_LOCAL_DB", "/tmp/y.db")
    assert load_settings().mode == "local"


# ----------------------------------------- the usual copy/paste slips get a plain explanation ----
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("libsql://<your-database>.turso.io", "fill-in marks"),  # the example from the instructions, not replaced
        ("libsql://<your-database>.[turso.io](http://turso.io)", "fill-in marks"),  # exactly what a chat window pasted once
        ("libsql://my-db.[turso.io](http://turso.io)", "link text"),
        ("[libsql://my-db.turso.io](http://my-db.turso.io)", "link text"),
        ("ams-erp-sync", "only a name"),  # the database name, not its address
        ("libsql://ams-erp-sync", "only a name"),
    ],
)
def test_common_copy_and_paste_slips_get_a_plain_explanation(raw, expected):
    with pytest.raises(ConfigError, match=expected):
        normalize_url(raw)
    with pytest.raises(ConfigError, match=expected):
        load_settings({"TURSO_DATABASE_URL": raw, "TURSO_AUTH_TOKEN": TOKEN})


def test_the_error_names_the_address_the_way_the_caller_asks():
    with pytest.raises(ConfigError) as as_a_setting:
        normalize_url("ams-erp-sync")
    assert str(as_a_setting.value).startswith("TURSO_DATABASE_URL is only a name")
    with pytest.raises(ConfigError) as as_an_answer:
        normalize_url("ams-erp-sync", what="That")  # a person typed it into a question
    assert str(as_an_answer.value).startswith("That is only a name")


def test_a_missing_token_is_explained_without_a_command_line_tool():
    with pytest.raises(ConfigError) as caught:
        load_settings({"TURSO_DATABASE_URL": "libsql://a.turso.io"})
    assert "Create token" in str(caught.value) and "turso db" not in str(caught.value)
