"""The managed file registry (managed area).

One JSON file in the managed area (``paths.managed_registry_relpath()``,
format ``formats.MANAGED_FILES``) lists every file, or part of a file, setup
wrote: its in-vault path, kind (``formats.MANAGED_KINDS``) and fingerprint
(``fsio.fingerprint``: line endings and byte-order mark do not count). Setup
compares the fingerprint with what is there now to tell a file changed by
hand from its own; removal uses it to take out only what is ours; upgrade
reads it for its plan. The layout is the format ``formats.MANAGED_FILES``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from engine import formats, fsio, naming, paths
from engine.clients import spec

ENTRY = "entry"
BLOCK = "block"
IMPORT = "import"
SKILL = "skill"
HOOKS = "hooks"
IGNORE = "ignore"
SHORTCUT = "shortcut"
WRITABLE = "writable"  # folders setup added to Codex's writable folders (setup.codex_config)
PERMISSION = "permission"  # Claude Code's allow rule for our commands (setup.claude_permission)
assert set(formats.MANAGED_KINDS) == {ENTRY, BLOCK, IMPORT, SKILL, HOOKS, IGNORE, SHORTCUT, WRITABLE, PERMISSION}


@dataclass(frozen=True)
class Entry:
    path: str
    kind: str
    fingerprint: str
    created: bool = False  # setup made the file (removal may delete it when nothing else is left)
    client: Optional[str] = None
    # hooks only: when this client was set up in this vault (UTC, ISO, to the
    # second); its hooks are proved only by its own event after it (0.11.1).
    # None: not known (a registry of 0.11.0): no event proves them.
    added: Optional[str] = None
    # writable only: the folders setup put in the list, as it wrote them
    # (removal takes out exactly these)
    roots: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "kind": self.kind, "fingerprint": self.fingerprint}
        if self.kind in (BLOCK, IMPORT, HOOKS, IGNORE, WRITABLE):
            out["created"] = self.created
        if self.kind == WRITABLE:
            out["roots"] = list(self.roots)
        if self.client is not None:
            out["client"] = self.client
        if self.added is not None:
            out["added"] = self.added
        return out


@dataclass(frozen=True)
class Registry:
    version: Optional[str] = None
    workspace: Optional[str] = None  # vault digest of the installation that wrote it
    files: tuple[Entry, ...] = ()
    readable: bool = True  # False: a registry file is there but cannot be used
    extra: dict[str, Any] = field(default_factory=dict)  # unknown top-level fields, kept
    rejected: tuple[str, ...] = ()  # paths of entries outside their kind's own place, ignored

    def get(self, path: str, kind: Optional[str] = None) -> Optional[Entry]:
        key = paths.normalize_relpath(path).casefold()
        for entry in self.files:
            if entry.path.casefold() == key and (kind is None or entry.kind == kind):
                return entry
        return None

    def of_kind(self, kind: str) -> list[Entry]:
        return [e for e in self.files if e.kind == kind]


def _our_skill_names() -> set[str]:
    from engine.setup import assets  # the shipped skills (and every name the product gives a skill)
    names = {naming.SKILL_MEMORY, naming.SKILL_DOCTOR, naming.SKILL_UPGRADE, naming.SKILL_REVIEW,
             naming.SKILL_IMPORT, naming.SKILL_DREAM}
    try:
        names |= set(assets.skill_names())
    except OSError:
        pass
    return {n.casefold() for n in names}


def allowed(path: str, kind: str, client: Optional[str] = None) -> bool:
    """Is ``path`` its kind's own place? A registry entry is never trusted
    beyond it (the registry's shared part is in git: it can be edited or
    merged wrongly): a skill only inside our skill folders of a client's
    skills folder, every other kind only at its fixed paths. Paths are
    stored, ``/`` separated, without ``..`` (``paths.normalize_relpath``);
    a link on the way is refused by the write gate itself."""
    key = path.casefold()
    clients = list(spec.CLIENTS.values())
    if kind == ENTRY:
        return key == paths.entry_relpath().casefold()
    if kind == SHORTCUT:
        return key == paths.update_shortcut_relpath().casefold()
    if kind == WRITABLE:
        return key == spec.CODEX_PROJECT_CONFIG.casefold()
    if kind == PERMISSION:
        return key == spec.CLAUDE_CODE.hook_registry_file.casefold()
    if kind == IMPORT:
        return key in {c.own_instruction_file.casefold() for c in clients if c.own_instruction_file}
    if kind == BLOCK:
        return key in {spec.SHARED_INSTRUCTION_FILE.casefold()} | {
            c.own_instruction_file.casefold() for c in clients if c.own_instruction_file}
    if kind == HOOKS:
        files = {c.id: c.hook_registry_file.casefold() for c in clients if c.hook_registry_file}
        return client in files and key == files[client]
    if kind == IGNORE:
        return key in {paths.own_ignore_relpath().casefold(), paths.GITIGNORE_FILE.casefold()}
    if kind == SKILL:
        parts = key.split("/")
        for c in clients:
            base = c.skills_dir.casefold().split("/")
            if parts[:len(base)] == base and len(parts) > len(base) + 1 and parts[len(base)] in _our_skill_names():
                return True
        return False
    return False


# The registry's top-level field naming the client folders setup made (and
# removal takes out when they are left empty).
CREATED_FOLDERS = "created_folders"


def client_folders() -> set[str]:
    """Every folder a client's files of ours may need, with its parents:
    the hook registry file's folder and the skills folder (``.claude``,
    ``.claude/skills``, ``.agents``, ``.agents/skills``, ``.codex``...)."""
    out: set[str] = set()
    for c in spec.CLIENTS.values():
        for rel in (c.hook_registry_file.rpartition("/")[0] if c.hook_registry_file else "", c.skills_dir):
            parts = [p for p in rel.split("/") if p]
            for i in range(1, len(parts) + 1):
                out.add("/".join(parts[:i]))
    return out


def created_folders(registry: Optional[Registry]) -> list[str]:
    """The client folders setup made, as the registry names them (only the
    folders :func:`client_folders` allows; anything else is ignored)."""
    if registry is None or not registry.readable:
        return []
    value = registry.extra.get(CREATED_FOLDERS)
    allowed = {f.casefold(): f for f in client_folders()}
    if not isinstance(value, list):
        return []
    return sorted({allowed[v.casefold()] for v in value if isinstance(v, str) and v.casefold() in allowed})


def parse(text: str) -> Registry:
    try:
        data = json.loads(text)
    except ValueError:
        return Registry(readable=False)
    if formats.check(formats.MANAGED_FILES, data) != formats.OK or not isinstance(data.get("files", []), list):
        return Registry(readable=False)
    entries = []
    rejected = []
    for item in data.get("files", []):
        if not isinstance(item, dict) or item.get("kind") not in formats.MANAGED_KINDS:
            continue
        path, fp = item.get("path"), item.get("fingerprint")
        if not isinstance(path, str) or not isinstance(fp, str):
            continue
        try:
            path = paths.normalize_relpath(path)
        except ValueError:  # "..", absolute, empty part: never followed
            rejected.append(path)
            continue
        client = item.get("client") if isinstance(item.get("client"), str) else None
        if not allowed(path, item["kind"], client):
            rejected.append(path)
            continue
        added = item.get("added") if item["kind"] == HOOKS and isinstance(item.get("added"), str) else None
        roots = item.get("roots") if item["kind"] == WRITABLE else None
        roots = tuple(r for r in roots if isinstance(r, str)) if isinstance(roots, list) else ()
        entries.append(Entry(path, item["kind"], fp, bool(item.get("created", False)), client, added, roots))
    known = {formats.VERSION_FIELD, "version", "workspace", "files"}
    return Registry(data.get("version") if isinstance(data.get("version"), str) else None,
                    data.get("workspace") if isinstance(data.get("workspace"), str) else None,
                    tuple(entries), True, {k: v for k, v in data.items() if k not in known}, tuple(rejected))


# Kinds whose entries are the same on every computer: they also go into the
# registry's part outside the engine folder (paths.shared_registry_relpath),
# which goes with the vault. Hook and shortcut entries hold this computer's
# interpreter path, writable entries its workspace folder: they stay in the
# engine folder only.
SHARED_KINDS = (ENTRY, BLOCK, IMPORT, SKILL, IGNORE)


def read(gate: fsio.Gate, rel: Optional[str] = None) -> Optional[Registry]:
    """The registry (``rel``: another registry file, e.g. the shared part),
    or None when there is none."""
    try:
        found = gate.read(rel or paths.managed_registry_relpath())
    except FileNotFoundError:
        return None
    except (OSError, fsio.Unreadable, ValueError):
        return Registry(readable=False)
    return parse(found.text)


def render(registry: Registry) -> str:
    body: dict[str, Any] = {"version": registry.version, "workspace": registry.workspace}
    body.update(registry.extra)
    body["files"] = [e.as_json() for e in sorted(registry.files, key=lambda e: (e.path, e.kind))]
    return json.dumps(formats.stamp(formats.MANAGED_FILES, body), ensure_ascii=False, indent=2) + "\n"
