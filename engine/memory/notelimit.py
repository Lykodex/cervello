"""Note length limit (owner decision, 2026-12-21).

A vault setting, ``note_limit`` (default 6,500 characters; 0 is no limit,
no upper bound). The ``note`` commands call :func:`after_write` after a
note was written and :func:`after_move` after notes were moved; both only
warn, never refuse.

* **In scope** (:func:`scope`): ``.md`` notes outside the memory folder
  (its files have their own caps), the receipts, the views, the templates
  and the system folder; not an index file (``Indice.md``) and not a topic
  folder's rule detail file. A topic folder's ``Regole.md`` is in scope
  with its own warning: it is never split, its rules are shortened.
* **First use:** while ``note_limit`` is not written in the vault settings
  file, the first write of a note in scope says the limit once
  (``notes.limit_intro``) and writes the default there, so it is not said
  again.
* **Over the limit:** a note in scope that is over the limit after a write
  is pointed out once (``notes.over_limit`` / ``notes.rules_over_limit``)
  and put in the local-area record; while it stays there no warning comes
  again (the user said no, or the agent asked already). A note back under
  the limit leaves the record, so a later crossing is pointed out again.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Mapping, Optional

from engine import formats, fsio, paths, settings
from engine.settings import Notice

KEY = "note_limit"
NOTE = "note"
TOPIC_RULES = "topic_rules"
NOTES_FIELD = "notes"

_NOTE_SUFFIXES = (".md",)
_OUT_OF_SCOPE_TOP = ("memory_dir", "receipts_dir", "views_dir", "templates_dir")


def scope(relpath: str) -> Optional[str]:
    """:data:`NOTE`, :data:`TOPIC_RULES` or None (not measured)."""
    try:
        rel = paths.normalize_relpath(relpath)
    except ValueError:
        return None
    if not rel.casefold().endswith(_NOTE_SUFFIXES) or paths.is_reserved_relpath(rel):
        return None
    top = rel.split("/")[0].casefold()
    if any(top == paths.ROLES[role].casefold() for role in _OUT_OF_SCOPE_TOP):
        return None
    name = rel.rsplit("/", 1)[-1].casefold()
    if name == paths.ROLES["knowledge_index"].rsplit("/", 1)[1].casefold():
        return None
    pair = paths.topic_rule_files(rel)
    if pair is not None:
        return TOPIC_RULES if pair[0] == "rules" else None
    return NOTE


def limit(gate: fsio.Gate) -> int:
    """The vault's note length limit (0: none)."""
    return settings.load(paths.vault_layout(gate.root).vault_settings, None)[KEY]


def _introduce(gate: fsio.Gate, value: int) -> tuple[Notice, ...]:
    """Write the limit in the vault settings file once and say it; nothing
    when the file cannot take it (unreadable, newer, busy)."""
    layout = paths.vault_layout(gate.root)
    stored = settings.stored_keys(layout.vault_settings)
    if stored is None or KEY in stored:
        return ()
    try:
        change = settings.plan_change(KEY, value, vault_settings_path=layout.vault_settings,
                                      machine_settings_path=gate.workspace.machine_settings)
    except settings.SettingsError:
        return ()
    written = gate.write(paths.local_relpath(paths.VAULT_SETTINGS_FILE), change.content.decode("utf-8"))
    if not written.ok:
        return ()
    return (Notice("notes.limit_intro", {"limit": value}),)


def _load(gate: fsio.Gate) -> Optional[tuple[dict[str, Any], Optional[str]]]:
    """(record, fingerprint) of the long notes record; an empty record when
    missing; None when unreadable or newer (then it is left alone)."""
    try:
        current = gate.read(paths.long_notes_relpath())
    except FileNotFoundError:
        return {}, None
    except (fsio.Unreadable, OSError):
        return None
    try:
        data = json.loads(current.text)
    except ValueError:
        return None
    if formats.check(formats.LONG_NOTES, data) != formats.OK or not isinstance(data.get(NOTES_FIELD), dict):
        return None
    return dict(data[NOTES_FIELD]), current.fingerprint


def _save(gate: fsio.Gate, record: Mapping[str, Any], fingerprint: Optional[str]) -> bool:
    document = formats.stamp(formats.LONG_NOTES, {NOTES_FIELD: dict(sorted(record.items()))})
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    rel = paths.long_notes_relpath()
    result = gate.write(rel, text, expected=fingerprint) if fingerprint else gate.write(rel, text)
    return result.ok


def _find(record: Mapping[str, Any], rel: str) -> Optional[str]:
    folded = rel.casefold()
    return next((key for key in record if key.casefold() == folded), None)


def _measure(gate: fsio.Gate, record: dict[str, Any], rel: str, kind: str, value: int,
             today: datetime.date) -> tuple[bool, tuple[Notice, ...]]:
    """(record changed, notices) for one note; under the lock."""
    try:
        size = len(gate.read(rel).text)
    except (FileNotFoundError, fsio.Unreadable, OSError):
        return False, ()
    known = _find(record, rel)
    if size > value and known is None:
        record[rel] = {"chars": size, "limit": value, "date": today.isoformat()}
        key = "notes.rules_over_limit" if kind == TOPIC_RULES else "notes.over_limit"
        return True, (Notice(key, {"path": rel, "size": size, "limit": value}),)
    if size <= value and known is not None:
        del record[known]
        return True, ()
    return False, ()


def after_write(gate: fsio.Gate, relpath: str, *, today: Optional[datetime.date] = None) -> tuple[Notice, ...]:
    """Notices after ``relpath`` was written (see the module docstring)."""
    kind = scope(relpath)
    if kind is None:
        return ()
    rel = paths.normalize_relpath(relpath)
    value = limit(gate)
    out = list(_introduce(gate, value))
    if value <= 0:
        return tuple(out)
    try:
        with gate.locked():
            loaded = _load(gate)
            if loaded is None:
                return tuple(out)
            record, fingerprint = loaded
            changed, notices = _measure(gate, record, rel, kind, value, today or datetime.date.today())
            if changed and not _save(gate, record, fingerprint):
                return tuple(out)
            out += notices
    except (fsio.Busy, OSError):
        pass
    return tuple(out)


def after_move(gate: fsio.Gate, moves: Mapping[str, str], *,
               today: Optional[datetime.date] = None) -> tuple[Notice, ...]:
    """The record follows moved notes (old stored path -> new); then each
    moved note is measured at its new place, as after a write."""
    value = limit(gate)
    out: list[Notice] = []
    try:
        with gate.locked():
            loaded = _load(gate)
            if loaded is None:
                return ()
            record, fingerprint = loaded
            changed = False
            for old, new in moves.items():
                known = _find(record, old)
                if known is not None:
                    record[new] = record.pop(known)
                    changed = True
                kind = scope(new)
                if kind is None:
                    if known is not None:
                        del record[new]
                    continue
                if value > 0:
                    moved, notices = _measure(gate, record, new, kind, value, today or datetime.date.today())
                    changed = changed or moved
                    out += notices
            if changed and not _save(gate, record, fingerprint):
                return ()
    except (fsio.Busy, OSError):
        return ()
    return tuple(out)


__all__ = ["KEY", "NOTE", "TOPIC_RULES", "after_move", "after_write", "limit", "scope"]
