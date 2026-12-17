#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Two-stage entry file.

Setup copies this file to the vault root under the entry file's name and
fills ``CONFIG`` (names, the oldest Python allowed, the smallest valid hook
answer of each client, the Italian messages). It holds no machine path: the
vault is the folder this file sits in.

Stage one runs on very old Python versions too (no engine import, only the
long-standing part of the standard library, conservative syntax). It reads
the interpreter registered at installation from the vault's workspace and
hands the call over to it; when that interpreter is missing or too old it
says what to do, in Italian, or, called as a hook, gives the client's
smallest valid answer. Stage two (the registered interpreter) loads the
active engine version and runs the command.

Stage one carries its own copy of the vault identity rule and the paths;
``tests/test_entry.py`` checks them against ``engine.paths`` and
``engine.clients.spec`` (the compatibility test).
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Nothing from the vault folder may shadow a standard module (a Python older
# than 3.11 puts the script's folder first even with -I).
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != HERE]

import hashlib  # noqa: E402
import json  # noqa: E402
import unicodedata  # noqa: E402

CONFIG = None  # filled in by setup

ENTRY = os.path.join(HERE, os.path.basename(__file__))


# ---------------------------------------------------------------------------
# the machine area and the vault identity (same rules as engine.paths)
# ---------------------------------------------------------------------------
def current_platform():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "other"


def machine_root(environ, platform):
    override = environ.get(CONFIG["env_home"])
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if platform == "windows":
        home = environ.get("USERPROFILE") or os.path.expanduser("~")
        base = environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, CONFIG["machine_dir"])
    home = environ.get("HOME") or os.path.expanduser("~")
    if platform == "macos":
        return os.path.join(home, "Library", "Application Support", CONFIG["machine_dir"])
    base = environ.get("XDG_DATA_HOME")
    if not base or not os.path.isabs(base):
        base = os.path.join(home, ".local", "share")
    return os.path.join(base, CONFIG["machine_dir"])


def is_case_insensitive(path):
    current = os.path.abspath(path)
    while True:
        name = os.path.basename(current)
        swapped = name.swapcase()
        if swapped != name and os.path.lexists(current):
            probe = os.path.join(os.path.dirname(current), swapped)
            try:
                return os.path.samestat(os.lstat(probe), os.lstat(current))
            except OSError:
                return False
        parent = os.path.dirname(current)
        if parent == current:
            return current_platform() in ("macos", "windows")
        current = parent


def vault_identity(vault):
    real = os.path.realpath(vault)
    ident = unicodedata.normalize("NFC", real)
    return ident.casefold() if is_case_insensitive(real) else ident


def vault_digest(vault):
    return hashlib.sha256(vault_identity(vault).encode("utf-8")).hexdigest()[:CONFIG["digest_length"]]


def workspace_root(vault, environ=None):
    env = os.environ if environ is None else environ
    return os.path.join(machine_root(env, current_platform()), CONFIG["vaults_dir"], vault_digest(vault))


def minimal_answer(client):
    """The client's smallest valid hook answer ("" when nothing is written)."""
    return CONFIG["minimal"].get(client, "")


# ---------------------------------------------------------------------------
# the registered interpreter
# ---------------------------------------------------------------------------
def registered_interpreter(workspace):
    """Path of the registered interpreter, or None (no record, unreadable,
    or a format this stage does not know)."""
    try:
        with open(os.path.join(workspace, CONFIG["interpreter_file"]), "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get(CONFIG["format_field"]) != CONFIG["interpreter_format"]:
        return None
    path = data.get("path")
    return path if isinstance(path, str) and os.path.isabs(path) else None


def usable(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def same_file(first, second):
    try:
        return bool(first) and bool(second) and os.path.samefile(first, second)
    except OSError:
        return False


def version_ok():
    return tuple(sys.version_info[:2]) >= tuple(CONFIG["minimum"])


def say(key, **params):
    text = CONFIG["messages"][key].format(**params)
    stream = getattr(sys.stderr, "buffer", None)
    if stream is not None:
        stream.write((text + "\n").encode("utf-8"))
        stream.flush()
    else:
        sys.stderr.write(text + "\n")


def answer_minimal(argv):
    """A hook call that cannot reach the engine: the smallest valid answer."""
    text = minimal_answer(argv[1] if len(argv) > 1 else "")
    if text:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
    return 0


def minimum_text():
    return ".".join(str(n) for n in CONFIG["minimum"])


# ---------------------------------------------------------------------------
# stage two
# ---------------------------------------------------------------------------
def active_engine():
    """Folder of the active engine version, or None."""
    engine_dir = os.path.join(HERE, CONFIG["system_dir"], CONFIG["engine_dir"])
    try:
        with open(os.path.join(engine_dir, CONFIG["active"]), "rb") as handle:
            version = handle.read().decode("utf-8").strip()
    except (OSError, ValueError):
        return None
    if not version or version in (".", "..") or "/" in version or "\\" in version:
        return None
    root = os.path.join(engine_dir, version)
    return root if os.path.isdir(os.path.join(root, "engine")) else None


def stage_two(argv, workspace):
    is_event = bool(argv) and argv[0] == CONFIG["event_word"]
    root = active_engine()
    if root is None:
        if is_event:
            return answer_minimal(argv)
        engine_dir = os.path.join(HERE, CONFIG["system_dir"], CONFIG["engine_dir"])
        if not os.path.isdir(engine_dir):
            # a vault cloned or copied from another computer: the engine
            # never travels with it, so only the package can install it
            say("engine_absent", vault=HERE)
        else:
            say("engine_missing", vault=HERE)
        return CONFIG["exit_error"]
    sys.pycache_prefix = os.path.join(workspace, CONFIG["pycache_dir"])
    sys.path.insert(0, root)
    word = argv[0] if argv else ""
    route = CONFIG["routes"].get(word)
    if route is None:
        module_name, args = CONFIG["default_route"], ["--vault", HERE] + list(argv)
    else:
        module_name, args = route[0], ["--vault", HERE] + list(route[1]) + list(argv[1:])
    try:
        import importlib
        module = importlib.import_module(module_name)
    except Exception:  # noqa: BLE001 - the engine cannot be loaded
        if is_event:
            return answer_minimal(argv)
        say("engine_missing", vault=HERE)
        return CONFIG["exit_error"]
    return module.main(args)


# ---------------------------------------------------------------------------
# stage one
# ---------------------------------------------------------------------------
def main(argv):
    is_event = bool(argv) and argv[0] == CONFIG["event_word"]
    workspace = workspace_root(HERE)
    handed_over = os.environ.pop(CONFIG["env_handoff"], None) is not None
    registered = registered_interpreter(workspace)
    if registered and not handed_over and not same_file(registered, sys.executable):
        if usable(registered):
            os.environ[CONFIG["env_handoff"]] = "1"
            try:
                os.execv(registered, [registered, "-I", ENTRY] + list(argv))
            except OSError:
                os.environ.pop(CONFIG["env_handoff"], None)
        # the registered interpreter is gone. Hooks and the repair
        # commands go on with this Python when it is new enough.
        if is_event:
            return stage_two(argv, workspace) if version_ok() else answer_minimal(argv)
        if not (version_ok() and argv and argv[0] in CONFIG["repair_words"]):
            say("interpreter_missing", path=registered, minimum=minimum_text(), entry=CONFIG["entry_file"])
            return CONFIG["exit_error"]
        if argv[0] in CONFIG.get("stand_in_words", ()):
            found = ".".join(str(n) for n in sys.version_info[:3])
            say("stand_in", path=registered, found=found, entry=CONFIG["entry_file"])
    if not version_ok():
        if is_event:
            return answer_minimal(argv)
        found = ".".join(str(n) for n in sys.version_info[:3])
        say("python_too_old", found=found, minimum=minimum_text(), entry=CONFIG["entry_file"])
        return CONFIG["exit_error"]
    return stage_two(argv, workspace)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
