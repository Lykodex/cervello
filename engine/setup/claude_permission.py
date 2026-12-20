"""Claude Code's allow rules for the system's commands, only when the user
said yes (``--claude-allow``; owner's decision, 2026-12-20).

In the desktop app the permission dialog offers only "Always allow" for the
exact command, and every save carries a new request file name, so the user
would be asked at every save. With the user's yes, setup puts two rules in
the vault's machine-specific Claude Code settings (the file that already
holds our hooks), in ``permissions.allow``:

* ``Bash(python3 <entry file> *)``: every command of the system, no other
  Python command;
* ``Edit(/<system dir>/local/inbox/**)``: writing the request files the
  agent hands to those commands, in the request folder only (the leading
  ``/`` anchors the pattern at the project root, the vault, whatever the
  working folder; notes and the rest of the vault still ask).

Every other rule and setting stays as it is; an upgrade keeps the rules
setup added; a rule the user took out is not put back; removal takes out
only the rules setup added; a rule the user wrote is theirs. Without the
yes nothing is written (the system does not change permission settings on
its own).

Pure functions over the settings document; the installer and removal write.
"""

from __future__ import annotations

from typing import Any, Iterable

from engine import naming, paths

PERMISSIONS_KEY = "permissions"
ALLOW_KEY = "allow"


def bash_rule() -> str:
    return "Bash(python3 " + naming.ENTRY_FILE + " *)"


def inbox_rule() -> str:
    return "Edit(/" + paths.inbox_relpath() + "/**)"


def rules() -> tuple[str, ...]:
    """The rules, in the order they are written."""
    return (bash_rule(), inbox_rule())


def allowed(document: Any) -> list[str]:
    """Our rules that are in ``permissions.allow``, in our order."""
    if not isinstance(document, dict):
        return []
    permissions = document.get(PERMISSIONS_KEY)
    allow = permissions.get(ALLOW_KEY) if isinstance(permissions, dict) else None
    if not isinstance(allow, list):
        return []
    return [r for r in rules() if r in allow]


def settable(document: Any) -> bool:
    """Can rules be added without changing anything else's shape?"""
    if not isinstance(document, dict):
        return False
    permissions = document.get(PERMISSIONS_KEY, {})
    if not isinstance(permissions, dict):
        return False
    return isinstance(permissions.get(ALLOW_KEY, []), list)


def with_rules(document: dict, wanted: Iterable[str]) -> dict:
    """The document with ``wanted`` at the end of ``permissions.allow`` (each once)."""
    out = dict(document)
    permissions = dict(out.get(PERMISSIONS_KEY) or {})
    allow = list(permissions.get(ALLOW_KEY) or [])
    for rule in wanted:
        if rule not in allow:
            allow.append(rule)
    permissions[ALLOW_KEY] = allow
    out[PERMISSIONS_KEY] = permissions
    return out


def without_rules(document: dict, taken: Iterable[str]) -> dict:
    """The document without ``taken``; a list (and a permissions table) left
    empty by taking them out goes too."""
    out = dict(document)
    permissions = out.get(PERMISSIONS_KEY)
    if not isinstance(permissions, dict):
        return out
    allow = permissions.get(ALLOW_KEY)
    gone = set(taken)
    if not isinstance(allow, list) or not gone.intersection(allow):
        return out
    permissions = dict(permissions)
    kept = [r for r in allow if r not in gone]
    if kept:
        permissions[ALLOW_KEY] = kept
    else:
        permissions.pop(ALLOW_KEY, None)
    if permissions:
        out[PERMISSIONS_KEY] = permissions
    else:
        out.pop(PERMISSIONS_KEY, None)
    return out


def encode(owned: Iterable[str]) -> str:
    """The registry entry's fingerprint: the rules setup added, one per line."""
    return "\n".join(r for r in rules() if r in set(owned))


def decode(fingerprint: str) -> list[str]:
    """The rules a registry entry says setup added (an entry of the first
    1.0.1 candidate holds the command rule alone)."""
    return [r for r in rules() if r in fingerprint.split("\n")]


def shown(items: Iterable[str], conjunction: str) -> str:
    """The rules for a sentence, quoted, the last two joined by ``conjunction``."""
    quoted = ["«" + r + "»" for r in items]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + conjunction + quoted[-1]
