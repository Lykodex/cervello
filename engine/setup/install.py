"""The installer.

One function, :func:`install`, serves three modes:

* **install**: nothing of the system in the vault yet (no active version);
* **repair**: the same version is installed (running it twice changes
  nothing; on a second machine or after a move it writes this machine's
  hook commands and interpreter record);
* **upgrade** (``upgrade_from``): the new package's setup step, run by the
  upgrade in a separate process. It does not touch the active version mark
  or the transaction log (both belong to the upgrade).

A different version already installed is not installed over: the upgrade
path is the way.

Every step is planned first by the same code that applies it. The plan
(``plan=True``) reads only: vault and machine stay the same byte for byte.
Anything that must stop the installation (another memory system's traces,
an ambiguous memory folder; a managed file changed by hand; a registry
file the installer cannot read) stops it before the first write. Writes go
through ``fsio`` under the vault's write lock; each changed file's previous
state is kept as a backup in the workspace (``fsio``). The client's
permission settings and its own memory setting are never touched; Codex's
writable folders only when the user said yes (``codex_writable``,
:mod:`engine.setup.codex_config`).
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

from engine import formats, fsio, health, lang, naming, paths, renames, settings
from engine.clients import spec
from engine.lang import health_words, install_words
from engine.settings import Notice
from engine.setup import assets, block, claude_permission, codex_config, detect, managed, starters
from engine.setup import entry as entry_mod
from engine.setup import hooks as hook_reg
from engine.upgrade import shortcut

# --- report statuses and exit codes ------------------------------------------
DONE = "done"
UNCHANGED = "unchanged"
PLAN = "plan"
STOPPED = "stopped"
BUSY = "busy"
ERROR = "error"
EXIT_CODES = {DONE: 0, UNCHANGED: 0, PLAN: 0, STOPPED: 3, BUSY: 4, ERROR: 5}  # boundaries: number-ok
USAGE_EXIT = 2

# --- modes ------------------------------------------------------------------
INSTALL = "install"
REPAIR = "repair"
UPGRADE = "upgrade"
REMOVE_MODE = "remove"

# --- step actions -----------------------------------------------------------
CREATE = "create"
WRITE = "write"
SAME = "unchanged"
REMOVE = "remove"
KEEP = "keep"
CONFLICT = "conflict"
COPY = "copy"
CHANGES = (CREATE, WRITE, REMOVE, COPY)

# Workspace entries a moved vault does not take over: the lock, this
# machine's interpreter record, the transaction log, the index (rebuilt),
# write intents of another run.
INHERIT_SKIP = (paths.LOCK_FILE, paths.INTERPRETER_FILE, paths.TRANSACTION_LOG_FILE, paths.INTENTS_DIR,
                paths.HOOK_STATE_FILE,  # a positive hook result needs a real event
                paths.INDEX_FILE, paths.INDEX_LOCK_FILE, paths.PYCACHE_DIR) \
    + tuple(paths.INDEX_FILE + s for s in paths.INDEX_COMPANION_SUFFIXES)


@dataclass
class Step:
    kind: str  # engine, active, entry, block, skill, hooks, ignore, starters, template, renames, interpreter,
    # workspace, registry
    path: str  # in-vault path, or a machine path for the machine steps
    action: str
    status: str = ""  # fsio status once applied
    notice: Optional[Notice] = None
    run: Optional[Callable[[], Any]] = field(default=None, repr=False, compare=False)

    def as_json(self) -> dict:
        out = {"kind": self.kind, "path": self.path, "action": self.action}
        if self.status:
            out["status"] = self.status
        if self.notice is not None:
            out["notice"] = render(self.notice)
        return out


@dataclass
class Report:
    command: str
    status: str
    vault: str
    mode: str = ""
    version: Optional[str] = None
    client: str = ""
    clients: list[str] = field(default_factory=list)  # every client set up (the first is ``client``)
    interpreter: str = ""
    interpreter_version: str = ""
    steps: list[Step] = field(default_factory=list)
    findings: list[Notice] = field(default_factory=list)  # why it stopped
    notices: list[Notice] = field(default_factory=list)  # information
    sensitive: list[str] = field(default_factory=list)
    ignore_suggestion: list[str] = field(default_factory=list)  # lines for the user's root .gitignore
    ignore_optional: list[str] = field(default_factory=list)  # optional lines, shown with the ones above
    # Codex only: whether its sandbox lets commands write this vault's
    # workspace ("project", "user", "planned", "missing", "unknown"), the
    # folder, the settings file and the lines to add (closing message)
    codex_writable: Optional[dict] = None
    # Claude Code only: its allow rules for our commands ("present", "added",
    # "planned", "missing", "partial": one of them there, "unsettable"), and
    # the rules not there before this run; None without Claude Code
    claude_allow: Optional[str] = None
    claude_allow_missing: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.status]

    def changes(self) -> list[Step]:
        return [s for s in self.steps if s.action in CHANGES]

    def as_json(self) -> dict:
        return {"command": self.command, "status": self.status, "vault": self.vault, "mode": self.mode,
                "version": self.version, "client": self.client, "clients": list(self.clients or [self.client]),
                "interpreter": self.interpreter,
                "interpreter_version": self.interpreter_version,
                "steps": [s.as_json() for s in self.steps],
                "findings": [render(n) for n in self.findings], "notices": [render(n) for n in self.notices],
                "sensitive_folders": list(self.sensitive), "agent_note": self.agent_note(),
                "ignore_suggestion": list(self.ignore_suggestion),
                "ignore_optional": list(self.ignore_optional),
                "ignore_suggestion_message": render(self.ignore_notice())["message"]
                if self.ignore_suggestion else None,
                "codex_writable": self.codex_writable, "claude_allow": self.claude_allow,
                "claude_allow_missing": list(self.claude_allow_missing)}

    def ignore_notice(self) -> Notice:
        return health.ignore_notice(self.ignore_suggestion, self.ignore_optional)

    def agent_note(self) -> Optional[str]:
        """What the agent does next, for the machine output only (the person's text speaks to the person)."""
        if self.status == STOPPED and any(asks(n) for n in self.findings):
            return lang.message("setup.stop_ask_agent")
        return None


def asks(notice: Notice) -> bool:
    """A finding the user answers (another system's trace, more than one
    memory folder): ``--proceed`` goes on once they said yes."""
    return notice.key.startswith("setup.other_") or notice.key == "setup.memory_ambiguous"


def render(notice: Notice) -> dict:
    return {"key": notice.key, "message": health.render(notice)}


def unreadable_notice(root: str, error: fsio.Unreadable) -> Notice:
    path = str(getattr(error, "path", "") or "")
    try:
        path = paths.to_vault_relpath(root, path)
    except ValueError:
        pass
    return Notice("setup.file_unreadable", {"path": path})


class _Stop(Exception):
    """A write failed while applying: the run ends there."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


# ===========================================================================
# package and vault state
# ===========================================================================
def package_version(root: Optional[str] = None) -> Optional[str]:
    """The version number of the package this engine runs from."""
    try:
        text = fsio.read_text(os.path.join(root or paths.package_root(), paths.VERSION_FILE)).text.strip()
        paths.engine_version_relpath(text)
    except (OSError, fsio.Unreadable, ValueError):
        return None
    return text


def package_files(root: Optional[str] = None) -> dict[str, bytes]:
    """Path below the version folder -> bytes, for every file to install
    (``paths.PACKAGE_PARTS``; cache folders and hidden names left out)."""
    base = root or paths.package_root()
    out: dict[str, bytes] = {}
    for part in paths.PACKAGE_PARTS:
        full = os.path.join(base, part)
        if os.path.isfile(full):
            with open(full, "rb") as handle:
                out[part] = handle.read()
            continue
        for folder, dirs, files in os.walk(full):
            dirs[:] = sorted(d for d in dirs if d not in paths.COPY_SKIPPED and not d.startswith("."))
            for name in sorted(files):
                if name.startswith(".") or name.endswith((".pyc", ".pyo")):
                    continue
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, base).replace(os.sep, "/")
                with open(path, "rb") as handle:
                    out[rel] = handle.read()
    return out


def _read(gate: fsio.Gate, rel: str) -> Optional[fsio.TextFile]:
    """The file, or None when it does not exist. Unreadable raises."""
    try:
        return gate.read(rel)
    except FileNotFoundError:
        return None


def active_version(gate: fsio.Gate) -> Optional[str]:
    try:
        found = _read(gate, paths.active_marker_relpath())
    except (OSError, fsio.Unreadable, ValueError):
        return None
    if found is None:
        return None
    text = found.text.strip()
    try:
        paths.engine_version_relpath(text)
    except ValueError:
        return None
    return text


def pending_operation(workspace: paths.Workspace) -> Optional[str]:
    """The operation of a half-finished transaction ("?" when its log is
    unreadable), or None."""
    try:
        with open(workspace.transaction_log, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "?"
    operation = data.get("operation") if isinstance(data, dict) else None
    return operation if isinstance(operation, str) and operation else "?"


def in_git(vault: str) -> bool:
    return health.in_git(vault)


# --- 0.9.0's section in the root .gitignore (read only to take it out, 0.9.1) ---
IGNORE_START = "# " + naming.BLOCK_TAG + ":inizio"
IGNORE_END = "# " + naming.BLOCK_TAG + ":fine"


def find_ignore_section(text: str) -> Optional[tuple[int, int]]:
    """(start, end) character offsets of our section, end after its line
    break; None when there is none (or only half of it)."""
    lines = text.split("\n")
    offset, start = 0, None
    for line in lines:
        if line.strip() == IGNORE_START and start is None:
            start = offset
        elif line.strip() == IGNORE_END and start is not None:
            end = offset + len(line)
            return start, min(end + 1, len(text))
        offset += len(line) + 1
    return None


def ignore_without(text: str) -> str:
    found = find_ignore_section(text)
    if found is None:
        return text
    start, end = found
    return text[:start] + text[end:]


# ===========================================================================
# planning context
# ===========================================================================
@dataclass
class _Context:
    root: str
    gate: fsio.Gate
    client: spec.ClientSpec
    version: str
    package: str
    interpreter: str
    interpreter_version: str
    mode: str
    force: bool
    proceed: bool
    inherit: bool
    upgrade_from: Optional[str]
    installed: Optional[str]
    registry: Optional[managed.Registry]
    digest: str
    now: datetime.datetime
    entries: list[managed.Entry] = field(default_factory=list)
    findings: list[Notice] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    clients: tuple[spec.ClientSpec, ...] = ()  # every client to set up: ``client`` first, then those installed
    new_clients: tuple[str, ...] = ()  # ids not installed before (another system's hooks are looked for)
    codex_writable: bool = False  # the user said yes: the workspace goes into Codex's writable folders
    claude_allow: bool = False  # the user said yes: Claude Code's allow rule for our commands
    claude_allow_state: Optional[str] = None  # see Report.claude_allow
    claude_allow_missing: tuple[str, ...] = ()  # the rules not there before this run

    def reg(self, path: str, kind: Optional[str] = None) -> Optional[managed.Entry]:
        if self.registry is None or not self.registry.readable:
            return None
        return self.registry.get(path, kind)


def _check(result: Any, rel: str) -> Any:
    status = getattr(result, "status", None)
    if status not in (fsio.WRITTEN, fsio.UNCHANGED):
        notice = getattr(result, "notice", None) or Notice("setup.write_failed", {"path": rel})
        raise _Stop(notice)
    return result


# --- engine copy ------------------------------------------------------------
def _engine_steps(ctx: _Context) -> list[Step]:
    rel = paths.engine_version_relpath(ctx.version)
    dest = paths.from_vault_relpath(ctx.root, rel)
    if os.path.isdir(dest) and os.path.realpath(dest) == os.path.realpath(ctx.package):
        return [Step("engine", rel, SAME)]  # running from the installed copy itself
    files = package_files(ctx.package)
    if not os.path.lexists(dest):
        return [Step("engine", rel, CREATE, run=lambda: _check(fsio.write_tree(ctx.gate, rel, files), rel))]
    differing = []
    for name, data in files.items():
        try:
            with open(os.path.join(dest, *name.split("/")), "rb") as handle:
                if handle.read() == data:
                    continue
        except OSError:
            pass
        differing.append(name)
    if not differing:
        return [Step("engine", rel, SAME)]
    if not ctx.force:
        return [Step("engine", rel, CONFLICT, notice=Notice("setup.engine_modified", {"path": rel}))]

    def rewrite() -> None:
        for name in differing:
            target = rel + "/" + name
            _check(ctx.gate.write(target, files[name].decode("utf-8")), target)
    return [Step("engine", rel, WRITE, run=rewrite)]


def _active_step(ctx: _Context) -> list[Step]:
    if ctx.mode == UPGRADE:
        return []
    rel = paths.active_marker_relpath()
    if ctx.installed == ctx.version:
        return [Step("active", rel, SAME)]
    text = ctx.version + "\n"
    return [Step("active", rel, WRITE if ctx.installed else CREATE,
                 run=lambda: _check(ctx.gate.write(rel, text), rel))]


# --- a single managed file (entry file) ---------------------------------------
def _managed_file_step(ctx: _Context, kind: str, rel: str, new: str, *, foreign_key: str,
                       ours: Optional[Callable[[str], bool]] = None) -> Step:
    """``ours``: tells the file this system wrote without a registry entry
    (a vault cloned to another computer, where the registry is not)."""
    current = _read(ctx.gate, rel)
    new_print = fsio.fingerprint(new)
    known = ctx.reg(rel, kind)
    ctx.entries.append(managed.Entry(rel, kind, new_print))
    if current is None:
        return Step(kind, rel, CREATE, run=lambda: _check(ctx.gate.create(rel, new), rel))
    if current.fingerprint == new_print:
        return Step(kind, rel, SAME)
    recognised = known is None and ours is not None and ours(current.text)
    if (known is not None and current.fingerprint == known.fingerprint) or recognised or ctx.force:
        return Step(kind, rel, WRITE, run=lambda: _check(ctx.gate.write(rel, new, expected=current.fingerprint), rel))
    ctx.entries.pop()
    key = "setup.managed_modified" if known is not None else foreign_key
    return Step(kind, rel, CONFLICT, notice=Notice(key, {"path": rel}))


# --- update shortcut (text from engine.upgrade.shortcut) ----------
_PROBE_PATH = "/probe/python3"


def is_shortcut_text(text: str) -> bool:
    """The shortcut as this version writes it, for any interpreter path: the
    shortcut holds this computer's path, so it is not in the registry part
    that goes with the vault (0.9.1)."""
    probe = shortcut.render(_PROBE_PATH)
    at = probe.index(_PROBE_PATH)
    head, tail = probe[:at - 1], probe[at + len(_PROBE_PATH) + 1:]  # the path's quotes are one character each
    body = fsio.normalize_text(text)
    middle = body[len(head):len(body) - len(tail)] if len(body) >= len(head) + len(tail) else None
    return middle is not None and body.startswith(head) and body.endswith(tail) and middle.startswith(
        probe[at - 1]) and "\n" not in middle


def _shortcut_steps(ctx: _Context) -> list[Step]:
    """The update shortcut: a managed file like the entry file, written with
    the interpreter this setup records, then made runnable."""
    rel = paths.update_shortcut_relpath()
    step = _managed_file_step(ctx, managed.SHORTCUT, rel, shortcut.render(ctx.interpreter),
                              foreign_key="setup.shortcut_foreign", ours=is_shortcut_text)
    runnable = lambda: _check(fsio.set_executable(ctx.gate, rel), rel)  # noqa: E731
    if step.run is not None:
        write = step.run
        step.run = lambda: (write(), runnable())
    elif step.action == SAME and not os.access(paths.from_vault_relpath(ctx.root, rel), os.X_OK):
        return [Step(managed.SHORTCUT, rel, WRITE, run=runnable)]
    return [step]


# --- block --------------------------------------------------------------------
_BLOCK_ACTIONS = {block.CREATED: CREATE, block.INSERTED: WRITE, block.REFRESHED: WRITE, block.REMOVED: WRITE,
                  block.UNCHANGED: SAME, block.IMPORTS: SAME}


def _block_steps(ctx: _Context) -> list[Step]:
    """The block in the shared file and in every client's own instruction
    file (each path once: two clients share the shared file)."""
    steps: list[Step] = []
    done: set[str] = set()
    for client in ctx.clients or (ctx.client,):
        steps += _client_block_steps(ctx, client, done)
    return steps


def _client_block_steps(ctx: _Context, client: spec.ClientSpec, done: set[str]) -> list[Step]:
    preview = block.apply(ctx.root, client, force=ctx.force, preview=True, gate=ctx.gate)
    content_print = fsio.fingerprint(block.render_content())
    steps: list[Step] = []
    first = True
    for change in preview.files:
        if change.path.casefold() in done:
            continue
        done.add(change.path.casefold())
        if change.action in (block.MODIFIED, block.AMBIGUOUS, block.UNCLOSED_CODE, block.FAILED):
            steps.append(Step("block", change.path, CONFLICT, notice=change.notice))
            continue
        action = _BLOCK_ACTIONS.get(change.action, SAME)
        run = None
        if first and preview.status != fsio.CONFLICT:
            def run() -> None:
                result = block.apply(ctx.root, client, force=ctx.force, gate=ctx.gate)
                if result.status not in (fsio.WRITTEN, fsio.UNCHANGED):
                    bad = next((c.notice for c in result.files if c.notice is not None), None)
                    raise _Stop(bad or Notice("setup.write_failed", {"path": change.path}))
            first = False
        steps.append(Step("block", change.path, action, run=run))
        known_block = ctx.reg(change.path, managed.BLOCK)
        known_import = ctx.reg(change.path, managed.IMPORT)
        if change.path == client.own_instruction_file and change.action in (block.CREATED, block.IMPORTS):
            line = (client.import_line or "") + "\n"
            if change.action == block.CREATED:
                ctx.entries.append(managed.Entry(change.path, managed.IMPORT, fsio.fingerprint(line), True))
            elif known_import is not None:
                ctx.entries.append(known_import)  # still the file setup made: removal may delete it
            continue
        if change.action == block.REMOVED:
            continue
        created = change.action == block.CREATED or bool(known_block and known_block.created)
        ctx.entries.append(managed.Entry(change.path, managed.BLOCK, content_print, created))
    return steps


# --- skills -------------------------------------------------------------------
def _files_below(root: str, rel_folder: str) -> list[str]:
    base = paths.from_vault_relpath(root, rel_folder)
    out = []
    for folder, dirs, files in os.walk(base):
        dirs[:] = sorted(dirs)
        for name in sorted(files):
            out.append(rel_folder + "/" + os.path.relpath(os.path.join(folder, name), base).replace(os.sep, "/"))
    return [paths.normalize_relpath(p) for p in out]


def _skill_steps(ctx: _Context) -> list[Step]:
    """The skills in every client's skills folder (a folder two clients
    share is written once)."""
    steps: list[Step] = []
    for skills_dir in dict.fromkeys(c.skills_dir for c in (ctx.clients or (ctx.client,))):
        steps += _skill_steps_in(ctx, skills_dir)
    return steps


def _skill_steps_in(ctx: _Context, skills_dir: str) -> list[Step]:
    steps: list[Step] = []
    for skill in assets.skill_names():
        folder = skills_dir + "/" + skill
        wanted = {paths.normalize_relpath(folder + "/" + rel): text for rel, text in assets.skill_files(skill).items()}
        present = _files_below(ctx.root, folder) if os.path.isdir(paths.from_vault_relpath(ctx.root, folder)) else []
        known = {e.path.casefold(): e for e in (ctx.registry.of_kind(managed.SKILL) if ctx.registry and
                                                ctx.registry.readable else [])
                 if e.path.casefold().startswith(folder.casefold() + "/")}
        if present and not known:
            same = set(p.casefold() for p in present) == set(w.casefold() for w in wanted) and all(
                _read(ctx.gate, rel).fingerprint == fsio.fingerprint(text) for rel, text in wanted.items())
            if not same:  # the user's own skill with the same name: never written over
                steps.append(Step("skill", folder, KEEP, notice=Notice("setup.skill_user_kept",
                                                                       {"skill": skill, "path": folder + "/"})))
                ctx.notices.append(Notice("setup.skill_user_kept", {"skill": skill, "path": folder + "/"}))
                continue
        for rel, text in sorted(wanted.items()):
            new_print = fsio.fingerprint(text)
            current = _read(ctx.gate, rel)
            entry = known.get(rel.casefold())
            ctx.entries.append(managed.Entry(rel, managed.SKILL, new_print))
            if current is None:
                steps.append(Step("skill", rel, CREATE, run=lambda r=rel, t=text: _check(ctx.gate.create(r, t), r)))
            elif current.fingerprint == new_print:
                steps.append(Step("skill", rel, SAME))
            elif (entry is not None and entry.fingerprint == current.fingerprint) or ctx.force:
                steps.append(Step("skill", rel, WRITE, run=lambda r=rel, t=text, e=current.fingerprint:
                                  _check(ctx.gate.write(r, t, expected=e), r)))
            else:
                ctx.entries.pop()
                steps.append(Step("skill", rel, CONFLICT, notice=Notice("setup.managed_modified", {"path": rel})))
        for rel_key, entry in sorted(known.items()):  # a file of ours the package no longer has
            if any(rel_key == w.casefold() for w in wanted):
                continue
            current = _read(ctx.gate, entry.path)
            if current is not None and current.fingerprint == entry.fingerprint:
                steps.append(Step("skill", entry.path, REMOVE,
                                  run=lambda r=entry.path: _check(ctx.gate.remove(r), r)))
    return steps


# --- hooks --------------------------------------------------------------------
def _hooks_steps(ctx: _Context) -> list[Step]:
    steps: list[Step] = []
    for client in ctx.clients or (ctx.client,):
        steps += _client_hooks_steps(ctx, client)
    return steps


def _client_hooks_steps(ctx: _Context, client: spec.ClientSpec) -> list[Step]:
    rel = client.hook_registry_file
    found = _read(ctx.gate, rel)
    current: Any = {}
    if found is not None and found.text.strip():
        try:
            current = json.loads(found.text)
        except ValueError:
            current = None
    if found is not None and not hook_reg.well_formed(current, client.id):
        return [Step("hooks", rel, CONFLICT, notice=Notice("setup.hooks_unreadable", {"path": rel}))]
    document = hook_reg.merged(current, ctx.interpreter, ctx.root, client.id)
    allow_changed = False
    if client.id == spec.CLAUDE_CODE.id:
        allow_changed, document = _claude_allow(ctx, rel, current if isinstance(current, dict) else {}, document)
    old_print = hook_reg.ours_print(current, client.id) if isinstance(current, dict) else None
    new_print = hook_reg.ours_print(document, client.id)
    known = ctx.reg(rel, managed.HOOKS)
    created = found is None or bool(known and known.created)
    # when this client was set up here: kept from the installation that added
    # it; a registry of 0.11.0 has none, so the moment is now (no older event
    # can prove the hooks; 0.11.1)
    added = known.added if known is not None and known.client == client.id and _readable_time(known.added) else \
        ctx.now.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
    ctx.entries.append(managed.Entry(rel, managed.HOOKS, new_print or "", created, client.id, added))
    if found is None:
        text = hook_reg.dump(document)
        return [Step("hooks", rel, CREATE, run=lambda: _check(ctx.gate.create(rel, text), rel))]
    if old_print == new_print and not allow_changed:
        return [Step("hooks", rel, SAME)]
    if old_print is not None and known is not None and old_print != known.fingerprint and not ctx.force:
        ctx.entries.pop()
        return [Step("hooks", rel, CONFLICT, notice=Notice("setup.managed_modified", {"path": rel}))]
    text = hook_reg.dump(document)
    expected = found.fingerprint
    if client.id == spec.CODEX.id and old_print is not None:
        # Codex runs a changed hook only once it is approved again, and says nothing (0.12.5)
        ctx.notices.append(Notice("setup.codex_hooks_changed", {}))
    return [Step("hooks", rel, WRITE, run=lambda: _check(ctx.gate.write(rel, text, expected=expected), rel))]


def _claude_allow(ctx: _Context, rel: str, current: dict, document: dict) -> tuple[bool, dict]:
    """Claude Code's allow rules for our commands and their request files
    (``claude_permission``): added only with the user's yes. The registry
    entry lists the rules setup added; each stays ours as long as it is in
    the file, so an upgrade keeps it, a rule the user took out is not put
    back, and removal takes out only these. A rule the user wrote is theirs:
    kept, never recorded. Returns (the document changes, the document)."""
    known = ctx.reg(rel, managed.PERMISSION)
    there = claude_permission.allowed(current)
    owned = [r for r in claude_permission.decode(known.fingerprint) if r in there] if known is not None else []
    missing = [r for r in claude_permission.rules() if r not in there]
    ctx.claude_allow_missing = tuple(missing)
    added: list[str] = []
    if not missing:
        ctx.claude_allow_state = "present"
    elif not ctx.claude_allow:
        ctx.claude_allow_state = "partial" if there else "missing"
    elif not claude_permission.settable(document):
        ctx.claude_allow_state = "unsettable"
        ctx.notices.append(Notice("setup.claude_allow_unsettable", {
            "path": rel, "rules": claude_permission.shown(missing, install_words.AND)}))
    else:
        ctx.claude_allow_state = "added"  # the closing message says it (plan and result)
        added = missing
        document = claude_permission.with_rules(document, added)
    if owned or added:
        ctx.entries.append(managed.Entry(rel, managed.PERMISSION, claude_permission.encode(owned + added), False,
                                         spec.CLAUDE_CODE.id))
    return bool(added), document


# --- Codex's writable folders (only when the user said yes) --------------------
def _codex_settings(ctx: _Context, rel: str) -> tuple[Optional[fsio.TextFile], bool]:
    """(the vault's Codex settings file or None, readable). A file that
    cannot be read (not text, a link out of the vault) is not ours to judge:
    it is left as it is and the run goes on."""
    try:
        return _read(ctx.gate, rel), True
    except (OSError, fsio.Unreadable, ValueError):
        return None, False


def _codex_writable_steps(ctx: _Context) -> list[Step]:
    """The workspace in the vault's Codex settings: written only with
    ``codex_writable``; without it an earlier entry stays as long as its
    folders are still in the list, and nothing is written."""
    if spec.CODEX.id not in [c.id for c in (ctx.clients or (ctx.client,))]:
        return []
    rel = spec.CODEX_PROJECT_CONFIG
    known = ctx.reg(rel, managed.WRITABLE)
    if not ctx.codex_writable and known is None:
        return []
    found, readable = _codex_settings(ctx, rel)
    if not readable:  # kept as known; nothing written
        if known is not None:
            ctx.entries.append(known)
        if ctx.codex_writable:
            ctx.notices.append(Notice("setup.codex_writable_unchangeable", {"path": rel}))
        return [Step("writable", rel, KEEP)] if ctx.codex_writable else []
    current = fsio.normalize_text(found.text) if found is not None else None
    if not ctx.codex_writable:
        listed = codex_config.listed(current)
        kept = tuple(r for r in known.roots if r in listed)
        if kept:
            ctx.entries.append(managed.Entry(rel, managed.WRITABLE, known.fingerprint, known.created, roots=kept))
        return []
    folder = health.codex_folder(ctx.gate.workspace)
    change = codex_config.add(current, folder, codex_config.user_roots())
    if change.status == codex_config.UNCHANGEABLE:
        ctx.notices.append(Notice("setup.codex_writable_unchangeable", {"path": rel}))
        if known is not None:
            ctx.entries.append(known)
        return [Step("writable", rel, KEEP)]
    if change.status == codex_config.SAME:
        if known is not None:
            ctx.entries.append(known)
        return [Step("writable", rel, SAME)]
    roots = tuple(dict.fromkeys((known.roots if known is not None else ()) + change.added))
    created = found is None or bool(known is not None and known.created)
    ctx.entries.append(managed.Entry(rel, managed.WRITABLE, fsio.fingerprint(change.text), created, roots=roots))
    text = change.text
    expected = found.fingerprint if found is not None else None

    def run() -> None:
        _check(ctx.gate.create(rel, text) if expected is None else ctx.gate.write(rel, text, expected=expected), rel)
        ctx.notices.append(Notice("setup.codex_writable_added", {"path": rel}))  # said once written
        if change.merged:
            ctx.notices.append(Notice("setup.codex_writable_merged", {"path": rel}))
        if change.copied:
            ctx.notices.append(Notice("setup.codex_writable_copied", {"user": health.codex_user_config()}))
    return [Step("writable", rel, CREATE if found is None else WRITE, run=run)]


def codex_writable_state(ctx: _Context, steps: Sequence[Step], *, after: bool) -> Optional[dict]:
    """What the plan and the closing message say about Codex's writable
    folders: ``state`` ("planned" before a write the user said yes to, else
    :func:`health.codex_writable`), the proposal (:func:`health.writable_proposal`:
    the whole text that is, or would be, written, the user's own folders
    copied in and why) and ``settable`` (setup itself can write it, so
    ``--codex-writable`` may be suggested)."""
    if spec.CODEX.id not in [c.id for c in (ctx.clients or (ctx.client,))]:
        return None
    planned = not after and any(s.kind == "writable" and s.action in (CREATE, WRITE) for s in steps)
    state = "planned" if planned else health.codex_writable(ctx.root, ctx.gate.workspace)
    proposal = health.writable_proposal(ctx.root, ctx.gate.workspace)
    found, readable = _codex_settings(ctx, spec.CODEX_PROJECT_CONFIG)
    settable = readable and codex_config.add(
        fsio.normalize_text(found.text) if found is not None else None, proposal["folder"],
        codex_config.user_roots()).status in (codex_config.CREATE, codex_config.WRITE)
    return dict(proposal, state=state, settable=settable)


def _readable_time(value: Optional[str]) -> bool:
    """An aware ISO time (a broken ``added`` is written anew)."""
    try:
        when = datetime.datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return False
    return when is not None and when.tzinfo is not None


def own_ignore_text() -> str:
    """Only this computer's parts and temporary files stay out of the
    repository (owner decision, 2026-12-09): the engine folder (copies,
    active mark, the registry with its machine-specific fingerprints), the
    requests folder, the write gate's temporary files. What the user writes
    in the local area (add-ons, vault settings, the starter notes' mark)
    goes with the vault."""
    return "\n".join(["# " + lang.message("setup.own_ignore_comment")] + list(paths.own_ignore_patterns())) + "\n"


def own_ignore_relpath() -> str:
    return paths.own_ignore_relpath()


def _own_ignore_steps(ctx: _Context) -> list[Step]:
    """Our own ignore file in our own folder; the vault's root ``.gitignore``
    belongs to the user and is never written (owner decision a, 0.9.1)."""
    return [_managed_file_step(ctx, managed.IGNORE, own_ignore_relpath(), own_ignore_text(),
                               foreign_key="setup.managed_modified")]


def _root_ignore_text(ctx: _Context) -> Optional[fsio.TextFile]:
    """The user's root ``.gitignore`` (None when missing or unreadable: it
    is theirs, an unreadable one stops nothing)."""
    try:
        return _read(ctx.gate, paths.GITIGNORE_FILE)
    except (OSError, ValueError, fsio.Unreadable):
        return None


def _legacy_ignore_steps(ctx: _Context) -> list[Step]:
    """Migration from 0.9.0: its section in the root ``.gitignore`` goes,
    only when it is still the one the registry recorded; the user's lines
    stay byte for byte; a file 0.9.0 made and that is left empty goes.
    A section changed by hand or not ours stays, with a warning."""
    rel = paths.GITIGNORE_FILE
    found = _root_ignore_text(ctx)
    if found is None:
        return []
    normalized = fsio.normalize_text(found.text)
    where = find_ignore_section(normalized)
    if where is None:
        return []
    section = normalized[where[0]:where[1]].rstrip("\n")
    known = ctx.reg(rel, managed.IGNORE)
    if known is None or fsio.fingerprint(section) != known.fingerprint:
        ctx.notices.append(Notice("setup.ignore_section_left", {"path": rel, "start": IGNORE_START,
                                                                 "end": IGNORE_END}))
        return []
    text = _without_added_break(ctx, ignore_without(normalized))
    expected = found.fingerprint
    if known.created and not text.strip():
        return [Step("ignore", rel, REMOVE, run=lambda: _check(ctx.gate.remove(rel), rel))]
    return [Step("ignore", rel, WRITE, run=lambda: _check(ctx.gate.write(rel, text, expected=expected), rel))]


def _without_added_break(ctx: _Context, text: str) -> str:
    """0.9.0 put a line break after the user's last line when it had none.
    The file's backup from before 0.9.0's write shows whether it did; then
    the break goes too. Without such a backup (another computer, backups
    expired) it stays: known limit."""
    if not text.endswith("\n"):
        return text
    for path in fsio.list_backups(ctx.gate.workspace, paths.GITIGNORE_FILE):
        try:
            with open(path, "rb") as handle:
                before = fsio.decode(handle.read(), path).text
        except (OSError, fsio.Unreadable):
            continue
        if before == text[:-1]:
            return before
    return text


def ignore_suggestion(ctx: _Context) -> list[str]:
    """Lines for the root ``.gitignore`` (see :func:`health.ignore_suggestion`)."""
    kinds = {e.kind for e in ctx.entries}
    files = health.machine_files([c.id for c in (ctx.clients or (ctx.client,))],
                                 shortcut=managed.SHORTCUT in kinds, codex_config=managed.WRITABLE in kinds)
    return health.ignore_suggestion(ctx.root, files)


def ignore_optional(ctx: _Context, needed: list[str]) -> list[str]:
    """The optional lines, only alongside needed ones (never alone)."""
    return health.ignore_optional(ctx.root) if needed else []


# --- starter notes and person template ------------------------------------------
def _starter_steps(ctx: _Context) -> list[Step]:
    steps: list[Step] = []
    if ctx.mode != UPGRADE:
        preview = starters.write_once(ctx.root, preview=True, gate=ctx.gate)
        writes = [s for s in preview.steps if s.action == starters.WRITE]
        for index, step in enumerate(preview.steps):
            action = CREATE if step.action == starters.WRITE else (KEEP if step.action == starters.KEPT else SAME)
            run = None
            if writes and step is writes[0]:
                def run() -> None:
                    result = starters.write_once(ctx.root, gate=ctx.gate, now=ctx.now)
                    if result.status == fsio.ERROR:
                        raise _Stop(result.notices[-1] if result.notices else
                                    Notice("setup.write_failed", {"path": paths.starters_mark_relpath()}))
            steps.append(Step("starters", step.path, action, run=run))
    loaded = settings.load_for(ctx.root, ctx.gate.workspace)
    preview = starters.ensure_person_template(ctx.root, preview=True, gate=ctx.gate, loaded=loaded)
    for step in preview.steps:
        if step.action == starters.WRITE:
            def run_template() -> None:
                result = starters.ensure_person_template(ctx.root, gate=ctx.gate, loaded=loaded)
                if result.status == fsio.ERROR:
                    raise _Stop(result.notices[0] if result.notices else
                                Notice("setup.write_failed", {"path": step.path}))
            steps.append(Step("template", step.path, CREATE, run=run_template))
        else:
            steps.append(Step("template", step.path, KEEP if step.action == starters.KEPT else SAME))
    return steps


# --- machine area ----------------------------------------------------------------
def interpreter_record_text(path: str, version: str, now: datetime.datetime) -> bytes:
    body = formats.stamp(formats.INTERPRETER_RECORD, {
        "path": path, "version": version, "recorded": now.astimezone(datetime.timezone.utc).isoformat(
            timespec="seconds")})
    return (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _recorded_spelling(workspace: paths.Workspace, python: str) -> str:
    """The registered path when ``python`` names the same file (the
    searcher's path and the restarted interpreter's own may differ): the
    record, the hooks and the shortcut keep their spelling."""
    try:
        with open(workspace.interpreter_record, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
        recorded = data.get("path") if isinstance(data, dict) else None
        if isinstance(recorded, str) and recorded != python and os.path.samefile(recorded, python):
            return recorded
    except (OSError, ValueError):
        pass
    return python


def _interpreter_step(ctx: _Context) -> list[Step]:
    ws = ctx.gate.workspace
    try:
        with open(ws.interpreter_record, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and formats.check(formats.INTERPRETER_RECORD, data) == formats.OK \
            and data.get("path") == ctx.interpreter and data.get("version") == ctx.interpreter_version:
        return [Step("interpreter", ws.interpreter_record, SAME)]
    payload = interpreter_record_text(ctx.interpreter, ctx.interpreter_version, ctx.now)

    def run() -> None:
        try:
            fsio.write_workspace_file(ws, ws.interpreter_record, payload)
        except (OSError, ValueError):
            raise _Stop(Notice("setup.write_failed", {"path": ws.interpreter_record})) from None
    return [Step("interpreter", ws.interpreter_record, CREATE if data is None else WRITE, run=run)]


def _workspace_steps(ctx: _Context) -> list[Step]:
    """Workspace steps: a registry written for another vault identity means the vault moved."""
    old = ctx.registry.workspace if ctx.registry and ctx.registry.readable else None
    if old == ctx.digest and ctx.mode == REPAIR and not os.path.exists(ctx.gate.workspace.interpreter_record):
        ctx.notices.append(Notice("setup.vault_moved_elsewhere", {}))  # another machine (or its area was lost)
        return []
    if not old or old == ctx.digest:
        return []
    try:
        old_ws = paths.workspace_by_digest(old)
    except ValueError:
        return []
    if not os.path.isdir(old_ws.root):
        ctx.notices.append(Notice("setup.vault_moved_elsewhere", {}))
        return []
    if not ctx.inherit:
        ctx.notices.append(Notice("setup.vault_moved", {}))
        return []
    ws = ctx.gate.workspace

    def run() -> None:
        try:
            copied = fsio.copy_workspace(old_ws, ws, skip=INHERIT_SKIP)
        except OSError:
            raise _Stop(Notice("setup.write_failed", {"path": ws.root})) from None
        ctx.notices.append(Notice("setup.workspace_inherited", {"count": len(copied)}))
    return [Step("workspace", old_ws.root, COPY, run=run)]


def _registry_step(ctx: _Context) -> list[Step]:
    rel = paths.managed_registry_relpath()
    kept = [e for e in (ctx.registry.files if ctx.registry and ctx.registry.readable else ())
            if e.kind == managed.SHORTCUT  # the upgrade side's entries stay
            and not any(n.path == e.path and n.kind == e.kind for n in ctx.entries)]
    extra = dict(ctx.registry.extra if ctx.registry and ctx.registry.readable else {})
    made = made_folders(ctx)
    if made:
        extra[managed.CREATED_FOLDERS] = made
    registry = managed.Registry(ctx.version, ctx.digest, tuple(ctx.entries) + tuple(kept), True, extra)
    steps = [_registry_file_step(ctx, rel, managed.render(registry))]
    shared = managed.Registry(ctx.version, None, tuple(e for e in registry.files if e.kind in managed.SHARED_KINDS
                                                       and e.path.casefold() != paths.GITIGNORE_FILE.casefold()),
                              extra={managed.CREATED_FOLDERS: made} if made else {})
    steps.append(_registry_file_step(ctx, paths.shared_registry_relpath(), managed.render(shared)))
    return steps


def made_folders(ctx: _Context) -> list[str]:
    """The client folders this installation makes (not there at planning
    time) and those an earlier one made: removal takes them out when they
    are left empty; a folder that was there before is the user's."""
    made = set(managed.created_folders(ctx.registry))
    for client in ctx.clients or (ctx.client,):
        for rel in (client.hook_registry_file.rpartition("/")[0] if client.hook_registry_file else "",
                    client.skills_dir):
            parts = [p for p in rel.split("/") if p]
            for i in range(1, len(parts) + 1):
                folder = "/".join(parts[:i])
                if not os.path.lexists(paths.from_vault_relpath(ctx.root, folder)):
                    made.add(folder)
    return sorted(made)


def _registry_file_step(ctx: _Context, rel: str, text: str) -> Step:
    current = _read(ctx.gate, rel)
    if current is not None and current.fingerprint == fsio.fingerprint(text):
        return Step("registry", rel, SAME)
    return Step("registry", rel, CREATE if current is None else WRITE,
                run=lambda: _check(ctx.gate.write(rel, text), rel))


# ===========================================================================
# install
# ===========================================================================
def _plan(ctx: _Context) -> list[Step]:
    if ctx.registry is not None:  # entries outside their kind's own place: ignored, said
        ctx.notices.extend(Notice("setup.registry_entry_ignored", {"path": p}) for p in ctx.registry.rejected)
    if ctx.mode == INSTALL:
        for index, client in enumerate(ctx.clients or (ctx.client,)):
            found = detect.traces(ctx.gate, client) if index == 0 else (
                detect.other_hooks(ctx.gate, client) + detect.other_blocks(ctx.gate, client))
            for finding in found:
                if finding.notice not in ctx.findings:
                    ctx.findings.append(finding.notice)
    elif ctx.mode == REPAIR:  # a client added to an installed vault: another system's hooks there?
        for client in ctx.clients:
            if client.id in ctx.new_clients:
                ctx.findings.extend(f.notice for f in detect.other_hooks(ctx.gate, client))
    elif ctx.mode == UPGRADE:
        _leave_out_taken_clients(ctx)
    if ctx.mode in (INSTALL, REPAIR):
        if ctx.findings and ctx.proceed:
            ctx.notices.extend(ctx.findings)
            ctx.findings = []
    if ctx.mode in (REPAIR, UPGRADE):
        _added_clients_notices(ctx)
    steps = _interpreter_step(ctx)
    steps += _engine_steps(ctx)
    steps.append(_managed_file_step(ctx, managed.ENTRY, paths.entry_relpath(), entry_mod.render(),
                                    foreign_key="setup.entry_foreign"))
    steps += _shortcut_steps(ctx)
    steps += _block_steps(ctx)
    steps += _skill_steps(ctx)
    steps += _hooks_steps(ctx)
    steps += _codex_writable_steps(ctx)
    steps += _own_ignore_steps(ctx)
    steps += _legacy_ignore_steps(ctx)
    steps += _starter_steps(ctx)
    steps += _rename_steps(ctx)
    steps += _workspace_steps(ctx)
    steps += _active_step(ctx)
    steps += _registry_step(ctx)
    ctx.findings += [s.notice for s in steps if s.action == CONFLICT and s.notice is not None]
    return steps


def _leave_out_taken_clients(ctx: _Context) -> None:
    """An upgrade sets up the clients an older version did not (every
    client since 1.0.0). A new client whose own settings hold another
    memory system's hooks is left out, and the user is told how to add it
    anyway: the upgrade goes on for the clients already set up (an
    installation stops and asks instead)."""
    kept: list[spec.ClientSpec] = []
    for client in ctx.clients:
        found = detect.other_hooks(ctx.gate, client) if client.id in ctx.new_clients else []
        if found:
            ctx.notices.append(Notice("setup.client_left_out", {
                "client": client_name(client.id), "path": found[0].path, "entry": naming.ENTRY_FILE,
                "id": client.id}))
        else:
            kept.append(client)
    if kept and len(kept) < len(ctx.clients):
        ctx.clients = tuple(kept)
        ctx.client = kept[0]
        ctx.new_clients = tuple(c for c in ctx.new_clients if c in {k.id for k in kept})
    elif not kept:  # nothing would be left: keep them all, the notices say why it is unusual
        ctx.notices = [n for n in ctx.notices if n.key != "setup.client_left_out"]


def _added_clients_notices(ctx: _Context) -> None:
    """A vault already set up for some clients gets the others too: said.
    Codex's hook approval is not (owner's decision, 2026-12-20): the
    block's fallback item says it in a Codex session that got no opening."""
    added = [c for c in ctx.clients if c.id in ctx.new_clients]
    if not added or len(added) == len(ctx.clients):
        return
    ctx.notices.append(Notice("setup.clients_added", {
        "clients": health_words.LIST_JOIN.join(client_name(c.id) for c in added)}))


def _rename_steps(ctx: _Context) -> list[Step]:
    """Role names this version changed: said before (the upgrade's plan
    carries the setup step's notices) and after. Only a vault that comes
    from a version before the renames gets the record that lets them move
    (``renames.prepare``); the engine's first run moves them, not this step.
    A new installation says and records nothing: a folder of the person's
    own that bears a former name stays as it is."""
    older = ctx.mode == UPGRADE and renames.before(ctx.upgrade_from)
    planned = renames.pending(ctx.root, older=older)
    if planned:
        ctx.notices.append(Notice("setup.renames_planned", {"names": "; ".join(p.shown() for p in planned)}))
        if any(p.role == "knowledge_dir" for p in planned):  # links are only touched when the folder moves
            ctx.notices.append(Notice("setup.renames_links_planned", {}))
    for pair in renames.conflicts(ctx.root, older=older):
        ctx.notices.append(Notice("setup.renames_conflict", {"old": pair.old_name, "new": pair.new_name}))
    if not older:
        return []
    rel = paths.renames_relpath()

    def run() -> None:
        result = renames.prepare(ctx.gate)
        if not result.ok:
            raise _Stop(result.notice or Notice("setup.write_failed", {"path": rel}))
    there = os.path.lexists(paths.from_vault_relpath(ctx.root, rel))
    return [Step("renames", rel, WRITE if there else CREATE, run=run)]


def _transaction(ctx: _Context, step: str) -> None:
    ws = ctx.gate.workspace
    body = formats.stamp(formats.TRANSACTION_LOG, {
        "operation": INSTALL, "from": ctx.installed, "to": ctx.version, "step": step,
        "started": ctx.now.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")})
    fsio.write_workspace_file(ws, ws.transaction_log,
                              (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def install(vault: str, *, plan: bool = False, upgrade_from: Optional[str] = None, force: bool = False,
            proceed: bool = False, inherit: bool = False, client: spec.ClientSpec = spec.CLAUDE_CODE,
            also: Sequence[spec.ClientSpec] = (),
            interpreter: Optional[str] = None, interpreter_version: Optional[str] = None,
            package: Optional[str] = None, now: Optional[datetime.datetime] = None,
            codex_writable: bool = False, claude_allow: bool = False) -> Report:
    """Install (or repair, or the upgrade's setup step) for ``client`` and
    ``also``; the clients an earlier installation set up in this vault are
    kept set up as well (two clients may share one vault). ``codex_writable``:
    the user said yes to the workspace in Codex's writable folders."""
    root = os.path.abspath(vault)
    python = interpreter if interpreter is not None else sys.executable
    python_version = interpreter_version or ".".join(str(n) for n in sys.version_info[:3])  # boundaries: number-ok
    if os.path.isdir(root):
        python = _recorded_spelling(paths.workspace_for(root), python)
    report = Report(INSTALL, ERROR, root, client=client.id, interpreter=python, interpreter_version=python_version)
    if not os.path.isdir(root):
        report.findings.append(Notice("setup.no_vault", {"path": root}))
        return report
    package_root = package or paths.package_root()
    version = package_version(package_root)
    if version is None:
        report.findings.append(Notice("setup.no_package", {"path": os.path.join(package_root, paths.VERSION_FILE)}))
        return report
    report.version = version
    gate = fsio.Gate(root)
    installed = active_version(gate)
    if upgrade_from is not None:
        mode = UPGRADE
        if installed != upgrade_from:
            report.status = STOPPED
            report.findings.append(Notice("setup.upgrade_from_mismatch",
                                          {"installed": installed or "-", "expected": upgrade_from}))
            return report
    elif installed is not None and installed != version:
        report.status, report.mode = STOPPED, INSTALL
        report.findings.append(Notice("setup.use_upgrade", {"installed": installed, "version": version,
                                                            "entry": naming.ENTRY_FILE}))
        return report
    else:
        mode = REPAIR if installed == version else INSTALL
    report.mode = mode
    if mode != UPGRADE:
        operation = pending_operation(gate.workspace)
        # whatever the options: --force is for managed files changed by hand only
        if operation is not None and operation != INSTALL:
            report.status = STOPPED
            report.findings.append(Notice("setup.pending_operation", {"operation": operation,
                                                                      "entry": naming.ENTRY_FILE}))
            return report

    def context() -> _Context:
        try:
            registry = managed.read(gate)
            if registry is None:  # a vault cloned to this computer: the part that came with it
                registry = managed.read(gate, paths.shared_registry_relpath())
        except (OSError, ValueError):
            registry = managed.Registry(readable=False)
        before = installed_clients(registry)
        chosen = tuple(spec.get(c) for c in dict.fromkeys([client.id, *(c.id for c in also), *before]))
        return _Context(root, gate, client, version, package_root, python, python_version, mode, force, proceed,
                        inherit, upgrade_from, installed, registry, paths.vault_digest(root),
                        now or datetime.datetime.now(datetime.timezone.utc), clients=chosen,
                        new_clients=tuple(c.id for c in chosen if c.id not in before),
                        codex_writable=codex_writable, claude_allow=claude_allow)

    loaded = settings.load_for(root, gate.workspace)
    report.sensitive = detect.sensitive_folders(root, loaded)
    # The plan first, without the lock: a stop writes nothing at all, not
    # even the machine area's lock file (stop before writing).
    ctx = context()
    try:
        report.steps = _plan(ctx)
    except fsio.Unreadable as error:  # a file it must read is not text: stop, nothing written
        report.status = STOPPED
        report.findings = [unreadable_notice(root, error)]
        return report
    report.findings, report.notices = ctx.findings, ctx.notices
    report.clients = [c.id for c in ctx.clients]
    report.client = ctx.client.id
    report.ignore_suggestion = ignore_suggestion(ctx)
    report.ignore_optional = ignore_optional(ctx, report.ignore_suggestion)
    report.codex_writable = codex_writable_state(ctx, report.steps, after=False)
    report.claude_allow = "planned" if ctx.claude_allow_state == "added" else ctx.claude_allow_state
    report.claude_allow_missing = list(ctx.claude_allow_missing)
    if plan or report.findings:
        report.status = STOPPED if report.findings else PLAN
        _finish_notices(report)
        return report
    try:
        with gate.locked():
            ctx = context()
            try:
                report.steps = _plan(ctx)
            except fsio.Unreadable as error:
                report.status = STOPPED
                report.findings = [unreadable_notice(root, error)]
                return report
            report.findings, report.notices = ctx.findings, ctx.notices
            report.ignore_suggestion = ignore_suggestion(ctx)
            report.ignore_optional = ignore_optional(ctx, report.ignore_suggestion)
            if report.findings:
                report.status = STOPPED
                _finish_notices(report)
                return report
            if not report.changes():
                report.status = UNCHANGED
                report.codex_writable = codex_writable_state(ctx, report.steps, after=True)
                report.claude_allow = ctx.claude_allow_state
                report.claude_allow_missing = list(ctx.claude_allow_missing)
                _finish_notices(report)
                return report
            logged = mode != UPGRADE
            if logged:
                _transaction(ctx, "start")
            try:
                for step in report.steps:
                    if step.run is not None:
                        step.run()
                        step.status = fsio.WRITTEN
            except _Stop as stop:
                report.status = ERROR
                report.findings.append(stop.notice)
                return report
            if logged:
                fsio.remove_workspace_file(gate.workspace, gate.workspace.transaction_log)
    except fsio.Busy:
        report.status = BUSY
        report.findings = [Notice("setup.busy", {})]
        return report
    except OSError:
        report.status = ERROR
        report.findings.append(Notice("setup.write_failed", {"path": gate.workspace.root}))
        return report
    report.status = DONE
    report.codex_writable = codex_writable_state(ctx, report.steps, after=True)
    report.claude_allow = ctx.claude_allow_state
    report.claude_allow_missing = list(ctx.claude_allow_missing)
    _finish_notices(report)
    return report


def _finish_notices(report: Report) -> None:
    if report.sensitive:
        report.notices.append(Notice("setup.sensitive_folders", {"folders": ", ".join(report.sensitive)}))


def installed_clients(registry: Optional[managed.Registry]) -> list[str]:
    """Clients whose hooks an earlier installation registered (the managed
    file registry), in id order."""
    if registry is None or not registry.readable:
        return []
    return sorted({e.client for e in registry.of_kind(managed.HOOKS) if e.client in spec.HOOKS})


def detect_clients(environ: Optional[Mapping[str, str]] = None) -> list[spec.ClientSpec]:
    """The clients whose marks are in the environment (the agent's shell
    that runs the installer; ``spec.CLIENT_ENVIRONMENT``). Both marks (one
    client started from the other's terminal) give both."""
    env = os.environ if environ is None else environ
    return [spec.get(c) for c, names in spec.CLIENT_ENVIRONMENT.items()
            if c in spec.HOOKS and any(env.get(n) for n in names)]


def client_name(client_id: str) -> str:
    return install_words.CLIENT_NAMES.get(client_id, client_id)
