"""Health report: the core and the
detailed report.

Layer 4. The core says: the installed version; a half-finished
installation or upgrade (first, when there is one); per client, the hook
registrations and the last event; whether the registered interpreter still
exists; the memory files against their caps, measured the way the
opening measures them (``context`` and the ``memory`` modules). The
detailed report (:func:`full`) adds the hooks' errors and counts, what
each opening output shows of each file, the index's findings, the
rules' pairing, receipts and sessions, lessons, knowledge notes, the
request folder, backups, the contradiction scan, version control and the
vault's other copies. Every check runs on its own: one that fails, or can
only take a fallback, says "unknown", never "healthy", and
the report goes on. Nothing is written, refreshed or fixed.

It also defines what counts as one of our hook handlers (its command runs
the vault's entry file with ``event <client>``), and reads Codex's own
settings (writable folders, hook approvals: read only); setup shares both.
"""

from __future__ import annotations

import datetime
import fnmatch
import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from engine import formats, fsio, lang, naming, paths, records, release, renames, session, settings
from engine.clients import spec
from engine.lang import health_words, install_words, upgrade_words
from engine.memory import card as cards
from engine.memory import rules as rules_mod
from engine.memory import topics as topics_mod
from engine.settings import Notice

OK = "ok"
WARNING = "warning"
PROBLEM = "problem"
UNKNOWN = "unknown"
_ORDER = {PROBLEM: 0, WARNING: 1, UNKNOWN: 2, OK: 3}  # boundaries: number-ok


# ---------------------------------------------------------------------------
# our hook handlers (shared with setup)
# ---------------------------------------------------------------------------
_DOUBLE_QUOTE_ESCAPED = '\\"$`'  # what the client's shell unescapes inside double quotes


def quote_word(value: str) -> str:
    """One word in double quotes for the client's shell (sh): ``\\``,
    ``"``, ``$`` and the back quote escaped; spaces and emoji stay."""
    return '"' + "".join("\\" + ch if ch in _DOUBLE_QUOTE_ESCAPED else ch for ch in value) + '"'


def split_command(text: str) -> list[str]:
    """The words of a command line as the client's shell reads them: the
    inverse of :func:`quote_word` (double quotes with their escapes), single
    quotes, a backslash outside quotes. ValueError for an unclosed quote."""
    words: list[str] = []
    word: list[str] = []
    started, i = False, 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            started, i = True, i + 1
            while i < len(text) and text[i] != '"':
                if text[i] == "\\" and i + 1 < len(text) and text[i + 1] in _DOUBLE_QUOTE_ESCAPED:
                    i += 1
                word.append(text[i])
                i += 1
            if i >= len(text):
                raise ValueError("unclosed double quote")
            i += 1
        elif ch == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ValueError("unclosed single quote")
            word.append(text[i + 1:end])
            started, i = True, end + 1
        elif ch.isspace():
            if started:
                words.append("".join(word))
                word, started = [], False
            i += 1
        elif ch == "\\" and i + 1 < len(text):
            word.append(text[i + 1])
            started, i = True, i + 2
        else:
            word.append(ch)
            started, i = True, i + 1
    if started:
        words.append("".join(word))
    return words


def command_words(handler: Any) -> Optional[list[str]]:
    if not isinstance(handler, dict) or not isinstance(handler.get("command"), str):
        return None
    try:
        return split_command(handler["command"])
    except ValueError:
        return None


def _entry_index(words: list[str], client: str) -> Optional[int]:
    for i in range(len(words) - 2):
        if os.path.basename(words[i]) == naming.ENTRY_FILE and words[i + 1] == spec.ENTRY_EVENT_WORD \
                and words[i + 2] == client:
            return i
    return None


def is_our_handler(handler: Any, client: str) -> bool:
    """A handler setup wrote: its command runs ``<entry file> event <client>``."""
    words = command_words(handler)
    return words is not None and _entry_index(words, client) is not None


def registry_handlers(document: Any, client: str) -> Optional[list[tuple[str, Optional[str], Any]]]:
    """(event, matcher, handler) of every handler in a client's hook registry
    document, in file order; None when the document is not in the client's
    shape (``HookProtocol.registry_shape``). Claude Code: ``{"hooks":
    {event: [matcher groups]}}``. Antigravity: ``{name: {event: [...]}}``,
    matcher groups for the tool events, plain handler lists otherwise; a
    value that is not a list (``enabled``) and a top-level value that is
    not an object are not handlers. Setup shares this reading."""
    protocol = spec.HOOKS.get(client)
    if not isinstance(document, dict) or protocol is None:
        return None
    out: list[tuple[str, Optional[str], Any]] = []

    def groups(name: str, value: Any) -> bool:
        if not isinstance(value, list):
            return False
        for group in value:
            if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list):
                return False
            if not all(isinstance(h, dict) for h in group.get("hooks", [])):
                return False
            out.extend((name, group.get("matcher"), h) for h in group.get("hooks", []))
        return True

    if protocol.registry_shape == spec.NAMED_SHAPE:
        known = {reg.event for reg in protocol.registrations} | set(protocol.tool_events)
        for definition in document.values():
            if not isinstance(definition, dict):
                continue
            for name, value in definition.items():
                if not isinstance(value, list):
                    if name in known:  # an event we use, not a list: not the client's shape
                        return None
                    continue
                if name in protocol.tool_events:
                    if not groups(name, value):
                        return None
                elif all(isinstance(h, dict) for h in value):
                    out.extend((name, None, h) for h in value)
                else:
                    return None
        return out
    hooks = document.get("hooks", {})
    if not isinstance(hooks, dict):
        return None
    for name, value in hooks.items():
        if not groups(name, value):
            return None
    return out


def handler_paths(handler: Any, client: str) -> Optional[tuple[str, str]]:
    """(interpreter, entry file) of one of our handlers; None otherwise."""
    words = command_words(handler)
    if words is None:
        return None
    index = _entry_index(words, client)
    if index is None or index == 0:
        return None
    return words[0], words[index]


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    key: str  # what was checked: "pending", "version", "interpreter", "hooks:<client>", ...
    level: str  # ok, warning, problem, unknown
    notice: Notice  # the human line (catalogue key and parameters)
    data: Mapping[str, Any] = field(default_factory=dict)  # machine output


@dataclass(frozen=True)
class Report:
    items: tuple[Item, ...]

    @property
    def status(self) -> str:
        levels = {item.level for item in self.items}
        for level in (PROBLEM, WARNING, UNKNOWN):
            if level in levels:
                return level
        return OK

    def ordered(self) -> list[Item]:
        """Most important first; a half-finished operation always on top."""
        return sorted(self.items, key=lambda i: (i.key != "pending", _ORDER[i.level]))


# Lines that say the same thing when the hooks never ran (no event since the
# installation): the human output says it once (0.10.1); the machine output
# keeps every item.
_IDLE_KEYS = frozenset({"health.events_unknown", "health.errors_no_events", "health.turns_unknown",
                        "health.guard_no_events"})


def human_lines(report: Report) -> list[tuple[str, str]]:
    """(level, Italian line) for a person, most important first. Lines of
    the same kind that would follow each other are said once: when no
    client's hooks ever ran, the hooks that never ran (events, errors,
    messages, guard) are one line; when some ran, the clients without an
    event are one line naming them (0.11.1 review); the rule findings are
    already one line per file and kind (:func:`rules_items`)."""
    items = report.ordered()
    proved = any(i.key.startswith("events:") and i.level == OK for i in items)
    idle = not proved and len([i for i in items if i.notice.key in _IDLE_KEYS]) > 1
    waiting = [i for i in items if i.notice.key == "health.events_unknown"]
    unused = [i for i in items if i.notice.key == "health.events_unused"]
    out: list[tuple[str, str]] = []
    said_idle = said_waiting = said_unused = False
    for found in items:
        if idle and found.notice.key in _IDLE_KEYS:
            if not said_idle:
                out.append((UNKNOWN, render(Notice("health.hooks_idle", {}))))
                said_idle = True
            continue
        if not idle and found.notice.key == "health.events_unknown" and len(waiting) > 1:
            if not said_waiting:
                names = health_words.LIST_JOIN.join(
                    install_words.CLIENT_NAMES.get(i.notice.params["client"], i.notice.params["client"])
                    for i in waiting)
                out.append((UNKNOWN, render(Notice("health.events_unknown", {"client": names}))))
                said_waiting = True
            continue
        if found.notice.key == "health.events_unused" and len(unused) > 1:
            if not said_unused:
                names = health_words.LIST_JOIN.join(
                    install_words.CLIENT_NAMES.get(i.notice.params["client"], i.notice.params["client"])
                    for i in unused)
                out.append((OK, render(Notice("health.events_unused", {"client": names}))))
                said_unused = True
            continue
        out.append((found.level, render(found.notice)))
    return out


def _read_json(path: str) -> tuple[bool, Any]:
    """(exists, data); data None when the file cannot be read as JSON."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return False, None
    except OSError:
        return True, None
    try:
        return True, json.loads(raw.decode("utf-8"))
    except ValueError:
        return True, None


def _vault_json(vault: str, relpath: str) -> tuple[bool, Any]:
    return _read_json(paths.from_vault_relpath(vault, relpath))


def pending(workspace: paths.Workspace) -> Optional[Item]:
    """A half-done installation, upgrade or revert: the upgrade's read API
    (``release.half_transaction``), the same answer every indicator gives."""
    half = release.half_transaction(workspace)
    if half is None:
        return None
    if not half.readable:
        return Item("pending", PROBLEM, Notice("health.pending_unreadable", {}), {"readable": False})
    info = {"operation": half.operation, "from": half.source, "to": half.target, "step": half.step,
            "started": half.started, "readable": True}
    if half.operation == release.INSTALL:  # resume and revert do not take an installation: run it again
        return Item("pending", PROBLEM, Notice("health.pending_install", {"entry": naming.ENTRY_FILE}), info)
    return Item("pending", PROBLEM, Notice("health.pending", {"operation": half.operation, "step": half.step,
                                                               "entry": naming.ENTRY_FILE}), info)


def render(notice: Notice) -> str:
    """The Italian line of a notice; client, operation and step ids become
    the names the user knows."""
    params = dict(notice.params)
    if "client" in params:
        params["client"] = install_words.CLIENT_NAMES.get(params["client"], params["client"])
    if "unit" in params:
        params["unit"] = install_words.UNIT_NAMES.get(params["unit"], params["unit"])
    if "operation" in params:  # the upgrade's table (one definition)
        params["operation"] = upgrade_words.operation_label(params["operation"])
    if "step" in params:
        params["step"] = upgrade_words.step_label(params["step"])
    if "check" in params:
        params["check"] = health_words.CHECK_NAMES.get(params["check"], params["check"])
    return lang.message(notice.key, **params)


def installed_version(vault: str) -> Optional[str]:
    """The active version (``ACTIVE``), or None."""
    try:
        with open(paths.from_vault_relpath(vault, paths.active_marker_relpath()), "rb") as handle:
            text = handle.read().decode("utf-8").strip()
    except (OSError, ValueError):
        return None
    try:
        paths.engine_version_relpath(text)
    except ValueError:
        return None
    return text


def version_item(vault: str) -> Item:
    version = installed_version(vault)
    if version is None:
        return Item("version", PROBLEM, Notice("health.not_installed", {}), {})
    folder = paths.from_vault_relpath(vault, paths.engine_version_relpath(version))
    if not os.path.isdir(os.path.join(folder, "engine")):
        return Item("version", PROBLEM, Notice("health.engine_missing", {"version": version}), {"version": version})
    return Item("version", OK, Notice("health.version", {"version": version}), {"version": version})


def withdrawn_item(vault: str, workspace: paths.Workspace) -> Optional[Item]:
    """The installed version is withdrawn in the last known release list."""
    version = installed_version(vault)
    if version is None or not release.installed_withdrawn(workspace, version):
        return None
    return Item("withdrawn", WARNING, Notice("health.withdrawn", {"version": version}), {"version": version})


def newer_item(vault: str, workspace: paths.Workspace) -> Optional[Item]:
    """A newer stable version in the last known release list (the daily
    query or a requested check keeps it); one line, not a problem."""
    version = installed_version(vault)
    known = release.read_query(workspace, version) if version is not None else None
    if known is None or known.status != release.NEWER or known.latest is None:
        return None
    return Item("newer", OK, Notice("health.newer", {"latest": known.latest, "installed": version,
                                                     "shortcut": paths.UPDATE_SHORTCUT}),
                {"latest": known.latest, "installed": version})


def interpreter_record(workspace: paths.Workspace) -> Optional[dict]:
    exists, data = _read_json(workspace.interpreter_record)
    if not exists or formats.check(formats.INTERPRETER_RECORD, data) != formats.OK:
        return None
    return data if isinstance(data.get("path"), str) else None


def _usable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def interpreter_item(workspace: paths.Workspace) -> Item:
    record = interpreter_record(workspace)
    if record is None:
        return Item("interpreter", PROBLEM, Notice("health.interpreter_unregistered",
                                                   {"entry": naming.ENTRY_FILE}), {"registered": None})
    path = record["path"]
    version = record.get("version") if isinstance(record.get("version"), str) else ""
    if not _usable(path):
        return Item("interpreter", PROBLEM, Notice("health.interpreter_missing",
                                                   {"path": path, "entry": naming.ENTRY_FILE,
                                                    "minimum": settings.default("python_minimum")}),
                    {"registered": path, "exists": False})
    return Item("interpreter", OK, Notice("health.interpreter", {"path": path, "version": version or "?"}),
                {"registered": path, "exists": True, "version": version})


def installed_clients(vault: str) -> list[str]:
    """Clients the managed registry lists hooks for. Without a readable
    registry: the clients whose hook registry file is in the vault, else
    Claude Code (a vault that never had one client's hooks is not told
    that client's hooks are missing)."""
    _exists, data = _vault_json(vault, paths.managed_registry_relpath())
    found = []
    if isinstance(data, dict) and isinstance(data.get("files"), list):
        found = [f.get("client") for f in data["files"] if isinstance(f, dict) and f.get("kind") == "hooks"
                 and f.get("client") in spec.HOOKS]
    if found:
        return sorted(set(found))
    present = [c for c in spec.HOOKS if spec.get(c).hook_registry_file and os.path.lexists(
        paths.from_vault_relpath(vault, spec.get(c).hook_registry_file))]
    return sorted(present) or [spec.CLAUDE_CODE.id]


def hooks_item(vault: str, client_id: str, workspace: Optional[paths.Workspace] = None) -> Item:
    client = spec.get(client_id)
    rel = client.hook_registry_file
    exists, document = _vault_json(vault, rel)
    base = {"client": client_id, "registry": rel}
    if not exists:
        return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_missing", {"client": client_id, "path": rel,
                                                                                   "entry": naming.ENTRY_FILE}), base)
    handlers = registry_handlers(document, client_id)
    if handlers is None:
        return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_unreadable", {"path": rel}), base)
    ours = [(name, handler) for name, _matcher, handler in handlers if is_our_handler(handler, client_id)]
    wanted = len(spec.HOOKS[client_id].registrations)
    registered_events = sorted({name for name, _h in ours})
    data = dict(base, handlers=len(ours), expected=wanted, events=registered_events)
    if not ours:
        return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_missing", {"client": client_id, "path": rel,
                                                                                   "entry": naming.ENTRY_FILE}), data)
    entry = paths.vault_identity(paths.from_vault_relpath(vault, paths.entry_relpath()))
    for _name, handler in ours:
        found = handler_paths(handler, client_id)
        if found is None:
            continue
        python, entry_file = found
        if not _usable(python):  # the hook does not even start
            record = interpreter_record(workspace or paths.workspace_for(vault))
            if record is not None and record["path"] == python:  # the interpreter line says it already
                return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_same_interpreter",
                                                                  {"client": client_id}),
                            dict(data, interpreter=python))
            return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_interpreter_missing",
                                                              {"path": python, "entry": naming.ENTRY_FILE}),
                        dict(data, interpreter=python))
        if paths.vault_identity(entry_file) != entry:  # the vault moved or the file came from elsewhere
            return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_other_vault",
                                                              {"entry": naming.ENTRY_FILE}), data)
    if len(ours) < wanted:
        return Item("hooks:" + client_id, PROBLEM, Notice("health.hooks_incomplete",
                                                          {"count": len(ours), "expected": wanted,
                                                           "entry": naming.ENTRY_FILE}), data)
    if client_id == spec.CODEX.id:
        counted = codex_approvals(vault, document)
        if counted is None:
            return Item("hooks:" + client_id, OK, Notice("health.hooks_approval_unknown",
                                                         {"client": client_id, "count": len(ours)}), data)
        _count, approved = counted
        params = {"client": client_id, "count": len(ours), "approved": approved}
        level, key = (OK, "health.hooks_approved") if approved >= len(ours) else (WARNING, "health.hooks_unapproved")
        return Item("hooks:" + client_id, level, Notice(key, params), dict(data, approved=approved))
    return Item("hooks:" + client_id, OK, Notice("health.hooks", {"client": client_id, "count": len(ours)}), data)


# ---------------------------------------------------------------------------
# Codex's own settings: read only (shared with setup)
# ---------------------------------------------------------------------------
_CONTROL_LIMIT = 0x20  # boundaries: number-ok (TOML: below this a basic string escapes)
_DELETE = 0x7F  # boundaries: number-ok
_STATE_KEY_PARTS = 4  # boundaries: number-ok (hooks file, event, group, handler)


def codex_user_config(environ: Optional[Mapping[str, str]] = None) -> str:
    """The user's Codex settings file: ``$CODEX_HOME/config.toml``, by
    default ``~/.codex/config.toml``. Only ever read."""
    env = os.environ if environ is None else environ
    home = env.get(spec.CODEX_HOME_ENV) or os.path.join(os.path.expanduser("~"), spec.CODEX_HOME_DEFAULT)
    return os.path.join(home, spec.CODEX_USER_CONFIG)


def read_toml(path: str) -> tuple[bool, Optional[dict]]:
    """(exists, document); the document is None when the file cannot be
    read or is not TOML."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return False, None
    except OSError:
        return True, None
    try:
        return True, tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return True, None


def writable_roots(document: Any) -> Optional[list[str]]:
    """The ``writable_roots`` list of a Codex settings document; None when
    it sets none (or not as a list of strings)."""
    table = document.get(spec.CODEX_SANDBOX_TABLE) if isinstance(document, dict) else None
    value = table.get(spec.CODEX_WRITABLE_KEY) if isinstance(table, dict) else None
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    return None


def toml_string(value: str) -> str:
    """A TOML basic string (quotes, backslashes and control characters escaped)."""
    out = []
    for char in value:
        if char in '"\\':
            out.append("\\" + char)
        elif ord(char) < _CONTROL_LIMIT or ord(char) == _DELETE:
            out.append("\\u%04x" % ord(char))
        else:
            out.append(char)
    return '"' + "".join(out) + '"'


def writable_line(roots: list[str]) -> str:
    """The ``writable_roots`` key line for ``roots``."""
    return spec.CODEX_WRITABLE_KEY + " = [" + ", ".join(toml_string(r) for r in roots) + "]"


def writable_lines(roots: list[str]) -> str:
    """The table header and the key line, as the user adds them."""
    return "[" + spec.CODEX_SANDBOX_TABLE + "]\n" + writable_line(roots)


def codex_folder(workspace: paths.Workspace) -> str:
    """The folder Codex must let commands write: this vault's workspace,
    with every link resolved. Codex refuses a writable root that holds a
    link (every command of the session then fails; seen live with
    codex-cli 0.178.0-alpha.5, 2026-12-17), while the resolved path also
    lets commands write through a link to it."""
    return os.path.realpath(workspace.root)


def same_folder(one: str, other: str) -> bool:
    """Two spellings of one folder (links, Unicode form, letter case)."""
    try:
        return paths.vault_identity(one) == paths.vault_identity(other)
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(one)) == os.path.normcase(os.path.abspath(other))


WRITABLE_PROJECT = "project"  # in the vault's own Codex settings
WRITABLE_USER = "user"  # in the user's settings, and the vault's set none
WRITABLE_MISSING = "missing"
WRITABLE_UNKNOWN = "unknown"  # a settings file cannot be read


def codex_writable(vault: str, workspace: paths.Workspace,
                   environ: Optional[Mapping[str, str]] = None) -> str:
    """Whether Codex lets commands write this vault's workspace: the
    vault's ``writable_roots`` replaces the user's list (seen live)."""
    folder = codex_folder(workspace)
    exists, document = read_toml(paths.from_vault_relpath(vault, spec.CODEX_PROJECT_CONFIG))
    if exists and document is None:
        return WRITABLE_UNKNOWN
    roots = writable_roots(document)
    if roots is not None:
        return WRITABLE_PROJECT if any(same_folder(r, folder) for r in roots) else WRITABLE_MISSING
    exists, document = read_toml(codex_user_config(environ))
    if exists and document is None:
        return WRITABLE_UNKNOWN
    roots = writable_roots(document) or []
    return WRITABLE_USER if any(same_folder(r, folder) for r in roots) else WRITABLE_MISSING


# How the folder goes into the vault's settings (the same text setup
# writes when the user says yes, setup.codex_config):
WRITABLE_HOW_LIST = "list"  # the vault has a list: the folder is added to it
WRITABLE_HOW_TABLE = "table"  # the vault has the table without the list: one line in it
WRITABLE_HOW_NEW = "new"  # neither: the table and the line
WRITABLE_HOW_UNKNOWN = "unknown"  # the vault's file cannot be read, or holds an odd form: said in words


def writable_proposal(vault: str, workspace: paths.Workspace,
                      environ: Optional[Mapping[str, str]] = None) -> dict:
    """What adding this computer's workspace to the vault's
    ``writable_roots`` means: ``how`` (``WRITABLE_HOW_*``), ``lines`` (the
    text to add, or the list's line as it becomes), ``copied`` (the user's
    own folders that go in too: the vault's list replaces the user's, so
    without them they would no longer be writable in this vault; only when
    the vault has no list), ``user`` (the user's settings file),
    ``folder``, ``file``."""
    folder = codex_folder(workspace)
    exists, document = read_toml(paths.from_vault_relpath(vault, spec.CODEX_PROJECT_CONFIG))
    user = codex_user_config(environ)
    _user_exists, user_document = read_toml(user)
    copied = [r for r in dict.fromkeys(writable_roots(user_document) or []) if not same_folder(r, folder)]
    table = document.get(spec.CODEX_SANDBOX_TABLE) if isinstance(document, dict) else None
    existing = writable_roots(document)
    out = {"folder": folder, "file": spec.CODEX_PROJECT_CONFIG, "user": user, "copied": []}
    if existing is not None:
        return dict(out, how=WRITABLE_HOW_LIST, lines=writable_line(existing + [folder]))
    roots = copied + [folder]
    odd = (exists and document is None) or (table is not None and not isinstance(table, dict)) or (
        isinstance(table, dict) and spec.CODEX_WRITABLE_KEY in table)
    if odd:
        how, lines = WRITABLE_HOW_UNKNOWN, writable_line(roots)
    elif isinstance(table, dict):
        how, lines = WRITABLE_HOW_TABLE, writable_line(roots)
    else:
        how, lines = WRITABLE_HOW_NEW, writable_lines(roots)
    return dict(out, how=how, lines=lines, copied=copied)


def writable_advice(proposal: Mapping[str, Any]) -> list[Notice]:
    """The proposal in words: what goes where, and why the user's own
    folders are in the list when they are."""
    params = {"path": proposal["file"], "lines": proposal["lines"]}
    if proposal["how"] == WRITABLE_HOW_UNKNOWN:
        params["folder"] = proposal["folder"]
    out = [Notice("health.codex_writable_how_" + proposal["how"], params)]
    if proposal.get("copied"):
        out.append(Notice("health.codex_writable_copied", {"user": proposal["user"]}))
    return out


def writable_item(vault: str, workspace: paths.Workspace,
                  environ: Optional[Mapping[str, str]] = None) -> Optional[Item]:
    """Information only (the desktop app may write without it; the line is
    the user's choice): where the folder stands; when it is missing, what
    to add and where (:func:`writable_proposal`)."""
    state = codex_writable(vault, workspace, environ)
    folder = codex_folder(workspace)
    data = {"state": state, "folder": folder, "file": spec.CODEX_PROJECT_CONFIG}
    if state == WRITABLE_UNKNOWN:
        return None
    if state == WRITABLE_MISSING:
        proposal = writable_proposal(vault, workspace, environ)
        advice = "\n".join(render(n) for n in writable_advice(proposal))
        return Item("writable:codex", OK, Notice("health.codex_writable_missing", {"advice": advice}),
                    dict(data, how=proposal["how"], lines=proposal["lines"], copied=proposal["copied"]))
    return Item("writable:codex", OK, Notice("health.codex_writable", {"folder": folder}), data)


def snake_event(name: str) -> str:
    """A hook event as Codex names it in its approvals (``SessionStart`` ->
    ``session_start``)."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def codex_approvals(vault: str, document: Any,
                    environ: Optional[Mapping[str, str]] = None) -> Optional[tuple[int, int]]:
    """(our handlers, those with an approval record) for the vault's
    ``.codex/hooks.json``; None when the user's settings cannot be read.
    An approval is a ``[hooks.state."<hooks file>:<event>:<group>:<handler>"]``
    table with a ``trusted_hash`` (seen live); the hash is not compared: Codex
    checks it itself. A missing settings file holds no approval."""
    registry = paths.from_vault_relpath(vault, spec.CODEX.hook_registry_file)
    groups_by_event = document.get("hooks") if isinstance(document, dict) else None
    ours: list[tuple[str, int, int]] = []
    for event, groups in (groups_by_event.items() if isinstance(groups_by_event, dict) else ()):
        for i, group in enumerate(groups if isinstance(groups, list) else ()):
            handlers = group.get("hooks") if isinstance(group, dict) else None
            for j, handler in enumerate(handlers if isinstance(handlers, list) else ()):
                if is_our_handler(handler, spec.CODEX.id):
                    ours.append((snake_event(event), i, j))
    exists, settings_doc = read_toml(codex_user_config(environ))
    if exists and settings_doc is None:
        return None
    table: Any = settings_doc or {}
    for name in spec.CODEX_HOOK_STATE:
        table = table.get(name) if isinstance(table, dict) else None
    approved: set[tuple[str, int, int]] = set()
    for key, value in (table.items() if isinstance(table, dict) else ()):
        parts = key.rsplit(":", _STATE_KEY_PARTS - 1) if isinstance(key, str) else []
        trusted = value.get(spec.CODEX_TRUST_FIELD) if isinstance(value, dict) else None
        if len(parts) != _STATE_KEY_PARTS or not isinstance(trusted, str) or not trusted:
            continue
        path, event, i, j = parts
        if i.isdigit() and j.isdigit() and same_folder(path, registry):
            approved.add((event, int(i), int(j)))
    return len(ours), len([o for o in ours if o in approved])


def hook_state(workspace: paths.Workspace) -> tuple[str, dict]:
    """("missing" | "unreadable" | "ok", data) of the hooks' state file. Read
    here directly: the event engine that keeps it is the same layer
    (a deliberate exception to the layer rule)."""
    exists, data = _read_json(workspace.hook_state)
    if not exists:
        return "missing", {}
    if formats.check(formats.HOOK_STATE, data) != formats.OK:
        return "unreadable", {}
    return "ok", data


def last_events(workspace: paths.Workspace, client: Optional[str] = None) -> dict[str, str]:
    """Event kind -> time of the last run (the hooks' state file); with
    ``client``, that client's runs (a state written before the per-client
    record: every run counts for every client)."""
    state, data = hook_state(workspace)
    if state != "ok":
        return {}
    last = data.get("last_run")
    by_client = data.get("last_run_by_client")
    if client is not None:
        # a client's own runs only; a state written before the per-client
        # record tells no client (0.11.1: two clients never share one proof)
        last = by_client.get(client) if isinstance(by_client, dict) else None
    return {k: v for k, v in last.items() if isinstance(k, str) and isinstance(v, str)} \
        if isinstance(last, dict) else {}


def client_added_state(vault: str, client: str) -> tuple[str, Optional[datetime.datetime]]:
    """("ok", time) of ``client``'s hook entry's ``added``; ("broken", None)
    when the entry has one that cannot be read; ("missing", None) otherwise."""
    _exists, data = _vault_json(vault, paths.managed_registry_relpath())
    files = data.get("files") if isinstance(data, dict) else None
    for item in files if isinstance(files, list) else []:
        if isinstance(item, dict) and item.get("kind") == "hooks" and item.get("client") == client:
            value = item.get("added")
            if value is None:
                return "missing", None
            try:
                when = datetime.datetime.fromisoformat(value) if isinstance(value, str) else None
            except ValueError:
                when = None
            if when is None or when.tzinfo is None:
                return "broken", None
            return "ok", when
    return "missing", None


def client_added(vault: str, client: str) -> Optional[datetime.datetime]:
    """When ``client`` was set up in this vault on this computer: its hook
    entry's ``added`` in the managed registry (0.11.1). None when not known
    (no registry, a registry of 0.11.0): then no event proves its hooks."""
    _exists, data = _vault_json(vault, paths.managed_registry_relpath())
    files = data.get("files") if isinstance(data, dict) else None
    for item in files if isinstance(files, list) else []:
        if isinstance(item, dict) and item.get("kind") == "hooks" and item.get("client") == client:
            value = item.get("added")
            try:
                when = datetime.datetime.fromisoformat(value) if isinstance(value, str) else None
            except ValueError:
                return None
            return when if when is not None and when.tzinfo is not None else None
    return None


def _after(value: str, since: Optional[datetime.datetime]) -> bool:
    """Strictly after the installation: an event of the same second may
    still be the development registration's (times are kept to the second).
    Without a readable installation time no event counts (unknown)."""
    if since is None:
        return False
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return False
    return when.tzinfo is not None and when > since


def runs_since_installation(vault: str, workspace: paths.Workspace, client: str) -> dict[str, str]:
    """Event kind -> last run of ``client``, only runs after that client was
    set up in this vault: only they prove its hooks run (an older one may be
    a development registration's, or come before the client was added)."""
    since = client_added(vault, client)
    return {kind: when for kind, when in last_events(workspace, client).items() if _after(when, since)}


def any_runs(vault: str, workspace: paths.Workspace) -> bool:
    """Has any installed client's hook run since it was set up?"""
    return any(runs_since_installation(vault, workspace, c) for c in installed_clients(vault))


def events_item(workspace: paths.Workspace, client_id: str, vault: str) -> Item:
    if client_added_state(vault, client_id)[0] == "broken":  # not "no event": we cannot tell
        return Item("events:" + client_id, UNKNOWN, Notice("health.events_added_unknown",
                                                           {"client": client_id, "entry": naming.ENTRY_FILE}),
                    {"client": client_id, "last_run": {}})
    last = runs_since_installation(vault, workspace, client_id)
    if not last:  # no event record: never "healthy"
        return Item("events:" + client_id, UNKNOWN, Notice("health.events_unknown", {"client": client_id}),
                    {"client": client_id, "last_run": {}})
    newest = max(last.values())
    return Item("events:" + client_id, OK, Notice("health.events_last", {"client": client_id,
                                                                          "when": _local(newest)}),
                {"client": client_id, "last_run": dict(sorted(last.items()))})


_MEMORY_ROLES = (("core", "core_cap"), ("rules", "rules_cap"), ("last_session", "last_session_cap"),
                 ("open_topics", "open_topics_cap"))


def _memory_size(vault: str, workspace: paths.Workspace, role: str, text: str,
                 now: datetime.datetime) -> tuple[int, int, int, str]:
    """(measured size, whole file, cap, level) as the opening measures it.
    The measured size is what the cap applies to; for the card file it
    leaves out the open cards (archiving decides on the same measure)."""
    near = settings.default("prewarn_ratio")
    total = len(text)
    if role == "rules":
        size = rules_mod.measure(rules_mod.parse(text))
        level = {rules_mod.SIZE_OK: OK, rules_mod.SIZE_NEAR: "near", rules_mod.SIZE_OVER: "over"}[size.level]
        return size.chars, total, size.cap, level
    if role == "last_session":
        report = cards.size_report(cards.parse(text), session.open_prefixes(workspace, now), now)
        measured, total, cap = report.measured, report.chars, report.cap
    elif role == "open_topics":
        measured, cap = len(text), settings.default("open_topics_cap")
        level = topics_mod.size_level(measured)
        return measured, total, cap, {topics_mod.SIZE_OK: OK, topics_mod.SIZE_NEAR: "near",
                                      topics_mod.SIZE_OVER: "over"}[level]
    else:
        measured, cap = len(text), settings.default("core_cap")
    level = "over" if measured > cap else ("near" if measured >= cap * near else OK)
    return measured, total, cap, level


def memory_items(vault: str, workspace: paths.Workspace, now: Optional[datetime.datetime] = None) -> list[Item]:
    moment = cards.aware(now)
    gate = fsio.Gate(vault, workspace=workspace, caller=fsio.HOOK)
    out = []
    for role, _cap_key in _MEMORY_ROLES:
        rel = paths.ROLES[role]
        key = "memory:" + role
        try:
            text = gate.read(rel).text
        except FileNotFoundError:
            out.append(Item(key, WARNING, Notice("health.memory_missing", {"path": rel}), {"path": rel}))
            continue
        except (OSError, fsio.Unreadable):
            out.append(Item(key, UNKNOWN, Notice("health.memory_unreadable", {"path": rel}), {"path": rel}))
            continue
        try:
            size, total, cap, level = _memory_size(vault, workspace, role, text, moment)
        except Exception:  # noqa: BLE001 - a check that fails says "unknown"
            out.append(Item(key, UNKNOWN, Notice("health.memory_unreadable", {"path": rel}), {"path": rel}))
            continue
        percent = round(size * 100 / cap) if cap else 0  # boundaries: number-ok (per cent)
        # "size": what counts for the cap; "size_total": the whole file
        data = {"path": rel, "size": size, "size_total": total, "cap": cap, "percent": percent, "level": level}
        params = {"path": rel, "size": size, "cap": cap, "percent": percent}
        # open cards of the card file are not counted yet: the line says both numbers
        words = "health.memory_open" if role == "last_session" and total > size else "health.memory"
        if words == "health.memory_open":
            params = {"path": rel, "total": total, "size": size, "cap": cap}
        if level == "over":
            out.append(Item(key, WARNING, Notice(words + "_over", params), data))
        elif level == "near":
            out.append(Item(key, OK, Notice(words + "_near", params), data))
        else:
            out.append(Item(key, OK, Notice(words, params), data))
    return out


def sizing_key(client_id: str) -> str:
    """A session key of the real shape for the dry run: the opening's key
    line is as long as in a real opening, so the sizes and the shares are
    the real ones. No session has it (no card, no record)."""
    return session.derive_key(client_id, NAME_OF_THE_DRY_RUN)


NAME_OF_THE_DRY_RUN = "health-report"


def dry_opening(vault: str, workspace: paths.Workspace, client_id: str,
                now: Optional[datetime.datetime] = None) -> tuple[Any, Any]:
    """The two opening outputs exactly as ``context`` builds them for this
    client ("the same computation, the guard included"),
    with nothing written (dry run: no ledger, no guard count). The event
    engine's lines are there as the next opening would give them
    (:func:`opening_warnings`); only "the index is still being refreshed"
    cannot be known beforehand."""
    from engine import context  # only the health report needs it here
    vc = context.VaultContext.open(vault, workspace=workspace)
    return context.opening(vc, client=spec.get(client_id), session_key=sizing_key(client_id), now=now,
                           resume_warnings=opening_warnings(vault, workspace, now), dry_run=True)


def opening_warnings(vault: str, workspace: paths.Workspace,
                     now: Optional[datetime.datetime] = None) -> tuple[Notice, ...]:
    """The lines the event engine adds to the next opening's second output,
    in its order (``events.Engine._opening``): a half operation, the save
    debt not shown yet (``session.opening_debt``: the opening's own rule,
    in memory), the hook errors not shown yet. Worked out here because the
    event engine is the same layer; nothing is marked as shown."""
    out: list[Notice] = []
    half = release.half_transaction(workspace)
    if half is not None:
        out.append(release.half_notice(half))
    gate = fsio.Gate(vault, workspace=workspace, caller=fsio.HOOK)
    debt = session.opening_debt(gate, now=now)
    if debt:
        out.append(Notice("events.save_debt", {"count": debt, "days": settings.default("save_debt_window_days")}))
    entries = _error_log(workspace) or []
    state, data = hook_state(workspace)
    shown = set(data.get("errors_shown") or []) if state == "ok" else set()
    fresh = [e for e in entries if e["id"] not in shown]
    if fresh:
        out.append(Notice("events.recent_errors", {"count": len(fresh)}))
    return tuple(out)


def _shown_json(output: Any) -> list[dict[str, Any]]:
    return [{"path": s.path, "shown": s.shown, "total": s.total, "what": s.what, "complete": s.complete}
            for s in output.shown if s.path]


def opening_item(vault: str, workspace: paths.Workspace, client_id: str,
                 now: Optional[datetime.datetime] = None) -> Item:
    """Sizes of the two opening outputs, computed by ``context`` itself
    (dry run: nothing written), in the client's unit; ``data["shown"]``:
    which file, how much of it, per output."""
    from engine import context  # only the health report needs it here
    client = spec.get(client_id)
    key = "opening:" + client_id
    try:
        first, second = dry_opening(vault, workspace, client_id, now)
        sizes = [context.measure(o.text, client) for o in (first, second)]
    except Exception:  # noqa: BLE001
        return Item(key, UNKNOWN, Notice("health.opening_unknown", {"client": client_id}), {"client": client_id})
    limit = client.output_limit.value
    params = {"client": client_id, "first": sizes[0], "second": sizes[1], "limit": limit,
              "unit": client.output_limit.unit}
    data: dict[str, Any] = {}
    if client.opening_handlers == 1:
        # one handler: both outputs in one string (Codex), measured as the whole
        total = context.measure("\n\n".join(o.text for o in (first, second) if o.text), client)
        level, notice, data = (OK if total <= limit else WARNING), Notice("health.opening_one", params), \
            {"total": total}
    else:
        level = OK if all(s <= limit for s in sizes) else WARNING
        notice = Notice("health.opening", params)
    return Item(key, level, notice,
                {"client": client_id, "sizes": sizes, "limit": limit, "unit": client.output_limit.unit, **data,
                 "shown": [_shown_json(first), _shown_json(second)],
                 "guard": [{"rebuilt": o.guard.rebuilt, "cut": o.guard.cut} for o in (first, second)]})


# ---------------------------------------------------------------------------
# the root .gitignore (owner decision a, 0.9.1): the user's; only advice
# ---------------------------------------------------------------------------
def in_git(vault: str) -> bool:
    """The vault is in a git working tree (a ``.git`` in it or above it)."""
    return _git_top(vault) is not None


def _covered(path: str, pattern: str) -> bool:
    """Does one ``.gitignore`` line cover ``path`` (relative to the vault
    root)? Plain glob matching (``fnmatch``) of the line against the path, a
    folder above it, or, for a line without ``/``, any part of it; negation
    (``!``) and ``**`` rules are not followed (known limit: then the line is
    suggested anyway, which is harmless)."""
    line = pattern.strip()
    if not line or line.startswith(("#", "!")):
        return False
    anchored = line.startswith("/") or "/" in line.rstrip("/")
    line = line.strip("/")
    parts = path.split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    if anchored:
        return any(fnmatch.fnmatchcase(p, line) for p in prefixes)
    return any(fnmatch.fnmatchcase(part, line) for part in parts)


def ignore_suggestion(vault: str, files: list[str]) -> list[str]:
    """Lines to add to the ``.gitignore`` at the vault root for the files at
    the root that hold this computer's paths, when the vault is in git (in
    it or in a folder above: a ``/`` line of the vault root's file is the
    vault root's own). Lines the user's file already covers are left out."""
    if not in_git(vault):
        return []
    try:
        text = fsio.Gate(vault).read(paths.GITIGNORE_FILE).text
    except (FileNotFoundError, OSError, ValueError, fsio.Unreadable):
        text = ""
    patterns = fsio.normalize_text(text).split("\n")
    return ["/" + f for f in files if not any(_covered(f, p) for p in patterns)]


def machine_files(clients: list[str], *, shortcut: bool, codex_config: bool) -> list[str]:
    """The files at the vault root that hold this computer's paths, by
    their real names: each client's hook registry file, the update shortcut,
    and Codex's project settings (its writable folder line names this
    computer's workspace). The one list behind every ``.gitignore`` advice
    (setup, health, the backup guide)."""
    files = [spec.get(c).hook_registry_file for c in clients if spec.get(c).hook_registry_file]
    if shortcut:
        files.append(paths.update_shortcut_relpath())
    if codex_config:
        files.append(spec.CODEX_PROJECT_CONFIG)
    return list(dict.fromkeys(files))


def backup_ignore_lines() -> tuple[list[str], list[str]]:
    """Every line the backup guide gives, for any client: (needed, optional)."""
    files = machine_files(list(spec.CLIENTS), shortcut=True, codex_config=True)
    return ["/" + f for f in files], list(paths.OPTIONAL_IGNORE_LINES)


def ignore_optional(vault: str) -> list[str]:
    """The optional lines the user's root ``.gitignore`` does not cover yet."""
    try:
        text = fsio.Gate(vault).read(paths.GITIGNORE_FILE).text
    except (FileNotFoundError, OSError, ValueError, fsio.Unreadable):
        text = ""
    patterns = fsio.normalize_text(text).split("\n")
    return [line for line in paths.OPTIONAL_IGNORE_LINES
            if not any(_covered(line.lstrip("/"), p) for p in patterns)]


def ignore_notice(lines: list[str], optional: list[str]) -> Notice:
    """The advice as one message: the needed lines, then the optional ones."""
    if optional:
        return Notice("setup.ignore_suggestion_optional", {"lines": "\n".join(lines),
                                                             "optional": "\n".join(optional)})
    return Notice("setup.ignore_suggestion", {"lines": "\n".join(lines)})


def ignore_item(vault: str, clients: list[str]) -> Optional[Item]:
    """Advice only, never a problem (owner decision a). Shown while a file
    that holds this computer's paths is not ignored; the optional lines
    come with it, never alone."""
    _exists, registry = _vault_json(vault, paths.managed_registry_relpath())
    writable = isinstance(registry, dict) and isinstance(registry.get("files"), list) and any(
        isinstance(f, dict) and f.get("kind") == "writable" for f in registry["files"])
    files = [f for f in machine_files(clients, shortcut=True, codex_config=writable)
             if os.path.lexists(paths.from_vault_relpath(vault, f))]
    lines = ignore_suggestion(vault, files)
    if not lines:
        return None
    optional = ignore_optional(vault)
    return Item("ignore", OK, ignore_notice(lines, optional), {"lines": lines, "optional": optional})


# ---------------------------------------------------------------------------
# the detailed report
# ---------------------------------------------------------------------------
def _local(value: Any) -> str:
    """An ISO time as the user reads it: local date and time to the minute."""
    when = value if isinstance(value, datetime.datetime) else None
    if when is None and isinstance(value, str):
        try:
            when = datetime.datetime.fromisoformat(value)
        except ValueError:
            return value
    if when is None:
        return "?"
    return cards.aware(when).astimezone().strftime(health_words.TIME_FORMAT)




def _days(since: datetime.datetime, now: datetime.datetime) -> int:
    return max(0, (now - since).days)


def _names(items: list[str], more: str = health_words.MORE_F) -> str:
    return health_words.names(items, settings.default("health_names_max"), more)


def _parse_time(value: Any) -> Optional[datetime.datetime]:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


# --- hooks: error log, unknown-form messages, skipped work, guard -------
def _error_log(workspace: paths.Workspace) -> Optional[list[dict[str, str]]]:
    """Entries of the hook error log (time, event, action, error type, id;
    the log holds nothing else), in file order; [] when there is none;
    None when it cannot be read, or when it has lines and not one of them
    can be read (damaged, or a newer engine's). Read here directly: the
    event engine that writes it is the same layer; damaged lines are
    skipped and an entry without an id gets the same id as there."""
    try:
        with open(workspace.error_log, "rb") as handle:
            raw = handle.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return []
    except OSError:
        return None
    found = []
    lines = [line for line in raw.splitlines() if line.strip()]
    for line in lines:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if formats.check(formats.ERROR_LOG, data) != formats.OK or _parse_time(data.get("time")) is None:
            continue
        ident = data.get("id") if isinstance(data.get("id"), str) and data.get("id") \
            else hashlib.sha256(line.encode("utf-8")).hexdigest()[:paths.DIGEST_LENGTH]
        found.append({"time": data["time"], "event": str(data.get("event", "")),
                      "action": str(data.get("action", "")), "error": str(data.get("error", "")), "id": ident})
    if lines and not found:
        return None
    return found


def errors_item(workspace: paths.Workspace, now: datetime.datetime, ran: bool) -> Item:
    days = settings.default("log_keep_days")
    entries = _error_log(workspace)
    if entries is None:
        return Item("errors", UNKNOWN, Notice("health.errors_unreadable", {"path": workspace.error_log}), {})
    keep = datetime.timedelta(days=days)
    recent = [e for e in entries if now - _parse_time(e["time"]) <= keep]
    if not recent and not ran:  # no event yet: "none" would be a guess
        return Item("errors", UNKNOWN, Notice("health.errors_no_events", {}), {"count": 0, "days": days})
    if not recent:
        return Item("errors", OK, Notice("health.errors_none", {"days": days}), {"count": 0, "days": days})
    recent.sort(key=lambda e: _parse_time(e["time"]))
    listed = [{k: v for k, v in e.items() if k != "id"} for e in recent[-settings.default("health_errors_listed"):][::-1]]
    return Item("errors", WARNING, Notice("health.errors", {"count": len(recent), "days": days,
                                                            "when": _local(recent[-1]["time"])}),
                {"count": len(recent), "days": days, "last": listed})


def _recent_times(values: Any, now: datetime.datetime, days: int) -> int:
    keep = datetime.timedelta(days=days)
    times = [_parse_time(v) for v in values] if isinstance(values, list) else []
    return sum(1 for t in times if t is not None and now - t <= keep)


def shared_counts_item(vault: str) -> Optional[Item]:
    """With more than one client: the error, message and guard counts are
    for all of them together (they are not kept per client), said once."""
    clients = installed_clients(vault)
    if len(clients) < 2:
        return None
    names = health_words.LIST_JOIN.join(install_words.CLIENT_NAMES.get(c, c) for c in clients)
    return Item("shared_counts", OK, Notice("health.shared_counts", {"clients": names}), {"clients": clients})


def turns_items(workspace: paths.Workspace, now: datetime.datetime) -> list[Item]:
    """Messages of unknown form counted as the user's and work the
    hooks skipped on a busy lock, from the hooks' state file."""
    days = settings.default("log_keep_days")
    state, data = hook_state(workspace)
    if state == "unreadable":
        return [Item("turns", UNKNOWN, Notice("health.state_unreadable", {"path": workspace.hook_state}), {})]
    if state == "missing":
        return [Item("turns", UNKNOWN, Notice("health.turns_unknown", {}), {})]
    count = _recent_times(data.get("unknown_turns"), now, days)
    out = [Item("turns", OK, Notice("health.turns", {"count": count, "days": days}), {"count": count, "days": days})]
    skipped = data.get("skipped")
    times = [s.get("time") for s in skipped if isinstance(s, dict)] if isinstance(skipped, list) else []
    jobs = _recent_times(times, now, days)
    if jobs:
        out.append(Item("skipped", WARNING, Notice("health.skipped", {"count": jobs, "days": days}),
                        {"count": jobs, "days": days}))
    return out


def guard_item(workspace: paths.Workspace, ran: bool) -> Item:
    """The output guard's rebuilds and cuts."""
    from engine import context  # only the health report needs it here
    counts = context.read_guard_counts(workspace)
    if counts is None:
        return Item("guard", UNKNOWN, Notice("health.guard_unreadable", {"path": workspace.guard_counter}), {})
    data = {"rebuilt": counts["rebuilt"], "cut": counts["cut"], "kinds": counts["kinds"], "last": counts["last"]}
    if counts["cut"]:
        params = {"cut": counts["cut"], "when": _local(counts["last"])}
        if counts["rebuilt"]:
            return Item("guard", WARNING, Notice("health.guard_cut_rebuilt", dict(params, rebuilt=counts["rebuilt"])),
                        data)
        return Item("guard", WARNING, Notice("health.guard_cut", params), data)
    if counts["rebuilt"]:
        return Item("guard", OK, Notice("health.guard_rebuilt", {"rebuilt": counts["rebuilt"],
                                                                 "when": _local(counts["last"])}), data)
    if not ran:  # the hooks never ran: nothing was guarded yet
        return Item("guard", UNKNOWN, Notice("health.guard_no_events", {}), data)
    return Item("guard", OK, Notice("health.guard_none", {}), data)


# --- memory files: what the opening shows; the files that only grow ---------
def shown_item(opening: Item) -> Optional[Item]:
    """Which file, how much of it, in each opening output,
    from the same dry run as the opening's sizes."""
    shown = opening.data.get("shown")
    if not shown:
        return None

    def said(parts: list[dict[str, Any]]) -> str:
        if not parts:
            return lang.message("health.shown_nothing")
        out = []
        for part in parts:
            if part["complete"] and part["what"] != "people":  # person cards: always how many of how many
                out.append(lang.message("health.shown_whole", path=part["path"]))
            else:
                out.append(lang.message("health.shown_part", path=part["path"], shown=part["shown"],
                                        total=part["total"],
                                        unit=(health_words.SHOWN_UNITS_ONE if part["shown"] == 1
                                              else health_words.SHOWN_UNITS).get(part["what"], part["what"])))
        return health_words.LIST_JOIN.join(out)
    client_id = opening.data["client"]
    one = spec.CLIENTS[client_id].opening_handlers == 1 if client_id in spec.CLIENTS else False
    return Item("shown:" + client_id, OK,
                Notice("health.shown_one" if one else "health.shown", {"client": client_id, "first": said(shown[0]), "second": said(shown[1])}),
                {"client": client_id, "outputs": shown})


_GROWING = ("diary", "decisions", "lesson_candidates")


def growing_items(gate: fsio.Gate) -> list[Item]:
    """``Diario.md``, ``Decisioni.md`` and the lesson candidates: they grow;
    their size is seen only here."""
    out = []
    for role in _GROWING:
        rel = paths.ROLES[role]
        key = "memory:" + role
        try:
            text = gate.read(rel).text
        except FileNotFoundError:
            out.append(Item(key, OK, Notice("health.extra_missing", {"path": rel}), {"path": rel, "exists": False}))
            continue
        except (OSError, fsio.Unreadable):
            out.append(Item(key, UNKNOWN, Notice("health.memory_unreadable", {"path": rel}), {"path": rel}))
            continue
        out.append(Item(key, OK, Notice("health.extra_size", {"path": rel, "size": len(text)}),
                        {"path": rel, "size": len(text), "exists": True}))
    return out


# --- search index ----------------------------------------
def index_items(vault: str, workspace: paths.Workspace) -> list[Item]:
    """What the last refresh of the search index found. The index is only
    read here (no refresh): without one the answer is "unknown"."""
    from engine import index as index_mod  # only the health report needs it here
    found = index_mod.Index(vault, workspace=workspace)
    try:
        stats = found.stats()
    finally:
        found.close()
    entry = naming.ENTRY_FILE
    if not stats.usable:
        return [Item("index", UNKNOWN, Notice("health.index_missing", {"entry": entry}), {"usable": False})]
    unreadable = [path for path, _reason in stats.unreadable]
    lists = {
        "duplicate_ids": [{"id": ident, "paths": list(where)} for ident, where in stats.duplicate_ids],
        "unreadable": [{"path": path, "reason": reason} for path, reason in stats.unreadable],
        "folders_unreadable": list(stats.folders_unreadable),
        "private_suspect": list(stats.private_suspect),
        "metadata_warnings": list(stats.metadata_warnings),
        "cloud_skipped": list(stats.cloud_skipped),
        "conflict_copies": list(stats.conflict_copies),
        "sensitive_folders": list(stats.sensitive_folders),
        "status_conflicts": list(stats.status_conflicts),
        "excluded_invalid": list(stats.excluded_invalid),
        "links_outside": len(stats.links_outside),
        "pending": list(stats.pending),
    }
    summary = {"usable": True, "files": stats.files, "sections": stats.units, "last_refresh": stats.last_refresh,
               "complete": stats.complete, "counts": {k: (v if isinstance(v, int) else len(v))
                                                      for k, v in lists.items()}}
    when = _local(stats.last_refresh)
    clean = not (stats.duplicate_ids or stats.unreadable or stats.private_suspect or stats.conflict_copies)
    if not stats.complete:
        first = Item("index", UNKNOWN, Notice("health.index_partial", {"files": stats.files, "when": when}), summary)
    elif clean:
        first = Item("index", OK, Notice("health.index", {"files": stats.files, "when": when}), summary)
    else:
        first = Item("index", OK, Notice("health.index_short", {"files": stats.files, "when": when}), summary)
    out = [first]

    def add(key: str, level: str, message: str, values: list[str], data: Any,
            more: str = health_words.MORE_F) -> None:
        if values:
            out.append(Item("index:" + key, level, Notice(message, {"count": len(values),
                                                                    "names": _names(values, more)}),
                            {"count": len(values), "items": data}))
    if stats.duplicate_ids:
        said = [lang.message("health.duplicate_id", id=ident, paths=health_words.LIST_JOIN.join(where))
                for ident, where in stats.duplicate_ids]
        out.append(Item("index:duplicate_ids", WARNING, Notice("health.duplicate_ids",
                                                               {"names": _names(said, health_words.MORE_M)}),
                        {"count": len(said), "items": lists["duplicate_ids"]}))
    add("unreadable", WARNING, "health.unreadable", unreadable, lists["unreadable"])
    add("folders_unreadable", WARNING, "health.folders_unreadable", list(stats.folders_unreadable),
        lists["folders_unreadable"])
    add("private", WARNING, "health.private", list(stats.private_suspect), lists["private_suspect"])
    add("metadata", WARNING, "health.metadata", list(stats.metadata_warnings), lists["metadata_warnings"])
    add("conflicts", WARNING, "health.conflicts", list(stats.conflict_copies), lists["conflict_copies"])
    add("status_conflicts", WARNING, "health.status_conflicts", list(stats.status_conflicts),
        lists["status_conflicts"])
    add("excluded_invalid", WARNING, "health.excluded_invalid", list(stats.excluded_invalid),
        lists["excluded_invalid"])
    add("cloud", OK, "health.cloud", list(stats.cloud_skipped), lists["cloud_skipped"], health_words.MORE_M)
    add("sensitive", OK, "health.sensitive", list(stats.sensitive_folders), lists["sensitive_folders"])
    return out


# --- Regole.md and Regole-Dettaglio.md ---------------------------------
def rules_items(gate: fsio.Gate) -> list[Item]:
    """Names in one rule file without their pair in the other, by name, and the other findings
    of ``memory.rules.check`` (names written
    twice, missing fields, unclear lines, two pointers): one line per file
    and kind, its first names and how many more (0.10.1); the first item's
    data has every list in full, each grouped line's data its own. The size
    is in the memory files' lines."""
    rules_rel, detail_rel = paths.ROLES["rules"], paths.ROLES["rules_detail"]
    try:
        found = rules_mod.check(gate)
    except (OSError, fsio.Unreadable):
        return [Item("rules", UNKNOWN, Notice("health.rules_unreadable", {"rules": rules_rel, "detail": detail_rel}),
                     {})]
    data = {"only_rules": list(found.only_rules), "only_detail": list(found.only_detail),
            "duplicates": [{"path": p, "name": n} for p, n in found.duplicates],
            "incomplete": [{"path": p, "name": n, "missing": list(m)} for p, n, m in found.incomplete],
            "unclear": [{"path": p, "name": n, "line": line} for p, n, line in found.unclear],
            "pointer_duplicates": list(found.pointer_duplicates), "rules": found.size.rules}
    lines = _rules_lines(found, rules_rel, detail_rel)
    if not lines and not found.size.rules:
        return [Item("rules", OK, Notice("health.rules_none", {"rules": rules_rel, "detail": detail_rel}), data)]
    if not lines:
        matched = "health.rules_matched_one" if found.size.rules == 1 else "health.rules_matched"
        return [Item("rules", OK, Notice(matched, {"rules": rules_rel, "detail": detail_rel,
                                                   "count": found.size.rules}), data)]
    return [Item("rules" if number == 1 else "rules:" + str(number), WARNING, notice,
                 data if number == 1 else group)
            for number, (notice, group) in enumerate(lines, 1)]


def _in_file_order(pairs: "list[tuple[str, Any]]", rules_rel: str) -> "list[tuple[str, list[Any]]]":
    """(path, values) groups, ``Regole.md`` first, values in file order."""
    groups: dict[str, list[Any]] = {}
    for rel, value in pairs:
        groups.setdefault(rel, []).append(value)
    return sorted(groups.items(), key=lambda kv: kv[0] != rules_rel)


def _rules_lines(found: rules_mod.Check, rules_rel: str, detail_rel: str
                 ) -> "list[tuple[Notice, dict[str, Any]]]":
    """The human lines of the rule findings with each line's own data. A
    kind with one name in a file keeps the rule module's own line."""
    out: list[tuple[Notice, dict[str, Any]]] = []
    if found.only_rules:
        out.append((Notice("rules.only_in_rules", {"names": _names(list(found.only_rules)), "path": detail_rel}),
                    {"path": rules_rel, "count": len(found.only_rules), "items": list(found.only_rules)}))
    if found.only_detail:
        out.append((Notice("rules.only_in_detail", {"names": _names(list(found.only_detail)), "path": rules_rel}),
                    {"path": detail_rel, "count": len(found.only_detail), "items": list(found.only_detail)}))
    for rel, names in _in_file_order(list(found.duplicates), rules_rel):
        if len(names) == 1:
            notice = Notice("rules.duplicate_name", {"name": names[0], "path": rel})
        else:
            notice = Notice("health.rules_duplicate_names", {"path": rel, "count": len(names),
                                                             "names": _names(names, health_words.MORE_M)})
        out.append((notice, {"path": rel, "count": len(names), "items": names}))
    for rel, entries in _in_file_order([(p, (n, m)) for p, n, m in found.incomplete], rules_rel):
        group = {"path": rel, "count": len(entries), "items": [{"name": n, "missing": list(m)} for n, m in entries]}
        if len(entries) == 1:
            name, missing = entries[0]
            notice = Notice("rules.fields_missing", {"name": name, "path": rel,
                                                     "fields": rules_mod.field_labels(missing)})
        else:
            fields = list(dict.fromkeys(f for _n, missing in entries for f in missing))
            notice = Notice("health.rules_fields_missing", {
                "path": rel, "count": len(entries), "fields": rules_mod.field_labels(fields),
                "what": health_words.RULE_ITEMS["rules_detail" if rel == detail_rel else "rules"], "names": _names([n for n, _m in entries])})
        out.append((notice, group))
    for rel, entries in _in_file_order([(p, (n, line)) for p, n, line in found.unclear], rules_rel):
        group = {"path": rel, "count": len(entries), "items": [{"name": n, "line": line} for n, line in entries]}
        if len(entries) == 1:
            notice = Notice("rules.item_unclear", {"name": entries[0][0], "path": rel, "line": entries[0][1]})
        else:
            said = [lang.message("health.rules_unclear_item", name=n, line=line) for n, line in entries]
            notice = Notice("health.rules_unclear", {"path": rel, "count": len(entries), "names": _names(said)})
        out.append((notice, group))
    projects = list(found.pointer_duplicates)
    if len(projects) == 1:
        out.append((Notice("rules.pointer_duplicate", {"project": projects[0], "path": rules_rel}),
                    {"path": rules_rel, "count": 1, "items": projects}))
    elif projects:
        out.append((Notice("health.rules_pointer_duplicates", {"path": rules_rel, "count": len(projects),
                                                               "names": _names(projects, health_words.MORE_M)}),
                    {"path": rules_rel, "count": len(projects), "items": projects}))
    return out


# --- work receipts, old sessions, lessons, knowledge notes --------------------
def receipt_items(gate: fsio.Gate, now: datetime.datetime) -> list[Item]:
    """Receipt coverage (how many sessions with edits have a
    receipt; the save debt of the last ``closed_session_keep_days``), and
    sessions past the open window that no opening has closed yet."""
    days = settings.default("closed_session_keep_days")
    try:
        found = session.coverage(gate, days=days, now=now)
    except OSError:  # the session records cannot be listed: "none" would be a guess
        return [Item("receipts", UNKNOWN, Notice("health.sessions_unreadable", {"path": gate.workspace.sessions_dir}),
                     {"days": days})]
    data = {"days": days, "edited": found.edited, "covered": found.covered, "missing": len(found.missing),
            "open_edited": found.open_edited, "unreadable": found.unreadable}
    out = []
    if not found.edited:
        out.append(Item("receipts", OK, Notice("health.receipts_none", {"days": days}), data))
    elif not found.covered:
        out.append(Item("receipts", WARNING, Notice("health.receipts_unsaved", {"days": days, "edited": found.edited}),
                        data))
    elif found.missing:
        out.append(Item("receipts", WARNING, Notice("health.receipts_missing", {
            "days": days, "edited": found.edited, "covered": found.covered, "missing": len(found.missing)}), data))
    else:
        out.append(Item("receipts", OK, Notice("health.receipts", {"days": days, "edited": found.edited}), data))
    if found.unreadable:  # some records could not be read: the counts may be short
        if out[0].level == OK:
            out[0] = Item(out[0].key, UNKNOWN, out[0].notice, out[0].data)
        out.append(Item("sessions:unreadable", UNKNOWN, Notice("health.sessions_damaged", {"count": found.unreadable}),
                        {"count": found.unreadable}))
    if found.stale:
        out.append(Item("sessions", WARNING, Notice("health.stale_sessions", {
            "count": len(found.stale), "owing": len(found.stale_owing),
            "hours": settings.default("open_session_hours")}),
            {"stale": len(found.stale), "owing": len(found.stale_owing)}))
    return out


def lessons_item(gate: fsio.Gate) -> Item:
    rel = paths.ROLES["lesson_candidates"]
    try:
        count = records.open_lesson_count(gate)
    except (OSError, fsio.Unreadable):
        return Item("lessons", UNKNOWN, Notice("health.memory_unreadable", {"path": rel}), {"path": rel})
    if not count:
        return Item("lessons", OK, Notice("health.lessons_none", {}), {"open": 0})
    return Item("lessons", OK, Notice("health.lessons", {"count": count}), {"open": count})


_NOTE_SUFFIXES = (".md", ".markdown")


def knowledge_item(vault: str, now: datetime.datetime) -> Item:
    """Days since a knowledge note last changed (the newest modification
    time of a Markdown file in the knowledge folder; hidden ones left out)."""
    rel = paths.ROLES["knowledge_dir"]
    folder = paths.from_vault_relpath(vault, rel)
    newest: Optional[tuple[float, str]] = None
    failed: list[OSError] = []
    for current, dirs, files in os.walk(folder, onerror=failed.append):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if name.startswith(".") or not name.lower().endswith(_NOTE_SUFFIXES):
                continue
            path = os.path.join(current, name)
            try:
                changed = os.stat(path).st_mtime
            except OSError:
                continue
            if newest is None or changed > newest[0]:
                newest = (changed, path)
    if failed and not (len(failed) == 1 and isinstance(failed[0], FileNotFoundError)):
        raise failed[0]
    if newest is None:
        return Item("knowledge", OK, Notice("health.knowledge_none", {"path": rel}), {"notes": False})
    when = datetime.datetime.fromtimestamp(newest[0], datetime.timezone.utc)
    note = paths.to_vault_relpath(vault, newest[1])
    days = _days(when, now)
    return Item("knowledge", OK, Notice("health.knowledge", {"ago": health_words.ago(days), "path": note}),
                {"notes": True, "days": days, "path": note, "changed": when.isoformat(timespec="seconds")})


# --- role renames ------------------------------------------------------------------
def renames_items(vault: str) -> list[Item]:
    """A former role name still standing beside the current one: the system
    reads only the current one (nothing was moved or merged). A record of
    the renames that cannot be read: nothing is renamed until it is fixed."""
    try:
        renames.read_record(fsio.Gate(vault))
    except renames.RecordUnreadable:
        rel = paths.renames_relpath()
        return [Item("renames", WARNING, Notice("renames.record_unreadable", {"path": rel}), {"path": rel})]
    return [Item("renames", WARNING, Notice("health.renames_conflict", {"old": p.old_name, "new": p.new_name}),
                 {"old": p.old, "new": p.new}) for p in renames.conflicts(vault)]


def renames_links_item(vault: str) -> Optional[Item]:
    """After the knowledge folder was renamed: notes (memory folder,
    receipts and views left out: history) that still link into its former
    name. None for a vault whose folder was never renamed."""
    pair = next((p for p in renames.pairs() if p.role == "knowledge_dir"), None)
    if pair is None or not renames.knowledge_moved(vault):
        return None
    found = renames.links_to_former(vault)
    params = {"old": pair.old, "new": pair.new}
    if not found:
        return Item("renames_links", OK, Notice("health.renames_links_none", params), {"count": 0})
    return Item("renames_links", WARNING, Notice("health.renames_links", dict(
        params, count=len(found), names=health_words.names(found, settings.default("health_names_max")))),
        {"count": len(found), "paths": found})


# --- request folder, backups, contradiction scan ------------------
def inbox_item(vault: str, now: datetime.datetime) -> Item:
    rel = paths.inbox_relpath()
    folder = paths.vault_layout(vault).inbox_dir
    if (os.path.lexists(folder) and not os.path.isdir(folder)) or \
            (os.path.isdir(folder) and not os.access(folder, os.R_OK | os.X_OK)):
        return Item("inbox", UNKNOWN, Notice("health.inbox_unreadable", {"path": rel}), {"path": rel})
    found = session.stale_inputs(vault, now=now)
    if not found.count:
        return Item("inbox", OK, Notice("health.inbox_none", {}), {"count": 0, "path": rel})
    days = found.oldest.days if found.oldest is not None else 0
    return Item("inbox", WARNING, Notice("health.inbox", {"count": found.count, "path": rel,
                                                          "ago": health_words.ago(days)}),
                {"count": found.count, "oldest_days": days, "path": rel})


def backups_item(workspace: paths.Workspace, now: datetime.datetime) -> Item:
    try:
        count, oldest = fsio.backup_overview(workspace)
    except OSError:
        return Item("backups", UNKNOWN, Notice("health.backups_unreadable", {"path": workspace.backups_dir}), {})
    if not count or oldest is None:
        return Item("backups", OK, Notice("health.backups_none", {}), {"count": 0})
    days = _days(oldest, now)
    return Item("backups", OK, Notice("health.backups", {"count": count, "ago": health_words.ago(days)}),
                {"count": count, "oldest_days": days, "oldest": oldest.isoformat(timespec="seconds")})


REVIEW_FIELD = "last_contradiction_scan"  # in the content review file (formats.CONTENT_REVIEW)


def review_item(vault: str, now: datetime.datetime) -> Item:
    """Days since the last contradiction scan; "never" when it never ran. The content check
    writes the date; this only reads it."""
    rel = paths.content_review_relpath()
    exists, data = _vault_json(vault, rel)
    if not exists:
        return Item("review", OK, Notice("health.review_never", {}), {"never": True})
    when = _parse_time(data.get(REVIEW_FIELD)) if isinstance(data, dict) else None
    if formats.check(formats.CONTENT_REVIEW, data) != formats.OK or (when is None and data.get(REVIEW_FIELD)):
        return Item("review", UNKNOWN, Notice("health.review_unreadable", {"path": rel}), {"path": rel})
    if when is None:
        return Item("review", OK, Notice("health.review_never", {}), {"never": True})
    if when > now:  # a date to come cannot be the last scan's
        return Item("review", UNKNOWN, Notice("health.review_future", {"path": rel}), {"path": rel, "future": True})
    days = _days(when, now)
    return Item("review", OK, Notice("health.review", {"ago": health_words.ago(days)}),
                {"never": False, "days": days, "last": when.isoformat(timespec="seconds")})


# --- version control: a merge rule that hides conflicts; other copies -------
_MEMORY_FILE_ROLES = ("core", "rules", "rules_detail", "last_session", "open_topics", "diary", "decisions",
                      "lesson_candidates")
_HARMLESS_MERGE = ("text", "binary")  # git's own drivers that leave a conflict visible


def _git_top(vault: str) -> Optional[str]:
    """The working tree's top folder: the nearest folder holding ``.git``."""
    current = os.path.realpath(vault)
    while True:
        if os.path.lexists(os.path.join(current, paths.GIT_DIR)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _git_folder(top: str) -> Optional[str]:
    """The real git folder of a working tree (``.git`` may be a file that
    points to it)."""
    marker = os.path.join(top, paths.GIT_DIR)
    if os.path.isdir(marker):
        return marker
    with open(marker, "rb") as handle:
        first = handle.read().decode("utf-8", "replace").strip().splitlines()
    if first and first[0].startswith(paths.GIT_DIR_LINE):
        target = first[0][len(paths.GIT_DIR_LINE):].strip()
        return os.path.normpath(os.path.join(top, target))
    return None


def _attribute_lines(path: str) -> list[str]:
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return []


def _merge_rules(lines: list[str], relpath: str) -> Optional[str]:
    """The ``merge`` attribute these lines give ``relpath`` (relative to
    the attributes file's folder): the last matching line wins; "" when
    unset (``-merge``, ``!merge``), None when no line speaks of it. Plain
    glob matching, as for the ``.gitignore`` advice (known limit: ``**``
    and macros are not followed)."""
    value: Optional[str] = None
    for raw in lines:
        words = raw.strip().split()
        if not words or words[0].startswith("#"):
            continue
        if not _covered(relpath, words[0]):
            continue
        for word in words[1:]:
            if word.startswith("merge="):
                value = word.split("=", 1)[1]
            elif word in ("-merge", "!merge"):
                value = ""
            elif word == "merge":
                value = "text"
    return value


def git_item(vault: str) -> Optional[Item]:
    """In version control, a ``merge`` attribute on a memory file that
    merges by itself (``union`` or a driver of the user's own) hides a
    conflict between two computers. Outside version
    control: nothing to say here (the copies line says it)."""
    top = _git_top(vault)
    if top is None:
        return None
    vault_real = os.path.realpath(vault)
    folder = _git_folder(top)
    found: dict[str, tuple[str, str]] = {}  # memory file -> (driver, attributes file)
    for role in _MEMORY_FILE_ROLES:
        target = os.path.join(vault_real, *paths.ROLES[role].split("/"))
        below = os.path.relpath(target, top).split(os.sep)
        sources: list[tuple[str, str]] = []
        for depth in range(len(below)):
            base = os.path.join(top, *below[:depth])
            sources.append((os.path.join(base, paths.GITATTRIBUTES_FILE), "/".join(below[depth:])))
        if folder is not None:
            sources.append((os.path.join(folder, *paths.GIT_INFO_ATTRIBUTES), "/".join(below)))
        value, where = None, ""
        for path, relpath in sources:
            got = _merge_rules(_attribute_lines(path), relpath)
            if got is not None:
                value, where = got, path
        if value and value not in _HARMLESS_MERGE:
            found[paths.ROLES[role]] = (value, where)
    if not found:
        return Item("git", OK, Notice("health.git_merge_ok", {}), {"merge": []})
    drivers = sorted({d for d, _w in found.values()})
    sources = sorted({w for _d, w in found.values()})
    shown = [os.path.relpath(w, top) for w in sources]
    return Item("git", WARNING, Notice("health.git_merge", {
        "path": health_words.LIST_JOIN.join(shown), "driver": health_words.LIST_JOIN.join(drivers),
        "names": _names(sorted(found), health_words.MORE_M)}),
        {"merge": [{"file": f, "driver": d, "source": os.path.relpath(w, top)} for f, (d, w) in sorted(found.items())]})


def copies_item(vault: str) -> Item:
    """The backup state: only two signs are looked for,
    version control and a known cloud sync folder; without either the line
    says it does not know and that the vault may have no other copy. An
    information line either way (owner decision, 2026-12-10)."""
    git = in_git(vault)
    service = paths.sync_service(vault)
    data = {"git": git, "sync": service}
    if git and service:
        return Item("copies", OK, Notice("health.copies_both", {"service": service}), data)
    if git:
        return Item("copies", OK, Notice("health.copies_git", {}), data)
    if service:
        return Item("copies", OK, Notice("health.copies_cloud", {"service": service}), data)
    # owner decision (2026-12-10): an information line; it never changes the
    # report's status, the "maybe no other copy" sentence stays in it
    return Item("copies", OK, Notice("health.copies_unknown", {}), dict(data, known=False))


# ---------------------------------------------------------------------------
# putting it together: every check on its own (one that fails
# says "unknown"; the report goes on)
# ---------------------------------------------------------------------------
def _checked(key: str, check: Any) -> list[Item]:
    """Run one check. An exception becomes an "unknown" item under ``key``
    (the check's id); the error's type only, never its text."""
    try:
        found = check()
    except Exception as exc:  # noqa: BLE001 - one failing check never stops the report
        return [Item(key, UNKNOWN, Notice("health.check_failed", {"check": key.split(":")[0]}),
                     {"error": type(exc).__name__})]
    if found is None:
        return []
    return list(found) if isinstance(found, (list, tuple)) else [found]


def core(vault: str, *, workspace: Optional[paths.Workspace] = None,
         now: Optional[datetime.datetime] = None) -> Report:
    """The core health report of one vault."""
    root = os.path.abspath(vault)
    ws = workspace if workspace is not None else paths.workspace_for(root)
    return Report(tuple(_core_items(root, ws, now)))


def _core_items(root: str, ws: paths.Workspace, now: Optional[datetime.datetime]) -> list[Item]:
    items: list[Item] = []
    items += _checked("pending", lambda: pending(ws))
    items += _checked("version", lambda: version_item(root))
    items += _checked("withdrawn", lambda: withdrawn_item(root, ws))
    items += _checked("newer", lambda: newer_item(root, ws))
    items += _checked("interpreter", lambda: interpreter_item(ws))
    client_ids: list[str] = []

    def clients() -> None:
        client_ids.extend(installed_clients(root))
    items += _checked("hooks", clients)
    for client_id in client_ids:
        items += _checked("hooks:" + client_id, lambda c=client_id: hooks_item(root, c, ws))
        items += _checked("events:" + client_id, lambda c=client_id: events_item(ws, c, root))
        if client_id == spec.CODEX.id:
            items += _checked("writable:" + client_id, lambda: writable_item(root, ws))
    items += _checked("memory", lambda: memory_items(root, ws, now))
    for client_id in client_ids:
        items += _checked("opening:" + client_id, lambda c=client_id: opening_item(root, ws, c, now))
    items += _checked("ignore", lambda: ignore_item(root, client_ids))
    items += _checked("renames", lambda: renames_items(root))
    return unused_clients(items)


def unused_clients(items: list[Item]) -> list[Item]:
    """Every client is set up (owner's decision, 2026-12-20), so most
    vaults have a client the person never uses there. Its lines are
    information, not a warning: no event since it was set up, once
    another client's hooks did run; Codex's hooks not approved while Codex
    has sent no event (the line says what to do if they start using it)."""
    proved = any(i.key.startswith("events:") and i.level == OK for i in items)
    silent = {i.key.partition(":")[2] for i in items
              if i.key.startswith("events:") and i.notice.key == "health.events_unknown"}
    out = []
    for item in items:
        if proved and item.key.startswith("events:") and item.notice.key == "health.events_unknown":
            item = Item(item.key, OK, Notice("health.events_unused", item.notice.params), item.data)
        elif item.notice.key == "health.hooks_unapproved" and item.key.partition(":")[2] in silent:
            item = Item(item.key, OK, Notice("health.hooks_unapproved_unused", item.notice.params), item.data)
        out.append(item)
    return out


def full(vault: str, *, workspace: Optional[paths.Workspace] = None,
         now: Optional[datetime.datetime] = None) -> Report:
    """The whole health report: the core, then the
    hooks' errors and counts, what the opening shows of each memory file,
    the index, the rules' pairing, receipts and sessions, lessons,
    knowledge notes, the request folder, backups, the contradiction scan,
    version control and the vault's other copies. Reads only: nothing is
    written, refreshed or fixed."""
    root = os.path.abspath(vault)
    ws = workspace if workspace is not None else paths.workspace_for(root)
    moment = cards.aware(now)
    gate = fsio.Gate(root, workspace=ws, caller=fsio.HOOK)
    items = _core_items(root, ws, now)
    ran = any_runs(root, ws)
    items += _checked("errors", lambda: errors_item(ws, moment, ran))
    items += _checked("turns", lambda: turns_items(ws, moment))
    items += _checked("guard", lambda: guard_item(ws, ran))
    items += _checked("shared_counts", lambda: shared_counts_item(root))
    for opening in [i for i in items if i.key.startswith("opening:")]:
        items += _checked("shown:" + opening.data.get("client", ""), lambda o=opening: shown_item(o))
    items += _checked("memory", lambda: growing_items(gate))
    items += _checked("rules", lambda: rules_items(gate))
    items += _checked("receipts", lambda: receipt_items(gate, moment))
    items += _checked("lessons", lambda: lessons_item(gate))
    items += _checked("knowledge", lambda: knowledge_item(root, moment))
    items += _checked("renames_links", lambda: renames_links_item(root))
    items += _checked("index", lambda: index_items(root, ws))
    items += _checked("inbox", lambda: inbox_item(root, moment))
    items += _checked("backups", lambda: backups_item(ws, moment))
    items += _checked("review", lambda: review_item(root, moment))
    items += _checked("git", lambda: git_item(root))
    items += _checked("copies", lambda: copies_item(root))
    return Report(tuple(items))
