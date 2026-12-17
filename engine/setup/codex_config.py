"""This computer's workspace folder in Codex's writable folders.

Codex's default sandbox (``workspace-write``) lets the agent's commands
write only inside the vault; the system also writes in the vault's
workspace (lock, index, sessions), which is outside it, so writing notes,
saving and searching fail there (seen live, 2026-12-17). The vault's own
Codex settings (``spec.CODEX_PROJECT_CONFIG``) can add the folder:
``[sandbox_workspace_write] writable_roots = ["<folder>"]`` (read by Codex
only in a trusted project and only in ``workspace-write`` mode).

Setup adds it only when the user said yes (``--codex-writable``); removal
takes out what setup added. That list replaces the user's own list for the
project (seen live): when the vault sets none, the user's folders are
copied in, so they keep working there, and the user is told.

There is no TOML writer in the standard library: the change is made in the
text, one line, and checked by reading the result back (every other value
must stay the same). When that cannot be made sure (the list on several
lines, dotted keys, an inline table, a file that is not TOML) the file is
left alone and the user gets the lines to add.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from engine import health
from engine.clients import spec

CREATE = "create"
WRITE = "write"
SAME = "same"  # the folder is already in the vault's list
UNCHANGEABLE = "unchangeable"

TABLE = spec.CODEX_SANDBOX_TABLE
KEY = spec.CODEX_WRITABLE_KEY
_HEADER = re.compile(r"^\s*\[\s*" + re.escape(TABLE) + r"\s*\]\s*(#.*)?$")
_ANY_HEADER = re.compile(r"^\s*\[")
_KEY_LINE = re.compile(r"^(\s*)" + re.escape(KEY) + r"\s*=\s*\[.*\]\s*(#.*)?$")


@dataclass(frozen=True)
class Change:
    status: str
    text: Optional[str] = None  # the file's new text (CREATE, WRITE)
    added: tuple[str, ...] = ()  # folders this change puts in the list
    copied: tuple[str, ...] = ()  # of them, the user's own folders
    merged: bool = False  # added to a list the vault already had


def _parse(text: str) -> Optional[dict]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def _section(lines: list[str]) -> Optional[tuple[int, int]]:
    """(header line, end) of the table's own section; None without a plain header."""
    for start, line in enumerate(lines):
        if _HEADER.match(line):
            end = start + 1
            while end < len(lines) and not _ANY_HEADER.match(lines[end]):
                end += 1
            return start, end
    return None


def _key_line(lines: list[str], section: tuple[int, int]) -> Optional[int]:
    found = [i for i in range(section[0] + 1, section[1]) if _KEY_LINE.match(lines[i])]
    return found[0] if len(found) == 1 else None


def _rewritten(line: str, roots: list[str]) -> str:
    """The key line with ``roots``, its indent and its trailing comment kept
    (the comment starts at the first ``#`` after a whole key line)."""
    indent = line[:len(line) - len(line.lstrip())]
    tail = ""
    for at, char in enumerate(line):
        if char == "#" and _parse(line[:at]) is not None:
            tail = line[len(line[:at].rstrip()):]
            break
    return indent + health.writable_line(roots) + tail


def _with_key(document: dict, roots: Optional[list[str]], drop_table: bool = False) -> dict:
    """``document`` with the list set to ``roots`` (None: the key taken out)."""
    out = dict(document)
    table = dict(out.get(TABLE) or {})
    if roots is None:
        table.pop(KEY, None)
    else:
        table[KEY] = roots
    if drop_table and not table:
        out.pop(TABLE, None)
    else:
        out[TABLE] = table
    return out


def _checked(text: str, expected: dict) -> Optional[str]:
    return text if _parse(text) == expected else None


def add(current: Optional[str], folder: str, user_roots: Optional[Sequence[str]] = None) -> Change:
    """The vault's settings text with ``folder`` in the list. ``current``:
    the file's text (line breaks normalised), None when there is none;
    ``user_roots``: the user's own list (copied in when the vault sets none)."""
    copied = tuple(r for r in dict.fromkeys(user_roots or ()) if not health.same_folder(r, folder))
    if current is None:
        roots = list(copied) + [folder]
        return Change(CREATE, health.writable_lines(roots) + "\n", tuple(roots), copied)
    document = _parse(current)
    if document is None:
        return Change(UNCHANGEABLE)
    table: Any = document.get(TABLE)
    if TABLE in document and not isinstance(table, dict):
        return Change(UNCHANGEABLE)
    existing = health.writable_roots(document)
    if isinstance(table, dict) and KEY in table and existing is None:
        return Change(UNCHANGEABLE)  # not a list of strings: not ours to judge
    if existing is not None and any(health.same_folder(r, folder) for r in existing):
        return Change(SAME)
    lines = current.split("\n")
    section = _section(lines)
    if existing is not None:
        at = _key_line(lines, section) if section else None
        if at is None:
            return Change(UNCHANGEABLE)
        roots = existing + [folder]
        lines[at] = _rewritten(lines[at], roots)
        text = _checked("\n".join(lines), _with_key(document, roots))
        return Change(WRITE, text, (folder,), (), True) if text is not None else Change(UNCHANGEABLE)
    roots = list(copied) + [folder]
    if isinstance(table, dict):  # the table is there, without the key
        if section is None:
            return Change(UNCHANGEABLE)
        lines.insert(section[0] + 1, health.writable_line(roots))
        text = "\n".join(lines)
    else:
        body = current if not current or current.endswith("\n") else current + "\n"
        text = body + ("\n" if body.strip() else "") + health.writable_lines(roots) + "\n"
    text = _checked(text, _with_key(document, roots))
    return Change(WRITE, text, tuple(roots), copied) if text is not None else Change(UNCHANGEABLE)


def remove(current: str, roots: Sequence[str]) -> Optional[str]:
    """The text without the folders setup added (``roots``, exactly as it
    wrote them); the key goes when its list is left empty, the table when it
    is left with nothing. None: nothing to take out, or not safely."""
    document = _parse(current)
    existing = health.writable_roots(document) if document is not None else None
    if existing is None:
        return None
    left = [r for r in existing if r not in roots]
    if left == existing:
        return None
    lines = current.split("\n")
    section = _section(lines)
    at = _key_line(lines, section) if section else None
    if section is None or at is None:
        return None
    if left:
        lines[at] = _rewritten(lines[at], left)
        return _checked("\n".join(lines), _with_key(document, left))
    del lines[at]
    start, end = section[0], section[1] - 1
    empty = all(not line.strip() for line in lines[start + 1:end])
    if empty:
        del lines[start:end]
        if start > 0 and not lines[start - 1].strip():  # the blank line setup put before the table
            del lines[start - 1]
    text = "\n".join(lines)
    text = text.rstrip("\n") + "\n" if text.strip() else ""
    return _checked(text, _with_key(document, None, drop_table=empty))


def listed(text: Optional[str]) -> list[str]:
    """The folders a settings text lists ([] when none, or not TOML)."""
    document = _parse(text) if text is not None else None
    return health.writable_roots(document) or []


def still_there(text: str, roots: Sequence[str]) -> bool:
    """Whether any of ``roots`` may still be in the list (a text that is
    not TOML may hold them: True)."""
    document = _parse(text)
    return document is None or any(r in roots for r in (health.writable_roots(document) or []))


def user_roots(environ: Any = None) -> list[str]:
    """The user's own list, from their Codex settings (read only)."""
    _exists, document = health.read_toml(health.codex_user_config(environ))
    return health.writable_roots(document) or []


__all__ = ["CREATE", "SAME", "UNCHANGEABLE", "WRITE", "Change", "add", "listed", "remove", "user_roots"]
