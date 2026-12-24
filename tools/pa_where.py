#!/usr/bin/env python3
"""Where is my live site on PythonAnywhere, and is it ready for the offline add-on?  READ-ONLY.

Run it in a PythonAnywhere Bash console, from the folder where you keep a copy of this project
(for example the check folder).  No virtualenv is needed: it uses only what Python itself comes with.

    cd ~/ams-check
    python3 tools/pa_where.py

It finds, and shows in plain words:

    1  the web app's start-up file (the "WSGI configuration file") and the folder it starts the app from
       - and whether the two Turso settings are in that file (it says set / not set, never the values)
    2  that live folder: which GitHub project it pulls from, its latest change, whether the offline
       add-on is already there, the database file, and what uses the disk
    3  the virtualenvs (the app's box of Python packages) and which of them hold Flask and requests

and then the exact commands for what is still to do.

It only LOOKS.  It changes nothing, installs nothing, contacts nobody (no network) and never shows a
password, a token or an address.  It ends with DONE (exit code 0) or FAIL (exit code 1).
"""
from __future__ import annotations

import argparse
import ast
import glob
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WSGI_GLOB = "/var/www/*wsgi*.py"
ENV_URL, ENV_TOKEN = "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"
REQUESTS_SPEC = "requests>=2.31,<3"  # the same bound as requirements.txt (a test compares the two)
GIT_TIMEOUT = 30
COUNT_LIMIT = 300_000  # files looked at when adding up the disk use (a safety stop, not a real limit)
PROJECT_MARKS = ("wsgi.py", "app.py", "flask_app.py", "requirements.txt", "blueprints", "app")
# Last line of defence for everything printed: a token (three parts joined by dots, like every Turso token),
# a libsql:// address, and the https:// form of a Turso address.
SECRET_LOOKING = re.compile(r"(eyJ[A-Za-z0-9_\-.]{12,}|libsql://\S+|https?://\S*\.turso\.io\S*)", re.IGNORECASE)


# ------------------------------------------------------------ small helpers ----
def redact(text: str) -> str:
    """Whatever happens, a token-looking text or a database address is never printed."""
    return SECRET_LOOKING.sub("****", text)


def human_bytes(number: float) -> str:
    if number < 1024:
        return f"{number:,.0f} bytes"
    for unit in ("KB", "MB", "GB"):
        number /= 1024
        if number < 1024 or unit == "GB":
            return f"{number:,.1f} {unit}"
    return f"{number:,.1f} GB"  # pragma: no cover


def quote(path) -> str:
    return shlex.quote(str(path))


def expand(text: str, home: Path) -> Path:
    """'~/ams' -> <home>/ams  (the home folder is a parameter so a test can use a fake one)."""
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    return Path(text)


# ------------------------------------------------------- 1: the WSGI file ----
def find_wsgi_files(pattern: str) -> list:
    return sorted(Path(p) for p in glob.glob(pattern) if os.path.isfile(p))


def string_literals(text: str) -> list:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return re.findall(r"""['"]([^'"\r\n]{1,300})['"]""", text)  # not valid Python: still find the quoted words
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def looks_like_a_project(folder: Path) -> bool:
    if "site-packages" in str(folder):  # a virtualenv's package folder is mentioned in many WSGI files: never the project
        return False
    return any((folder / mark).exists() for mark in PROJECT_MARKS)


def folders_named_in(text: str, home: Path, include_home: bool = False) -> list:
    """The existing project folders that the WSGI file mentions (only folders that exist are ever returned).

    The home folder itself counts only when ``include_home`` is set: a WSGI file often mentions home
    for something else, so the caller asks a second time (home allowed) only when nothing else was
    found.  That is how a project checked out straight into home (``project_home = "/home/me"``) is
    recognised as the live folder (found on the owner's real account, 2026-12-24).
    """
    found = []
    for raw in string_literals(text):
        raw = raw.strip()
        if not raw or len(raw) > 300 or "\x00" in raw or not raw.startswith(("/", "~")):
            continue
        folder = expand(raw, home)
        try:
            if folder.is_file() and folder.suffix == ".py":
                folder = folder.parent  # e.g. exec(open("/home/me/ams/wsgi.py").read())
            if folder.is_dir() and (include_home or folder != home) and looks_like_a_project(folder) and folder not in found:
                found.append(folder)
        except OSError:
            continue
    return found


def _environ_name(node):
    """'os.environ["X"]' or 'environ["X"]' -> "X" (else None)."""
    if isinstance(node, ast.Subscript):
        base = node.value
        is_environ = (isinstance(base, ast.Attribute) and base.attr == "environ") or (isinstance(base, ast.Name) and base.id == "environ")
        key = node.slice
        if is_environ and isinstance(key, ast.Constant) and isinstance(key.value, str):
            return key.value
    return None


def _settings_from_code(tree) -> dict:
    """name -> ('text', value) | ('formula', None), for the two Turso names, from the code of the WSGI file."""
    found = {}

    def remember(name, value_node):
        if name in (ENV_URL, ENV_TOKEN):
            if isinstance(value_node, ast.Constant) and isinstance(value_node.value, str):
                found[name] = ("text", value_node.value)
            else:
                found[name] = ("formula", None)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                remember(_environ_name(target), node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            first = node.args[0] if node.args else None
            if node.func.attr == "setdefault" and len(node.args) >= 2 and isinstance(first, ast.Constant):  # (os.putenv does not fill os.environ)
                remember(first.value, node.args[1])
            elif node.func.attr == "update" and node.args and isinstance(first, ast.Dict):
                for key, value in zip(first.keys, first.values):
                    if isinstance(key, ast.Constant):
                        remember(key.value, value)
    return found


def _settings_from_lines(text: str) -> dict:
    """The same for a file that is not valid Python: look at the lines (comment lines are skipped)."""
    found = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for name in (ENV_URL, ENV_TOKEN):
            if name in line:
                quoted = re.search(r"""=\s*[ur]?['"]([^'"]*)['"]""", line)
                found[name] = ("text", quoted.group(1)) if quoted else ("formula", None)
    return found


def turso_settings_in(text: str) -> dict:
    """What the WSGI file does about the two Turso settings.  Values are classified, NEVER returned.

    ``{"url": state, "token": state, "url_scheme_ok": bool|None, "token_length": int|None,
    "loads_dotenv": bool, "only_in_comments": bool}``  with state = missing | empty | set | formula.
    """
    try:
        found = _settings_from_code(ast.parse(text))
    except (SyntaxError, ValueError):
        found = _settings_from_lines(text)

    def state(name):
        if name not in found:
            return "missing"
        kind, value = found[name]
        if kind == "formula":
            return "formula"
        return "set" if value.strip().strip("'\"").strip() else "empty"

    url_value = found.get(ENV_URL, ("formula", None))[1]
    token_value = found.get(ENV_TOKEN, ("formula", None))[1]
    commented = any(line.lstrip().startswith("#") and (ENV_URL in line or ENV_TOKEN in line) for line in text.splitlines())
    return {
        "url": state(ENV_URL),
        "token": state(ENV_TOKEN),
        "url_scheme_ok": None if url_value is None else url_value.strip().strip("'\"").strip().lower().startswith(("libsql://", "https://")),
        "token_length": None if token_value is None else len(token_value.strip().strip("'\"").strip()),
        "loads_dotenv": "load_dotenv" in text or "dotenv" in text,
        "only_in_comments": commented and ENV_URL not in found and ENV_TOKEN not in found,
    }


# ---------------------------------------------------- 2: the live folder ----
def run_git(folder: Path, *args) -> str | None:
    """One read-only git question.  None when git is missing, slow or says no."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}  # never ask, never write (not even the index cache)
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT, env=env, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def repo_name_from_url(url: str | None) -> str | None:
    """'https://user:SECRET@github.com/owner/repo.git' -> 'github.com/owner/repo' (the password part is dropped)."""
    if not url:
        return None
    url = url.strip()
    scp = re.match(r"^[\w.\-]+@([\w.\-]+):(.+)$", url)  # git@github.com:owner/repo.git
    if scp:
        host, path = scp.groups()
    else:
        parsed = re.match(r"^[a-zA-Z][\w+.\-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.*)$", url)
        if not parsed:
            return "(a remote is set)"
        host, path = parsed.groups()
    path = re.sub(r"\.git$", "", path.strip("/"))
    return f"{host}/{path}"


def describe_clone(folder: Path) -> dict:
    """Is this folder a git clone, and what is in it?  (No network.)"""
    inside = run_git(folder, "rev-parse", "--is-inside-work-tree")
    if not (folder / ".git").exists() and inside != "true":
        return {"is_clone": False}
    # From here on it IS a clone; whatever git cannot tell (git missing, a slow disk) shows as "could not be read".
    log = run_git(folder, "log", "-1", "--format=%h%x09%ad%x09%s", "--date=short") or ""
    short, _, rest = log.partition("\t")
    date, _, subject = rest.partition("\t")
    changed = run_git(folder, "status", "--porcelain", "--untracked-files=no")
    return {
        "is_clone": True,
        "branch": run_git(folder, "branch", "--show-current") or "(no branch)",
        "commit": short, "date": date, "subject": subject[:90],
        "changed": None if changed is None else len([line for line in changed.splitlines() if line.strip()]),
        "repo": repo_name_from_url(run_git(folder, "config", "--get", "remote.origin.url")),
    }  # fmt: skip


def add_on_status(folder: Path) -> dict:
    init = folder / "blueprints" / "offline_sync" / "__init__.py"
    layout = folder / "templates" / "layout.html"
    version = None
    if init.is_file():
        match = re.search(r"""["']version["']\s*:\s*["']([^"']+)["']""", init.read_text(encoding="utf-8", errors="replace"))
        version = match.group(1) if match else "?"
    wired = None
    if layout.is_file():
        wired = "offline_sync/head.html" in layout.read_text(encoding="utf-8", errors="replace")
    return {"present": init.is_file(), "version": version, "layout_wired": wired}


def database_files(folder: Path) -> list:
    found = []
    for pattern in ("instance/*.db", "instance/*.sqlite", "instance/*.sqlite3", "*.db"):
        for path in sorted(folder.glob(pattern)):
            if path.is_file():
                found.append((path, path.stat().st_size))
    return found[:5]


def disk_use(folder: Path) -> dict:
    """Total size of the folder and its biggest parts (symbolic links are not followed)."""
    sizes, counted, stopped = {}, 0, False

    def walk(path, top):
        nonlocal counted, stopped
        try:
            entries = list(os.scandir(path))
        except OSError:
            return
        for entry in entries:
            if stopped:
                return
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    walk(entry.path, top if top else entry.name)
                else:
                    counted += 1
                    if counted > COUNT_LIMIT:
                        stopped = True
                        return
                    sizes[top or entry.name] = sizes.get(top or entry.name, 0) + entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue

    walk(str(folder), "")
    ordered = sorted(sizes.items(), key=lambda item: -item[1])
    return {"total": sum(sizes.values()), "biggest": ordered[:5], "stopped": stopped}


# ------------------------------------------------------ 3: virtualenvs ----
def _normal(name: str) -> str:
    return name.lower().replace("-", "_").replace(".", "_")


def describe_virtualenv(path: Path) -> dict:
    packages = {}
    for lib in sorted(path.glob("lib*/python3*/site-packages")):
        for info in lib.glob("*.dist-info"):
            name, _, version = info.name[: -len(".dist-info")].rpartition("-")
            if name:
                packages[_normal(name)] = version
    python = None
    cfg = path / "pyvenv.cfg"
    if cfg.is_file():
        match = re.search(r"^version(?:_info)?\s*=\s*(\d+\.\d+(?:\.\d+)?)", cfg.read_text(encoding="utf-8", errors="replace"), re.M)
        python = match.group(1) if match else None
    if python is None:
        for lib in sorted(path.glob("lib*/python3*")):
            python = lib.name.replace("python", "")
    return {
        "path": path, "python": python, "flask": packages.get("flask"),
        "flask_sqlalchemy": packages.get("flask_sqlalchemy"), "requests": packages.get("requests"),
    }  # fmt: skip


def find_virtualenvs(home: Path, folder: Path | None) -> list:
    candidates = []
    patterns = [home / ".virtualenvs" / "*", home / "*" / "venv", home / "*" / ".venv"]
    if folder is not None:
        patterns += [folder / "venv", folder / ".venv"]
    for pattern in patterns:
        for path in sorted(glob.glob(str(pattern))):
            path = Path(path)
            if path.is_dir() and ((path / "pyvenv.cfg").is_file() or (path / "bin" / "python").exists()) and path not in candidates:
                candidates.append(path)
    return [describe_virtualenv(path) for path in candidates]


# ----------------------------------------------------------- the report ----
def build_report(home: Path, wsgi_pattern: str, folder_option: Path | None) -> dict:
    scanned = []  # (path, text or None, error or None) in the order the files were found
    for path in find_wsgi_files(wsgi_pattern):
        try:
            scanned.append((path, path.read_text(encoding="utf-8", errors="replace"), None))
        except OSError as exc:  # e.g. no permission: say so instead of stopping
            scanned.append((path, None, exc.strerror or type(exc).__name__))
    wsgi = []
    for path, text, error in scanned:
        if error:
            wsgi.append({"path": path, "unreadable": error, "folders": [], "turso": None})
        else:
            wsgi.append({"path": path, "folders": folders_named_in(text, home), "turso": turso_settings_in(text)})
    if not any(item["folders"] for item in wsgi):
        # Nothing else was named: ask again with the home folder allowed (project_home = "/home/me").
        for item, (_path, text, _error) in zip(wsgi, scanned):
            if text is not None:
                item["folders"] = folders_named_in(text, home, include_home=True)
    live = folder_option
    if live is None:
        for item in wsgi:
            if item["folders"]:
                live = item["folders"][0]
                break
    own = describe_clone(ROOT)
    report = {"home": home, "wsgi": wsgi, "live": live, "own": own, "own_version": add_on_status(ROOT)["version"]}
    if live is not None:
        report.update(clone=describe_clone(live), add_on=add_on_status(live), databases=database_files(live), disk=disk_use(live))
    report["venvs"] = find_virtualenvs(home, live)
    return report


def pick_live_venvs(venvs) -> list:
    """The virtualenvs that hold what the ERP needs (Flask and Flask-SQLAlchemy)."""
    return [v for v in venvs if v["flask"] and v["flask_sqlalchemy"]]


def render(report: dict) -> list:
    lines = ["AMS - where is my live site?   (read-only: it changes nothing and never shows a secret)", ""]
    home, wsgi, live = report["home"], report["wsgi"], report["live"]

    # 1 -------------------------------------------------------------------
    lines.append("1. The web app's start-up file (on the Web tab: \"WSGI configuration file\")")
    if not wsgi:
        lines += ["   Not found here. Run this on PythonAnywhere, in a Bash console of your own account.", ""]
    for item in wsgi:
        lines.append(f"   {item['path']}")
        if item.get("unreadable"):
            lines += [f"   It could not be read ({item['unreadable']}).", ""]
            continue
        if item["folders"]:
            lines.append("   It starts the app from:  " + ", ".join(str(f) for f in item["folders"]))
        else:
            lines.append("   I could not see which folder it starts the app from (no existing project folder is named in it).")
        t = item["turso"]
        if t["url"] == "set":
            lines.append("   Turso address:  set" + ("" if t["url_scheme_ok"] else "  - BUT it does not start with libsql:// - check it"))
        else:
            lines.append(f"   Turso address:  {_state_words(t['url'])}")
        if t["token"] == "set":
            lines.append(f"   Turso token:    set ({t['token_length']} characters)")
        else:
            lines.append(f"   Turso token:    {_state_words(t['token'])}")
        if t["only_in_comments"]:
            lines.append("   (the names appear only in lines that start with #, which do nothing)")
        if t["loads_dotenv"]:
            lines.append("   (the file loads a .env file; what is inside it is not read here)")
        lines.append("")

    # 2 -------------------------------------------------------------------
    if live is None:
        lines += ["2. Your live folder", "   Not known yet (see 1).", ""]
    else:
        clone, add_on = report["clone"], report["add_on"]
        lines.append(f"2. Your live folder:  {live}")
        if clone["is_clone"]:
            lines.append(f"   Pulls from:      {clone['repo'] or '(no remote)'}   (branch {clone['branch']})")
            if clone["commit"]:
                lines.append(f"   Latest change:   {clone['date']}  {clone['commit']}  {clone['subject']}")
            else:
                lines.append("   Latest change:   could not be read")
            if clone["changed"] is None:
                lines.append("   Changed files:   could not be checked")
            elif clone["changed"]:
                lines.append(f"   Changed files:   {clone['changed']} (\"git pull\" may refuse; do not force it)")
            else:
                lines.append("   Changed files:   none, so \"git pull\" can run")
        else:
            lines.append("   It is NOT a git clone (no .git folder), so \"git pull\" cannot update it.")
        if add_on["present"]:
            note = "; the page layout loads it" if add_on["layout_wired"] else ("" if add_on["layout_wired"] is None else "  - BUT the page layout does not load it yet")
            old = _older(report)
            lines.append(f"   Offline add-on:  there (version {add_on['version']}{note})" if not note.startswith("  -") else f"   Offline add-on:  there (version {add_on['version']}){note}")
            if old:
                lines.append(f"                    (your check folder has version {report['own_version']}: the live folder is older)")
        else:
            lines.append("   Offline add-on:  NOT there yet (this is the older code)")
        for path, size in report["databases"]:
            lines.append(f"   Database file:   {path.relative_to(live) if live in path.parents else path}   {human_bytes(size)}")
        disk = report["disk"]
        parts = ", ".join(f"{name} {human_bytes(size)}" for name, size in disk["biggest"])
        lines.append(f"   Disk used:       {human_bytes(disk['total'])}" + (" (counting stopped early)" if disk["stopped"] else "") + (f"   (biggest: {parts})" if parts else ""))
        if _other_project(report):
            lines.append(f"   NOTE: your check folder pulls from {report['own']['repo']}, but this live folder pulls from {clone['repo']}. The offline add-on comes from the first one.")
        lines.append("")

    # 3 -------------------------------------------------------------------
    lines.append("3. Virtualenvs (the app's box of Python packages; on the Web tab: \"Virtualenv\")")
    venvs, likely = report["venvs"], pick_live_venvs(report["venvs"])
    if not venvs:
        lines.append("   None found in the usual places.")
    for venv in venvs:
        flask = f"Flask {venv['flask']}" if venv["flask"] else "no Flask"
        requests = f"requests {venv['requests']}" if venv["requests"] else "requests MISSING"
        mark = "   <- holds what the ERP needs" if venv in likely else ""
        lines.append(f"   {venv['path']}   Python {venv['python'] or '?'}   {flask}   {requests}{mark}")
    if len(likely) == 1:
        lines.append("   The live site most likely uses the marked one. The Web tab line \"Virtualenv\" says for sure.")
    elif len(likely) > 1:
        lines.append("   More than one could be the live one. The Web tab line \"Virtualenv\" says which.")
    lines.append("")

    # what next ------------------------------------------------------------
    steps = _next_steps(report, likely)
    lines.append("What is still to do:" if steps else "Nothing is missing on the PythonAnywhere side.")
    for number, (words, command) in enumerate(steps, 1):
        lines.append(f"   ({number}) {words}")
        for extra in command:
            lines.append(f"         {extra}")
    lines += ["", "DONE - read only, nothing was changed."]
    return lines


def _version_tuple(text) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", text or "")[:4])


def _older(report: dict) -> bool:
    """The add-on in the live folder is older than the one in the check folder you ran this from."""
    mine, own = report["add_on"]["version"], report["own_version"]
    return bool(mine and own and _version_tuple(mine) < _version_tuple(own))


def _other_project(report: dict) -> bool:
    mine, own = report["clone"], report["own"]
    return bool(mine["is_clone"] and own["is_clone"] and mine["repo"] and own["repo"] and mine["repo"] != own["repo"])


def _state_words(state: str) -> str:
    return {"missing": "NOT set in this file", "empty": "in the file but EMPTY", "formula": "set by a formula (its value is not read here)"}.get(state, state)


def _next_steps(report: dict, likely: list) -> list:
    steps, live = [], report["live"]
    if live is None:
        return [("Tell me which folder the Web tab shows under \"Source code\" (the folder is enough, nothing else).", [])]
    clone, add_on = report["clone"], report["add_on"]
    if not clone["is_clone"]:
        steps.append(("This folder is not a git clone. Change nothing yet and send me this whole screen.", []))
    elif _other_project(report):
        steps.append((
            "The live folder pulls from a different GitHub project than your check folder, so \"git pull\" would not bring the add-on. "
            "Change nothing yet and send me this whole screen.", [],
        ))  # fmt: skip
    elif not add_on["present"] or add_on["layout_wired"] is False or _older(report):
        steps.append(("Bring the newest code into the live folder:", [f"cd {quote(live)} && git pull"]))
    if len(likely) == 1 and not likely[0]["requests"]:
        steps.append((
            "Install the one missing package into the live virtualenv (nothing else in it is changed):",
            [f"{quote(likely[0]['path'] / 'bin' / 'pip')} install {quote(REQUESTS_SPEC)}"],
        ))  # fmt: skip
    elif not likely:
        steps.append(("Find the live virtualenv on the Web tab (line \"Virtualenv\") and send me its path.", []))
    elif len(likely) > 1:
        steps.append(("Read the Web tab line \"Virtualenv\" and send me it; then I give the exact install command.", []))
    for item in report["wsgi"]:
        t = item["turso"]
        if t is not None and (t["url"] != "set" or t["token"] != "set"):
            steps.append(("Add the two Turso lines to the WSGI file (Web tab, WSGI configuration file); the checklist shows where.", []))
            break
    if steps:
        steps.append(("Press Reload on the Web tab, then run this tool again.", []))
    return steps


# ------------------------------------------------------------------- main ----
def main(argv=None, stdout=None) -> int:
    parser = argparse.ArgumentParser(description="Find your live site on PythonAnywhere (see the top of this file).")
    parser.add_argument("--home", default=str(Path.home()), help=argparse.SUPPRESS)
    parser.add_argument("--wsgi", default=DEFAULT_WSGI_GLOB, help=argparse.SUPPRESS)
    parser.add_argument("--folder", help="look at this folder instead of the one the WSGI file names")
    args = parser.parse_args(argv)
    out = stdout or sys.stdout
    try:
        report = build_report(Path(args.home), args.wsgi, Path(args.folder).expanduser() if args.folder else None)
        for line in render(report):
            print(redact(line), file=out, flush=True)
        return 0
    except KeyboardInterrupt:
        print("\nYou stopped it (Ctrl+C).\n\nFAIL - nothing was changed.", file=out)
        return 1
    except Exception as exc:  # a bug or something unforeseen
        print(redact(f"\nUnexpected problem ({type(exc).__name__}): {str(exc)[:200]}\nPlease send me this whole output.\n\nFAIL - nothing was changed."), file=out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
