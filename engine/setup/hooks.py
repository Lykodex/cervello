"""Hook registrations in the client's registry file.

Each command calls the registered interpreter by its absolute path (links
not resolved) with ``-I`` and the vault's entry file, quoted for the
client's shell. Every other key and every other handler of the file is kept;
running setup again replaces our handlers, never doubles them; removal takes
out only ours. A file that is not a JSON object, or whose ``hooks`` is not
in the client's shape, is left alone (the caller stops). This replaces the
development registration (``tools/dev_register.py``).

What counts as "our handler" (the command runs ``<entry file> event
<client>``) is defined in :mod:`engine.health` (layer 4), which the health
report shares.
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional

from engine import fsio, health, naming, settings
from engine.clients import spec

EVENT_WORD = spec.ENTRY_EVENT_WORD


def quote(value: str) -> str:
    """Double quotes for the client's shell; :func:`health.split_command`
    reads it back (one pair of helpers for writing and reading)."""
    return health.quote_word(value)


def entry_path(vault: str) -> str:
    return os.path.join(os.path.abspath(vault), naming.ENTRY_FILE)


def hook_command(python: str, vault: str, client: str, part: Optional[int]) -> str:
    words = [quote(python), "-I", quote(entry_path(vault)), EVENT_WORD, client]
    if part is not None:
        words += ["--part", str(part)]
    return " ".join(words)


def _named(client: str) -> bool:
    return spec.HOOKS[client].registry_shape == spec.NAMED_SHAPE


def registrations(python: str, vault: str, client: str) -> dict:
    """event -> our entries: matcher groups (one per matcher), or for a
    named registry's non-tool event the plain handlers."""
    protocol = spec.HOOKS[client]
    out: dict = {}
    for reg in protocol.registrations:
        handler = {"type": "command", "command": hook_command(python, vault, client, reg.part),
                   "timeout": settings.default(reg.timeout_key)}
        if reg.context_limit and protocol.context_limit_field:  # Codex: the raised output limit
            handler[protocol.context_limit_field] = spec.get(client).output_limit.value
        entries = out.setdefault(reg.event, [])
        if _named(client) and reg.event not in protocol.tool_events:
            entries.append(handler)
            continue
        group = next((g for g in entries if g.get("matcher") == reg.matcher), None)
        if group is None:
            group = {"matcher": reg.matcher, "hooks": []} if reg.matcher else {"hooks": []}
            entries.append(group)
        group["hooks"].append(handler)
    return out


def well_formed(document: Any, client: str = spec.CLAUDE_CODE.id) -> bool:
    """The registry has the client's shape (``health.registry_handlers``)."""
    return health.registry_handlers(document, client) is not None


def ours(document: dict, client: str) -> dict:
    """event -> our handlers, in file order (the part we own)."""
    out: dict = {}
    for name, matcher, handler in health.registry_handlers(document, client) or []:
        if health.is_our_handler(handler, client):
            out.setdefault(name, []).append({"matcher": matcher, "handler": handler})
    return out


def ours_print(document: dict, client: str) -> Optional[str]:
    """Fingerprint of our part of the file (canonical JSON); None when the
    file holds none of our handlers."""
    part = ours(document, client)
    if not part:
        return None
    return fsio.fingerprint(json.dumps(part, ensure_ascii=False, sort_keys=True))


def _without_ours_in_groups(groups: list, client: str) -> list:
    kept_groups = []
    for group in groups:
        handlers = [h for h in group.get("hooks", []) if not health.is_our_handler(h, client)]
        if len(handlers) == len(group.get("hooks", [])):
            kept_groups.append(group)
        elif handlers:
            kept_groups.append({**group, "hooks": handlers})
    return kept_groups


def without_ours(hooks: dict, client: str) -> dict:
    """``hooks`` (an events registry's ``hooks``) with our handlers taken
    out; a matcher group or an event list left empty by that goes too."""
    out = {}
    for name, groups in hooks.items():
        kept_groups = _without_ours_in_groups(groups, client)
        if kept_groups or not groups:
            out[name] = kept_groups
    return out


def _named_without_ours(document: dict, client: str) -> dict:
    """A named registry with our handlers taken out; an event list left
    empty by that goes, and so does a definition left with no event list."""
    protocol = spec.HOOKS[client]
    out = {}
    for name, definition in document.items():
        if not isinstance(definition, dict):
            out[name] = definition
            continue
        kept: dict = {}
        touched = False
        for event, value in definition.items():
            if not isinstance(value, list):
                kept[event] = value
                continue
            if event in protocol.tool_events:
                left = _without_ours_in_groups(value, client)
            else:
                left = [h for h in value if not health.is_our_handler(h, client)]
            if len(left) != len(value) or left != value:
                touched = True
            if left or not value:
                kept[event] = left
        if touched and not any(isinstance(v, list) for v in kept.values()):
            continue  # nothing but ours was in it
        out[name] = kept
    return out


def merged(current: dict, python: str, vault: str, client: str, *, remove: bool = False) -> dict:
    """The registry document with our handlers written (or taken out)."""
    document = dict(current)
    if _named(client):
        document = _named_without_ours(document, client)
        if not remove:
            name = naming.PRODUCT
            definition = dict(document.get(name)) if isinstance(document.get(name), dict) else {}
            for event, entries in registrations(python, vault, client).items():
                definition[event] = list(definition.get(event, [])) + entries
            document[name] = definition
        return document
    hooks = document.get("hooks")
    hooks = without_ours(hooks, client) if isinstance(hooks, dict) else {}
    if not remove:
        for name, groups in registrations(python, vault, client).items():
            hooks[name] = list(hooks.get(name, [])) + groups
    if hooks:
        document["hooks"] = hooks
    else:
        document.pop("hooks", None)
    return document


def dump(document: dict) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def others_on_our_events(document: Any, client: str) -> list[str]:
    """Events we register on that also carry another handler (another memory system's trace).
    Empty for a document we cannot read
    as the client's shape."""
    handlers = health.registry_handlers(document, client)
    if handlers is None:
        return []
    events = {reg.event for reg in spec.HOOKS[client].registrations}
    return sorted({name for name, _m, h in handlers if name in events and not health.is_our_handler(h, client)})
