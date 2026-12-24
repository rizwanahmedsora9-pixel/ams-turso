"""Offline sync, step 6: tools/pa_where.py - "where is my live site, and is it ready?" (read-only).

Each test builds a small FAKE PythonAnywhere account in a temporary folder: a home folder with the live
project (a real git clone with a remote, a database file, the offline add-on or not), virtualenvs with the
usual package folders, and a WSGI file.  The promises that matter most: it only LOOKS (not one file changes,
not even git's own index), it never prints a token, a Turso address or a password (not even one hidden in a
git remote address), it finds the live folder from the WSGI file, and it says in plain words and with exact
commands what is still to do.
"""
import ast
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import pa_where

REPO = Path(__file__).resolve().parent.parent
FAKE_TOKEN = "eyJhbGciOiJFZERTQSJ9.FAKE-secret-token-0123456789abcdefghij"
FAKE_URL = "libsql://secretname-someorg.aws-us-west-2.turso.io"
GIT_IDENTITY = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
REMOTE = "https://github.com/owner/ams-turso.git"

ADD_ON_INIT = 'MODULE_CONFIG = {"name": "Offline Sync", "version": "%s", "enabled": True}\n'
LAYOUT_WITH = '<head>{% include "offline_sync/head.html" ignore missing %}</head>'
LAYOUT_WITHOUT = "<head></head>"


def git(folder, *args):
    done = subprocess.run(["git", *GIT_IDENTITY, "-C", str(folder), *args], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


def make_project(folder: Path, *, version="0.3.0", layout=LAYOUT_WITH, remote=REMOTE, clone=True, subject="Merge pull request #5"):
    """A project folder shaped like the ERP.  version=None means the offline add-on is not there."""
    (folder / "templates").mkdir(parents=True)
    (folder / "instance").mkdir()
    (folder / "wsgi.py").write_text("application = None\n")
    (folder / "requirements.txt").write_text("Flask\nrequests\n")
    (folder / "templates" / "layout.html").write_text(layout)
    (folder / "instance" / "ahmed_cement_v44_fresh.db").write_bytes(b"x" * 3 * 1024 * 1024)
    if version is not None:
        (folder / "blueprints" / "offline_sync").mkdir(parents=True)
        (folder / "blueprints" / "offline_sync" / "__init__.py").write_text(ADD_ON_INIT % version)
    if clone:
        git(folder, "init", "-q")
        git(folder, "symbolic-ref", "HEAD", "refs/heads/main")  # the same on every git version (init -b needs 2.28)
        if remote:
            git(folder, "remote", "add", "origin", remote)
        git(folder, "add", "-A", ".")
        git(folder, "commit", "-q", "-m", subject)
    return folder


def make_venv(path: Path, *, python="3.10.12", packages=None):
    packages = {"flask": "3.1.3", "flask_sqlalchemy": "3.1.1", "requests": "2.34.2"} if packages is None else packages
    site = path / "lib" / "python3.10" / "site-packages"
    site.mkdir(parents=True)
    (path / "bin").mkdir()
    (path / "bin" / "python").write_text("")
    (path / "pyvenv.cfg").write_text(f"home = /usr/bin\nversion = {python}\n")
    for name, version in packages.items():
        (site / f"{name}-{version}.dist-info").mkdir()
    return path


def wsgi_text(folder_expr='os.path.expanduser("~/ams")', url=FAKE_URL, token=FAKE_TOKEN):
    lines = ["import sys, os", f"project = {folder_expr}", "if project not in sys.path:", "    sys.path.insert(0, project)"]
    if url is not None:
        lines.append(f'os.environ["TURSO_DATABASE_URL"] = "{url}"')
    if token is not None:
        lines.append(f'os.environ["TURSO_AUTH_TOKEN"] = "{token}"')
    lines.append("from wsgi import application")
    return "\n".join(lines) + "\n"


class Account:
    """A fake PythonAnywhere account plus a fake 'check folder' (the project this tool is run from)."""

    def __init__(self, tmp_path, monkeypatch):
        self.home = tmp_path / "home" / "someone"
        self.home.mkdir(parents=True)
        self.www = tmp_path / "www"
        self.www.mkdir()
        self.check = make_project(tmp_path / "check", version="0.3.0")
        monkeypatch.setattr(pa_where, "ROOT", self.check)
        self.live = self.home / "ams"

    @property
    def wsgi_pattern(self):
        return str(self.www / "*wsgi*.py")

    def write_wsgi(self, text=None, name="someone_pythonanywhere_com_wsgi.py"):
        (self.www / name).write_text(wsgi_text() if text is None else text)

    def run(self, *extra):
        out = io.StringIO()
        code = pa_where.main(["--home", str(self.home), "--wsgi", self.wsgi_pattern, *extra], stdout=out)
        return code, out.getvalue()

    def snapshot(self):
        """Every file under the fake account and the check folder: path, size, modification time, and its content."""
        seen = {}
        for base in (self.home, self.www, self.check):
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    info = path.stat()
                    seen[str(path)] = (info.st_size, info.st_mtime_ns, path.read_bytes())
        return seen


@pytest.fixture
def account(tmp_path, monkeypatch):
    return Account(tmp_path, monkeypatch)


@pytest.fixture
def ready(account):
    """A normal account: live folder (clone, add-on, layout), one virtualenv with everything, a finished WSGI file."""
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    return account


# ------------------------------------------------------------ 1: the WSGI file ----
def test_it_finds_the_live_folder_from_the_wsgi_file(ready):
    code, text = ready.run()
    assert code == 0, text
    assert f"It starts the app from:  {ready.live}" in text
    assert f"2. Your live folder:  {ready.live}" in text
    assert "DONE - read only, nothing was changed." in text


def test_a_plain_absolute_path_in_the_wsgi_file_works_too(account):
    make_project(account.live)
    account.write_wsgi(wsgi_text(folder_expr=f'"{account.live}"'))
    code, text = account.run()
    assert f"2. Your live folder:  {account.live}" in text


def test_a_wsgi_file_that_names_the_wsgi_py_file_finds_its_folder(account):
    make_project(account.live)
    account.write_wsgi(f'exec(open("{account.live}/wsgi.py").read())\n')
    code, text = account.run()
    assert f"2. Your live folder:  {account.live}" in text


def test_a_wsgi_that_only_names_the_home_folder_makes_home_the_live_folder(account):
    """project_home = "/home/me" with the project checked out straight into home (the owner's real setup, 2026-12-24).

    Home is only considered when nothing else is named, so a WSGI that also names the real project
    folder still gets that one (the test below this one).
    """
    make_project(account.home)
    account.write_wsgi(
        f'import sys\nproject_home = "{account.home}"\n'
        'if project_home not in sys.path:\n    sys.path.insert(0, project_home)\nfrom wsgi import application\n'
    )
    code, text = account.run()
    assert code == 0, text
    assert f"2. Your live folder:  {account.home}" in text
    assert "I could not see which folder" not in text


def test_the_home_folder_and_a_site_packages_folder_are_never_taken_for_the_live_folder(account):
    make_project(account.live)
    (account.home / "requirements.txt").write_text("x\n")  # the home folder LOOKS like a project here: only the explicit rule keeps it out
    venv = make_venv(account.home / ".virtualenvs" / "ams")
    site = venv / "lib" / "python3.10" / "site-packages"
    (site / "app").mkdir()  # some packages ship a folder called app: only the site-packages rule keeps this one out
    account.write_wsgi(f'import sys\nsys.path.append("{account.home}")\nsys.path.append("{site}")\nsys.path.append("{account.live}")\n')
    code, text = account.run()
    assert f"It starts the app from:  {account.live}\n" in text


def test_the_same_folder_named_twice_is_listed_once_and_the_first_one_named_is_the_live_one(account):
    make_project(account.live)
    other = make_project(account.home / "second", clone=False)
    account.write_wsgi(f'import sys\nsys.path.insert(0, "{account.live}")\nsys.path.append("{account.live}")\nsys.path.append("{other}")\n')
    code, text = account.run()
    assert f"It starts the app from:  {account.live}, {other}\n" in text
    assert f"2. Your live folder:  {account.live}\n" in text


def test_a_folder_given_by_hand_wins_over_the_one_in_the_wsgi_file(account):
    make_project(account.live)
    other = make_project(account.home / "second", clone=False)
    account.write_wsgi()
    code, text = account.run("--folder", str(other))
    assert f"2. Your live folder:  {other}\n" in text and f"It starts the app from:  {account.live}" in text


def test_a_folder_given_by_hand_may_start_with_a_tilde(account, monkeypatch):
    make_project(account.live)
    monkeypatch.setenv("HOME", str(account.home))
    code, text = account.run("--folder", "~/ams")
    assert f"2. Your live folder:  {account.live}\n" in text


def test_a_short_relative_word_in_the_wsgi_file_is_never_taken_for_a_folder_of_the_place_it_is_run_from(account, monkeypatch):
    """'.' or 'app' are folders of whatever folder the tool is started in (here: the check folder, a real project)."""
    (account.check / "app").mkdir()
    monkeypatch.chdir(account.check)
    account.write_wsgi('import sys\nsys.path.insert(0, ".")\nname = "app"\nother = ".."\n')
    code, text = account.run()
    assert "I could not see which folder it starts the app from" in text
    assert "Not known yet" in text


def test_folders_that_do_not_exist_or_are_no_project_are_ignored(account):
    (account.home / "empty").mkdir()
    account.write_wsgi(f'a = "{account.home}/does-not-exist"\nb = "{account.home}/empty"\nc = "https://example.invalid/x"\n')
    code, text = account.run()
    assert "I could not see which folder it starts the app from" in text
    assert "Tell me which folder the Web tab shows under \"Source code\"" in text


def test_two_wsgi_files_are_both_listed(account):
    make_project(account.live)
    account.write_wsgi(name="a_pythonanywhere_com_wsgi.py")
    account.write_wsgi(name="b_pythonanywhere_com_wsgi.py")
    code, text = account.run()
    assert text.count("_pythonanywhere_com_wsgi.py") == 2


def test_a_wsgi_file_that_cannot_be_read_is_said_so_and_the_rest_still_works(account, monkeypatch):
    make_project(account.live)
    account.write_wsgi()
    real = Path.read_text

    def refuse(self, *args, **kwargs):
        if self.name.endswith("_wsgi.py"):
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)
    code, text = account.run("--folder", str(account.live))
    assert code == 0
    assert "It could not be read (Permission denied)." in text
    assert f"2. Your live folder:  {account.live}" in text and "DONE - read only" in text


def test_no_wsgi_file_at_all_says_so_in_plain_words(account):
    code, text = account.run()
    assert code == 0
    assert "Not found here. Run this on PythonAnywhere" in text
    assert "Not known yet" in text


def test_a_folder_given_by_hand_is_used_when_there_is_no_wsgi_file(account):
    make_project(account.live)
    code, text = account.run("--folder", str(account.live))
    assert f"2. Your live folder:  {account.live}" in text


# ----------------------------------------------------- the Turso settings ----
def test_set_values_are_reported_as_set_and_never_shown(ready):
    code, text = ready.run()
    assert "Turso address:  set\n" in text
    assert f"Turso token:    set ({len(FAKE_TOKEN)} characters)" in text
    for secret in (FAKE_TOKEN, FAKE_URL, "secretname", "someorg", "FAKE-secret", "eyJhbGci", "libsql://"):
        assert secret not in text, secret


def test_missing_settings_are_said_so_and_the_next_steps_say_what_to_do(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi(wsgi_text(url=None, token=None))
    code, text = account.run()
    assert "Turso address:  NOT set in this file" in text and "Turso token:    NOT set in this file" in text
    assert "Add the two Turso lines to the WSGI file" in text
    assert "Press Reload on the Web tab, then run this tool again." in text


@pytest.mark.parametrize("missing", ["token", "address"])
def test_one_missing_setting_is_enough_to_ask_for_both_lines(ready, missing):
    ready.write_wsgi(wsgi_text(token=None) if missing == "token" else wsgi_text(url=None))
    code, text = ready.run()
    assert "NOT set in this file" in text
    assert "Add the two Turso lines" in text


def test_an_empty_value_is_told_apart_from_a_missing_one(ready):
    ready.write_wsgi(wsgi_text(url="", token="  "))
    code, text = ready.run()
    assert "Turso address:  in the file but EMPTY" in text and "Turso token:    in the file but EMPTY" in text


def test_names_that_only_appear_in_comment_lines_do_nothing_and_are_said_so(ready):
    ready.write_wsgi("# os.environ['TURSO_DATABASE_URL'] = 'x'\n# os.environ['TURSO_AUTH_TOKEN'] = 'y'\n" + wsgi_text(url=None, token=None))
    code, text = ready.run()
    assert "NOT set in this file" in text and "only in lines that start with #" in text


def test_an_address_that_does_not_start_with_libsql_is_flagged_without_showing_it(ready):
    ready.write_wsgi(wsgi_text(url="secretname-someorg.aws-us-west-2.turso.io"))
    code, text = ready.run()
    assert "set  - BUT it does not start with libsql:// - check it" in text
    assert "secretname" not in text


def test_an_https_address_is_fine(ready):
    ready.write_wsgi(wsgi_text(url="https://secretname-someorg.aws-us-west-2.turso.io"))
    code, text = ready.run()
    assert "Turso address:  set\n" in text and "BUT" not in text.split("Turso address")[1].split("\n")[0]


def test_settings_given_by_setdefault_update_or_a_formula_are_understood_and_still_never_shown(ready):
    ready.write_wsgi(
        "import os\n"
        f'os.environ.setdefault("TURSO_DATABASE_URL", "{FAKE_URL}")\n'
        f'os.environ.update({{"TURSO_AUTH_TOKEN": "{FAKE_TOKEN}"}})\n'
        + wsgi_text(url=None, token=None)
    )
    code, text = ready.run()
    assert "Turso address:  set\n" in text and "Turso token:    set (" in text and FAKE_TOKEN not in text
    ready.write_wsgi("import os\nos.environ['TURSO_AUTH_TOKEN'] = open('/home/x/secret').read()\n" + wsgi_text(url=None, token=None))
    code, text = ready.run()
    assert "Turso token:    set by a formula (its value is not read here)" in text


def test_settings_written_with_from_os_import_environ_are_understood(ready):
    ready.write_wsgi(
        "from os import environ\n"
        f'environ["TURSO_DATABASE_URL"] = "{FAKE_URL}"\n'
        f'environ["TURSO_AUTH_TOKEN"] = "{FAKE_TOKEN}"\n' + wsgi_text(url=None, token=None)
    )
    code, text = ready.run()
    assert "Turso address:  set\n" in text and "Turso token:    set (" in text


def test_os_putenv_is_not_counted_because_the_app_would_not_see_it(ready):
    ready.write_wsgi(
        f'os.putenv("TURSO_DATABASE_URL", "{FAKE_URL}")\nos.putenv("TURSO_AUTH_TOKEN", "{FAKE_TOKEN}")\n' + wsgi_text(url=None, token=None)
    )
    code, text = ready.run()
    assert "Turso address:  NOT set in this file" in text and "Turso token:    NOT set in this file" in text


def test_the_names_in_a_comment_do_not_matter_when_the_real_lines_are_there(ready):
    ready.write_wsgi("# os.environ['TURSO_DATABASE_URL'] = 'the old one'\n" + wsgi_text())
    code, text = ready.run()
    assert "Turso address:  set\n" in text and "only in lines that start with #" not in text


def test_a_file_that_is_not_valid_python_skips_comment_lines_and_spots_formulas(ready):
    ready.write_wsgi(
        "not python (\n"
        "# os.environ['TURSO_DATABASE_URL'] = 'the old one'\n"
        "os.environ['TURSO_AUTH_TOKEN'] = open('/home/x/secret').read()\n"
    )
    code, text = ready.run()
    assert "Turso address:  NOT set in this file" in text  # the commented line does not count
    assert "Turso token:    set by a formula (its value is not read here)" in text


def test_a_file_that_loads_a_dotenv_file_says_so(ready):
    ready.write_wsgi("from dotenv import load_dotenv\nload_dotenv('/home/x/.env')\n" + wsgi_text(url=None, token=None))
    code, text = ready.run()
    assert "loads a .env file; what is inside it is not read here" in text


def test_a_wsgi_file_that_is_not_valid_python_is_still_read_and_still_never_shown(ready):
    ready.write_wsgi(
        "this is not python at all (\n"
        f'os.environ["TURSO_DATABASE_URL"] = "{FAKE_URL}"\n'
        f'os.environ["TURSO_AUTH_TOKEN"] = "{FAKE_TOKEN}"\n'
        f'project = "{ready.live}"\n'
    )
    code, text = ready.run()
    assert code == 0
    assert "Turso address:  set" in text and "Turso token:    set (" in text
    assert f"2. Your live folder:  {ready.live}" in text
    assert FAKE_TOKEN not in text and FAKE_URL not in text


def test_the_settings_parser_never_returns_a_value():
    found = pa_where.turso_settings_in(wsgi_text())
    assert set(found) == {"url", "token", "url_scheme_ok", "token_length", "loads_dotenv", "only_in_comments"}
    assert FAKE_TOKEN not in repr(found) and FAKE_URL not in repr(found)
    assert found["url"] == found["token"] == "set" and found["token_length"] == len(FAKE_TOKEN) and found["url_scheme_ok"] is True


# ------------------------------------------------------ 2: the live folder ----
def test_a_clone_shows_its_project_branch_latest_change_and_that_nothing_is_changed(ready):
    code, text = ready.run()
    assert "Pulls from:      github.com/owner/ams-turso   (branch main)" in text
    assert "Merge pull request #5" in text and "Changed files:   none, so \"git pull\" can run" in text
    assert "Offline add-on:  there (version 0.3.0; the page layout loads it)" in text


def test_a_password_hidden_in_the_git_address_is_never_shown(account):
    make_project(account.live, remote="https://someone:ghp_SECRETPASSWORD123@github.com/owner/ams-turso.git")
    account.write_wsgi()
    code, text = account.run()
    assert "Pulls from:      github.com/owner/ams-turso" in text
    assert "SECRETPASSWORD" not in text and "ghp_" not in text and "someone:" not in text


@pytest.mark.parametrize(
    "url, shown",
    [
        ("https://github.com/owner/repo.git", "github.com/owner/repo"),
        ("https://github.com/owner/repo", "github.com/owner/repo"),
        ("git@github.com:owner/repo.git", "github.com/owner/repo"),
        ("https://user:pw@github.com:443/owner/repo.git", "github.com/owner/repo"),
        ("ssh://git@example.org/a/b.git", "example.org/a/b"),
        ("weird", "(a remote is set)"),
        ("", None),
        (None, None),
    ],
)
def test_git_addresses_are_cut_down_to_host_and_project(url, shown):
    assert pa_where.repo_name_from_url(url) == shown


def test_a_clone_without_any_remote_says_so(account):
    make_project(account.live, remote=None)
    account.write_wsgi()
    code, text = account.run()
    assert "Pulls from:      (no remote)" in text


def test_changed_tracked_files_are_counted_and_untracked_ones_are_not(ready):
    (ready.live / "wsgi.py").write_text("application = 'edited'\n")
    (ready.live / "brand_new.txt").write_text("untracked")
    code, text = ready.run()
    assert "Changed files:   1 (\"git pull\" may refuse; do not force it)" in text


def test_a_folder_that_is_not_a_clone_is_said_so_and_the_only_advice_is_to_send_the_screen(account):
    make_project(account.live, clone=False)
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    code, text = account.run()
    assert "It is NOT a git clone (no .git folder), so \"git pull\" cannot update it." in text
    assert "This folder is not a git clone. Change nothing yet and send me this whole screen." in text
    assert "git pull\n" not in text.split("What is still to do")[1]


def test_a_broken_git_folder_is_still_a_clone_that_could_not_be_read(account):
    make_project(account.live, clone=False)
    (account.live / ".git").mkdir()  # an empty .git folder: git itself refuses to read it
    account.write_wsgi()
    code, text = account.run()
    assert "NOT a git clone" not in text
    assert "Latest change:   could not be read" in text and "Changed files:   could not be checked" in text


def test_a_folder_inside_a_repository_counts_as_a_clone(account):
    make_project(account.live)
    (account.live / "sub").mkdir()
    assert pa_where.describe_clone(account.live / "sub")["is_clone"] is True
    assert pa_where.describe_clone(account.home)["is_clone"] is False


def test_a_detached_head_and_a_very_long_commit_message_are_shown_sensibly(account):
    make_project(account.live, subject="x" * 300)
    git(account.live, "checkout", "-q", "--detach")
    info = pa_where.describe_clone(account.live)
    assert info["branch"] == "(no branch)" and len(info["subject"]) == 90 and info["commit"]


def test_when_git_cannot_be_read_it_is_not_called_a_non_clone(ready, monkeypatch):
    monkeypatch.setattr(pa_where, "run_git", lambda *args, **kwargs: None)
    code, text = ready.run()
    assert "NOT a git clone" not in text
    assert "Latest change:   could not be read" in text and "Changed files:   could not be checked" in text


def test_the_add_on_missing_means_an_older_code_and_git_pull_with_the_exact_command(account):
    make_project(account.live, version=None, layout=LAYOUT_WITHOUT)
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    code, text = account.run()
    assert "Offline add-on:  NOT there yet (this is the older code)" in text
    assert "(1) Bring the newest code into the live folder:" in text
    assert f"cd {account.live} && git pull" in text


def test_an_add_on_that_the_layout_does_not_load_asks_for_a_pull(account):
    make_project(account.live, layout=LAYOUT_WITHOUT)
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    code, text = account.run()
    assert "BUT the page layout does not load it yet" in text
    assert "(1) Bring the newest code into the live folder:" in text and f"cd {account.live} && git pull" in text


def test_an_add_on_older_than_the_check_folders_asks_for_a_pull_and_a_newer_one_does_not(account):
    make_project(account.live, version="0.2.0")
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    code, text = account.run()
    assert "the live folder is older" in text and f"cd {account.live} && git pull" in text
    (account.live / "blueprints" / "offline_sync" / "__init__.py").write_text(ADD_ON_INIT % "0.10.0")  # 0.10 is NEWER than 0.3
    code, text = account.run()
    assert "the live folder is older" not in text and "Bring the newest code" not in text


def test_a_live_folder_from_another_github_project_is_noticed_and_no_pull_is_suggested(account):
    make_project(account.live, version=None, layout=LAYOUT_WITHOUT, remote="https://github.com/owner/amsv6.git")
    make_venv(account.home / ".virtualenvs" / "ams")
    account.write_wsgi()
    code, text = account.run()
    assert "NOTE: your check folder pulls from github.com/owner/ams-turso, but this live folder pulls from github.com/owner/amsv6." in text
    assert "pulls from a different GitHub project" in text and "git pull\n" not in text.split("What is still to do")[1]


def test_an_add_on_file_without_a_version_shows_a_question_mark(account):
    make_project(account.live, version=None)
    (account.live / "blueprints" / "offline_sync").mkdir(parents=True)
    (account.live / "blueprints" / "offline_sync" / "__init__.py").write_text("MODULE_CONFIG = {}\n")
    assert pa_where.add_on_status(account.live) == {"present": True, "version": "?", "layout_wired": True}


def test_database_files_are_found_in_instance_and_in_the_folder_itself_and_at_most_five_are_shown(account):
    make_project(account.live, clone=False)
    (account.live / "root.db").write_bytes(b"1")
    (account.live / "instance" / "x.sqlite").write_bytes(b"22")
    (account.live / "instance" / "y.sqlite3").write_bytes(b"333")
    names = [path.name for path, _ in pa_where.database_files(account.live)]
    assert names == ["ahmed_cement_v44_fresh.db", "x.sqlite", "y.sqlite3", "root.db"]
    for number in range(8):
        (account.live / "instance" / f"more{number}.db").write_bytes(b"z")
    assert len(pa_where.database_files(account.live)) == 5


def test_only_the_five_biggest_parts_are_listed(account):
    make_project(account.live, clone=False)
    for number in range(8):
        (account.live / f"part{number}").mkdir()
        (account.live / f"part{number}" / "f.bin").write_bytes(b"x" * (number + 1) * 10_000)
    biggest = pa_where.disk_use(account.live)["biggest"]
    assert [name for name, _ in biggest] == ["instance", "part7", "part6", "part5", "part4"]


def test_the_database_file_and_the_biggest_parts_of_the_disk_are_shown(ready):
    (ready.live / "uploads").mkdir()
    (ready.live / "uploads" / "photo.jpg").write_bytes(b"p" * 5 * 1024 * 1024)
    code, text = ready.run()
    assert "Database file:   instance/ahmed_cement_v44_fresh.db   3.0 MB" in text
    line = next(line for line in text.splitlines() if "Disk used:" in line)
    assert "biggest: uploads 5.0 MB, instance 3.0 MB" in line  # biggest first


def test_disk_use_does_not_follow_links_and_stops_at_the_safety_limit(account, monkeypatch):
    make_project(account.live, clone=False)
    (account.live / "loop").symlink_to(account.live)  # a link back to itself must not loop
    (account.live / "bigfile").write_bytes(b"x" * 1000)
    (account.live / "link-to-file").symlink_to(account.live / "bigfile")  # a link is not a second copy of the file
    real = sum(p.stat().st_size for p in account.live.rglob("*") if p.is_file() and not p.is_symlink())
    assert pa_where.disk_use(account.live)["total"] == real
    monkeypatch.setattr(pa_where, "COUNT_LIMIT", 2)
    assert pa_where.disk_use(account.live)["stopped"] is True


# ----------------------------------------------------------- 3: virtualenvs ----
def test_virtualenvs_are_listed_with_python_flask_and_requests_and_the_right_one_is_marked(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "ams")
    make_venv(account.home / "other" / "venv", python="3.9.2", packages={"requests": "2.31.0"})
    account.write_wsgi()
    code, text = account.run()
    assert f"{account.home}/.virtualenvs/ams   Python 3.10.12   Flask 3.1.3   requests 2.34.2   <- holds what the ERP needs" in text
    assert f"{account.home}/other/venv   Python 3.9.2   no Flask   requests 2.31.0" in text
    assert "The live site most likely uses the marked one." in text


def test_requests_missing_gives_the_exact_pip_command_with_the_virtualenv_path(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "ams", packages={"flask": "3.1.3", "flask_sqlalchemy": "3.1.1"})
    account.write_wsgi()
    code, text = account.run()
    assert "requests MISSING" in text
    assert f"{account.home}/.virtualenvs/ams/bin/pip install 'requests>=2.31,<3'" in text
    assert "Install the one missing package into the live virtualenv (nothing else in it is changed):" in text
    assert "install -r" not in text  # never the whole requirements file: that could change other packages of the live site


def test_the_pip_bound_is_the_one_in_requirements_txt():
    lines = (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines()
    wanted = [line.split("#")[0].strip() for line in lines if line.lower().startswith("requests")]
    assert wanted == [pa_where.REQUESTS_SPEC]


def test_paths_with_spaces_are_quoted_so_the_commands_can_be_pasted(account):
    folder = account.home / "my site"
    make_project(folder, version=None, layout=LAYOUT_WITHOUT)
    make_venv(account.home / ".virtualenvs" / "my env", packages={"flask": "3.1.3", "flask_sqlalchemy": "3.1.1"})
    account.write_wsgi(wsgi_text(folder_expr=f'"{folder}"'))
    code, text = account.run()
    assert f"cd '{folder}' && git pull" in text
    assert f"'{account.home}/.virtualenvs/my env/bin/pip' install 'requests>=2.31,<3'" in text


def test_two_candidate_virtualenvs_mean_ask_the_web_tab(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "one", packages={"flask": "3.1.3", "flask_sqlalchemy": "3.1.1"})
    make_venv(account.home / ".virtualenvs" / "two", packages={"flask": "3.1.3", "flask_sqlalchemy": "3.1.1", "requests": "2.34.2"})
    account.write_wsgi()
    code, text = account.run()
    assert "More than one could be the live one." in text and "Read the Web tab line \"Virtualenv\"" in text


def test_no_virtualenv_with_flask_asks_for_the_web_tab_line(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "bare", packages={})
    account.write_wsgi()
    code, text = account.run()
    assert "Find the live virtualenv on the Web tab" in text


def test_a_virtualenv_inside_the_live_folder_is_found_too(account):
    make_project(account.live)
    (account.live / ".gitignore").write_text("venv/\n")
    make_venv(account.live / "venv")
    account.write_wsgi()
    code, text = account.run()
    assert f"{account.live}/venv   Python 3.10.12   Flask 3.1.3" in text


def test_package_folders_written_with_capital_letters_by_older_pip_are_still_recognised(account):
    path = account.home / ".virtualenvs" / "old-pip"
    make_venv(path, packages={"Flask": "2.0.1", "Flask_SQLAlchemy": "2.5.1", "Requests": "2.31.0"})
    found = pa_where.describe_virtualenv(path)
    assert (found["flask"], found["flask_sqlalchemy"], found["requests"]) == ("2.0.1", "2.5.1", "2.31.0")


def test_a_virtualenv_is_found_by_its_pyvenv_cfg_or_by_its_bin_python_and_in_each_usual_place(account):
    only_cfg = make_venv(account.home / ".virtualenvs" / "cfg-only")
    (only_cfg / "bin" / "python").unlink()
    only_bin = make_venv(account.home / ".virtualenvs" / "bin-only")
    (only_bin / "pyvenv.cfg").unlink()
    make_venv(account.home / "p1" / "venv")
    make_venv(account.home / "p2" / ".venv")
    make_project(account.live, clone=False)
    make_venv(account.live / "venv")
    make_venv(account.live / ".venv")
    (account.home / ".virtualenvs" / "not-a-venv").mkdir()
    found = {str(v["path"]) for v in pa_where.find_virtualenvs(account.home, account.live)}
    assert found == {str(account.home / p) for p in (".virtualenvs/cfg-only", ".virtualenvs/bin-only", "p1/venv", "p2/.venv", "ams/venv", "ams/.venv")}


def test_a_virtualenv_inside_a_live_folder_that_is_deeper_in_the_home_folder_is_found_too(account):
    deep = make_project(account.home / "sites" / "ams", clone=False)
    make_venv(deep / "venv")
    make_venv(deep / ".venv")
    found = {str(v["path"]) for v in pa_where.find_virtualenvs(account.home, deep)}
    assert found == {str(deep / "venv"), str(deep / ".venv")}
    assert pa_where.find_virtualenvs(account.home, None) == []  # without a live folder only the usual places are searched


def test_a_virtualenv_with_flask_alone_is_not_marked_as_holding_what_the_erp_needs(account):
    make_project(account.live)
    make_venv(account.home / ".virtualenvs" / "flask-only", packages={"flask": "3.1.3", "requests": "2.34.2"})
    make_venv(account.home / ".virtualenvs" / "sqlalchemy-only", packages={"flask_sqlalchemy": "3.1.1", "requests": "2.34.2"})
    make_venv(account.home / ".virtualenvs" / "both")
    account.write_wsgi()
    code, text = account.run()
    marked = [line for line in text.splitlines() if "<- holds what the ERP needs" in line]
    assert len(marked) == 1 and "/both " in marked[0]


def test_an_old_style_virtualenv_without_pyvenv_cfg_still_shows_its_python(account):
    path = account.home / ".virtualenvs" / "old"
    make_venv(path)
    (path / "pyvenv.cfg").unlink()
    found = pa_where.describe_virtualenv(path)
    assert found["python"] == "3.10" and found["flask"] == "3.1.3"


def test_the_virtualenv_tool_style_pyvenv_cfg_with_version_info_is_read(account):
    path = account.home / ".virtualenvs" / "tool"
    make_venv(path)
    (path / "pyvenv.cfg").write_text("home = /usr/bin\nversion_info = 3.11.4.final.0\n")
    assert pa_where.describe_virtualenv(path)["python"] == "3.11.4"


# ------------------------------------------------------------- all is well ----
def test_when_nothing_is_missing_it_says_so_and_suggests_no_commands(ready):
    code, text = ready.run()
    assert "Nothing is missing on the PythonAnywhere side." in text
    assert "What is still to do" not in text and "git pull" not in text.split("3. Virtualenvs")[1]


# ----------------------------------------------------------- read-only ----
def test_it_changes_nothing_at_all_not_even_git_s_own_index(ready):
    """A file touched after the commit makes `git status` want to refresh its cache: the tool must not let it."""
    tracked = ready.live / "wsgi.py"
    original = tracked.read_bytes()
    tracked.write_bytes(original)  # same words, new modification time: the git index is now out of date
    os.utime(tracked, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    before = ready.snapshot()
    assert any("/.git/index" in path for path in before)
    for extra in ((), ("--folder", str(ready.live))):
        assert ready.run(*extra)[0] == 0
    assert ready.snapshot() == before


# ----------------------------------------------------- never a secret ----
def test_redact_removes_anything_that_looks_like_a_token_or_a_database_address():
    text = f"x {FAKE_TOKEN} y {FAKE_URL} z"
    clean = pa_where.redact(text)
    assert FAKE_TOKEN not in clean and FAKE_URL not in clean and "****" in clean
    assert pa_where.redact("nothing secret here, eyJ short") == "nothing secret here, eyJ short"
    # a real token has three parts joined by dots: ALL of it goes, not only the first part
    whole = "eyJhbGciOiJFZERTQSIsInR5cCI6IkpXVCJ9.eyJhIjoicnciLCJpYXQiOjE3MDAwMDAwMDB9.c2lnbmF0dXJlLXBhcnQtb2YtdGhlLXRva2Vu"
    assert pa_where.redact(f"token={whole}!") == "token=****!"
    assert pa_where.redact("see https://my-db-someorg.aws-us-west-2.turso.io/v2/pipeline now") == "see **** now"
    assert pa_where.redact("see HTTPS://My-Db.TURSO.IO now") == "see **** now"
    assert pa_where.redact("pythonanywhere.com and github.com are fine") == "pythonanywhere.com and github.com are fine"


def test_a_secret_hidden_in_a_commit_message_or_a_folder_name_is_still_not_printed(account):
    make_project(account.live, subject=f"oops {FAKE_TOKEN} pasted")
    (account.live / FAKE_URL.replace("libsql://", "libsql:__")).mkdir()
    (account.live / ("big-" + FAKE_TOKEN)).write_bytes(b"x" * 4096)
    account.write_wsgi()
    code, text = account.run()
    assert code == 0 and FAKE_TOKEN not in text and "libsql://" not in text and "FAKE-secret" not in text


def test_an_unexpected_problem_is_reported_in_plain_words_exit_1_and_still_without_the_token(account, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError(f"something odd with {FAKE_TOKEN} inside")

    monkeypatch.setattr(pa_where, "build_report", explode)
    code, text = account.run()
    assert code == 1 and "Unexpected problem (RuntimeError)" in text and "FAIL - nothing was changed." in text
    assert FAKE_TOKEN not in text and "****" in text


def test_ctrl_c_stops_politely(account, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(pa_where, "build_report", interrupt)
    code, text = account.run()
    assert code == 1 and "You stopped it (Ctrl+C)." in text


# --------------------------------------------------- as a real script ----
def test_the_script_runs_on_its_own_from_another_folder_and_exits_0(ready, tmp_path):
    done = subprocess.run(
        [sys.executable, str(REPO / "tools" / "pa_where.py"), "--home", str(ready.home), "--wsgi", ready.wsgi_pattern],
        cwd=tmp_path, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"2. Your live folder:  {ready.live}" in done.stdout and "DONE" in done.stdout
    assert FAKE_TOKEN not in done.stdout + done.stderr


def test_help_works(tmp_path):
    done = subprocess.run([sys.executable, str(REPO / "tools" / "pa_where.py"), "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "--folder" in done.stdout


def test_the_tool_needs_nothing_but_python_itself():
    """No virtualenv is switched on when this runs on PythonAnywhere: it must not import Flask, requests or the add-on."""
    tree = ast.parse((REPO / "tools" / "pa_where.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add((node.module or "").split(".")[0])
    stdlib = getattr(sys, "stdlib_module_names", None)
    if stdlib is None:
        pytest.skip("needs Python 3.10+ to list the standard library")
    assert imported - {"__future__"} <= set(stdlib), imported - set(stdlib)
