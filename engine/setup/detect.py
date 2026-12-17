"""What the installer looks at in an existing vault before writing (sensitive folders).

* **Another memory system's traces** (stop and ask): other hook
  handlers on the events we use, in any of the client's settings files in
  the vault; another marked block in an instruction file; files at the
  vault root that carry the identity role, or a memory folder at the root
  that is not ours.
* **Our memory folder:** the role table's folder at the root is used. A
  second folder of ours (same name, another letter case or one level down,
  holding our memory files) makes the choice ambiguous: ask.
* **Sensitive folders:** folders the index will never read because of their
  name (shown at the end of the installation).

Read only; nothing here writes.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass

from engine import fsio, lang, mdfile, naming, paths, settings
from engine.clients import spec
from engine.lang import install_words
from engine.settings import Notice
from engine.setup import hooks as hook_reg

_OUR_TOP = {naming.SYSTEM_DIR.casefold(), paths.OBSIDIAN_DIR.casefold(), paths.GIT_DIR.casefold()}


@dataclass(frozen=True)
class Finding:
    kind: str  # other_hooks, other_block, other_memory, memory_ambiguous
    path: str
    notice: Notice


def _read_text(gate: fsio.Gate, rel: str):
    try:
        return gate.read(rel).text
    except FileNotFoundError:
        return None
    except (OSError, fsio.Unreadable, ValueError):
        return None


def other_hooks(gate: fsio.Gate, client: spec.ClientSpec) -> list[Finding]:
    out = []
    for rel in spec.HOOK_SETTINGS_FILES.get(client.id, (client.hook_registry_file,)):
        text = _read_text(gate, rel)
        if not text or not text.strip():
            continue
        try:  # Codex keeps inline hooks under [hooks] in config.toml, same shape
            document = tomllib.loads(text) if rel.endswith(".toml") else json.loads(text)
        except ValueError:  # tomllib.TOMLDecodeError is a ValueError
            continue
        events = hook_reg.others_on_our_events(document, client.id)
        if events:
            out.append(Finding("other_hooks", rel, Notice("setup.other_hooks",
                                                         {"path": rel, "events": ", ".join(events)})))
    return out


_COMMENT = re.compile(r"^\s*<!--(.*?)-->\s*$")


def other_blocks(gate: fsio.Gate, client: spec.ClientSpec) -> list[Finding]:
    words = re.compile(r"\b(" + "|".join(install_words.BLOCK_START_WORDS) + r")\b", re.IGNORECASE)
    files = [spec.SHARED_INSTRUCTION_FILE] + ([client.own_instruction_file] if client.own_instruction_file else [])
    out = []
    for rel in files:
        text = _read_text(gate, rel)
        if not text:
            continue
        lines = text.split("\n")
        code, _open = mdfile.code_lines(lines)
        for index, line in enumerate(lines):
            if code[index] or mdfile.MANAGED_START.match(line) or mdfile.MANAGED_END.match(line):
                continue
            match = _COMMENT.match(line)
            if match and words.search(match.group(1)):
                out.append(Finding("other_block", rel, Notice("setup.other_block",
                                                             {"path": rel, "line": line.strip()})))
                break
    return out


def _names(folder: str) -> list[str]:
    try:
        with os.scandir(folder) as entries:
            return sorted(entry.name for entry in entries)
    except OSError:
        return []


def _stem(name: str) -> str:
    base = name[:-len(".md")] if name.lower().endswith(".md") else name
    return lang.fold(base.lstrip("."))


def memory_traces(vault: str) -> tuple[list[Finding], list[str]]:
    """(another system's memory at the root, our memory folder candidates)."""
    ours_name = paths.ROLES["memory_dir"]
    role_files = {paths.ROLES[r].rsplit("/", 1)[1].casefold() for r in ("core", "rules")}
    findings: list[Finding] = []
    candidates: list[str] = []
    folders = set(install_words.MEMORY_FOLDER_WORDS)
    stems = set(install_words.IDENTITY_FILE_STEMS)

    def ours_inside(folder: str) -> bool:
        return any(n.casefold() in role_files for n in _names(folder))

    for name in _names(vault):
        full = os.path.join(vault, name)
        if os.path.islink(full):
            continue
        if os.path.isdir(full):
            if name.casefold() in _OUR_TOP:
                continue
            if name == ours_name:
                candidates.append(name)
                continue
            if name.casefold() == ours_name.casefold() and ours_inside(full):
                candidates.append(name)  # another spelling of our folder (case-sensitive file system)
                continue
            if _stem(name) in folders:
                findings.append(Finding("other_memory", name, Notice("setup.other_memory", {"path": name + "/"})))
                continue
            if not name.startswith("."):
                for inner in _names(full):
                    inner_full = os.path.join(full, inner)
                    if inner.casefold() == ours_name.casefold() and os.path.isdir(inner_full) \
                            and not os.path.islink(inner_full) and ours_inside(inner_full):
                        candidates.append(name + "/" + inner)
        elif os.path.isfile(full) and name.lower().endswith(".md") and _stem(name) in stems:
            findings.append(Finding("other_memory", name, Notice("setup.other_memory", {"path": name})))
    return findings, [paths.normalize_relpath(c) for c in candidates]


def traces(gate: fsio.Gate, client: spec.ClientSpec) -> list[Finding]:
    """Everything that stops a fresh installation and asks the user."""
    found = other_hooks(gate, client) + other_blocks(gate, client)
    memory, candidates = memory_traces(gate.root)
    found += memory
    ours = paths.ROLES["memory_dir"]
    if len(candidates) > 1 or (candidates and candidates != [ours]):
        found.append(Finding("memory_ambiguous", candidates[0], Notice(
            "setup.memory_ambiguous", {"paths": ", ".join(c + "/" for c in candidates), "memory": ours + "/"})))
    return found


def sensitive_folders(vault: str, loaded: settings.Loaded) -> list[str]:
    """Stored paths of the folders the index leaves out for their sensitive
    name (the top-most of each branch), as the index decides: hidden and
    skipped folders are not looked into."""
    values = loaded.values
    skip = {lang.fold(n) for n in values["index_skip_folders"]}
    added, removed = values["sensitive_folders_add"], values["sensitive_folders_remove"]
    out: list[str] = []
    stack = [(vault, "")]
    while stack:
        folder, rel = stack.pop()
        for name in _names(folder):
            full = os.path.join(folder, name)
            if not os.path.isdir(full) or os.path.islink(full):
                continue
            if name.startswith(".") or lang.fold(name) in skip:
                continue
            child = rel + "/" + name if rel else name
            if lang.is_sensitive_folder(name, added, removed):
                out.append(paths.normalize_relpath(child))
                continue
            stack.append((full, child))
    return sorted(out)
