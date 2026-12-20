"""The update shortcut at the vault root.

macOS form: a ``.command`` file (Finder runs it in Terminal on a double
click) with the execute bit. It has no logic of its own: it moves to the
folder it sits in and calls the installed upgrade command through the entry
file with the registered interpreter's full path (the system's plain
``python3`` may open the developer tools window). The Windows
form comes with Windows support.

It is a managed file: written by the upgrade side, listed in the managed
file registry with kind ``shortcut``,
removed with the managed area. A shortcut changed by hand is not written
over (the same rule as every managed file).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Optional

from engine import formats, fsio, lang, naming, paths
from engine.settings import Notice

KIND = "shortcut"
COMMAND = ("upgrade", "--shortcut")


def _quote(text: str) -> str:
    """POSIX shell single quotes."""
    return "'" + text.replace("'", "'\\''") + "'"


def render(interpreter: str) -> str:
    """The shortcut's text for ``interpreter`` (absolute path)."""
    return "\n".join([
        "#!/bin/sh",
        "# " + lang.message("upgrade.shortcut_comment", product=naming.PRODUCT),
        'cd "$(dirname "$0")" || exit 1',
        "exec " + " ".join([_quote(interpreter), _quote("./" + naming.ENTRY_FILE)] + list(COMMAND)),
        "",
    ])


def registered_interpreter(workspace: paths.Workspace) -> Optional[str]:
    """The interpreter recorded at installation, or None."""
    try:
        with open(workspace.interpreter_record, "rb") as handle:
            doc = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    value = doc.get("path") if isinstance(doc, dict) else None
    return value if isinstance(value, str) and os.path.isabs(value) else None


@dataclass(frozen=True)
class Written:
    status: str  # fsio.WRITTEN, UNCHANGED, CONFLICT, ERROR
    notice: Optional[Notice] = None


def write(gate: fsio.Gate, *, interpreter: Optional[str] = None) -> Written:
    """Write (or refresh) the shortcut and its registry entry. A shortcut
    whose text differs from what the registry says was written is left as
    it is (CONFLICT, ``upgrade.shortcut_changed``)."""
    interpreter = interpreter or registered_interpreter(gate.workspace) or sys.executable
    text = render(interpreter)
    rel = paths.update_shortcut_relpath()
    registry_rel = paths.managed_registry_relpath()
    try:
        with gate.locked():
            registry, registry_fp = _registry(gate, registry_rel)
            known = next((e.get("fingerprint") for e in registry.get("files", [])
                          if isinstance(e, dict) and e.get("path") == rel), None) if registry else None
            try:
                current = gate.read(rel)
            except FileNotFoundError:
                current = None
            if current is not None and current.fingerprint not in (known, fsio.fingerprint(text)):
                return Written(fsio.CONFLICT, Notice("upgrade.shortcut_changed", {"path": rel}))
            result = gate.write(rel, text)
            if not result.ok:
                return Written(result.status, result.notice)
            mode = fsio.set_executable(gate, rel)
            if not mode.ok:
                return Written(mode.status, mode.notice)
            if registry is not None:
                entries = [e for e in registry.get("files", []) if not (isinstance(e, dict) and e.get("path") == rel)]
                entries.append({"path": rel, "kind": KIND, "fingerprint": fsio.fingerprint(text)})
                # the same form and order as setup writes the registry
                entries.sort(key=lambda e: (str(e.get("path", "")), str(e.get("kind", ""))) if isinstance(e, dict)
                             else ("", ""))
                updated = formats.stamp(formats.MANAGED_FILES, dict(registry, files=entries))
                rendered = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
                if fsio.normalize_text(rendered) != gate.read(registry_rel).text:
                    saved = gate.write(registry_rel, rendered, expected=registry_fp)
                    if not saved.ok:
                        return Written(saved.status, saved.notice)
            changed = result.status == fsio.WRITTEN or mode.status == fsio.WRITTEN
            return Written(fsio.WRITTEN if changed else fsio.UNCHANGED)
    except fsio.Busy:
        return Written(fsio.CONFLICT, Notice("fsio.busy", {"path": rel}))
    except OSError:
        return Written(fsio.ERROR, Notice("fsio.lock_failed", {"path": rel}))


def _registry(gate: fsio.Gate, rel: str) -> tuple[Optional[dict], Optional[str]]:
    """The managed file registry and its fingerprint; (None, None) when it
    is missing or not one we understand (it is then left alone)."""
    try:
        current = gate.read(rel)
        doc = json.loads(current.text)
    except (FileNotFoundError, fsio.Unreadable, ValueError, OSError):
        return None, None
    if not isinstance(doc, dict) or formats.check(formats.MANAGED_FILES, doc) != formats.OK \
            or not isinstance(doc.get("files", []), list):
        return None, None
    return doc, current.fingerprint
