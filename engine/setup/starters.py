"""Starter notes and the person template.

* **Starter notes** (the memory files in their empty, starting state): not
  managed files. Written only at the first installation, once; a mark in the
  local area records it (:func:`write_once`). The mark is not in the machine
  area, so neither removal nor a deleted workspace takes it: a note the user
  deleted is never written again, not by a second installation nor after
  removing and installing again. An existing file is never written over.
* **Person template** ``Modelli/Persona.md``: written by setup and upgrade
  when it is missing (:func:`ensure_person_template`), never over an
  existing one, not a managed file; the vault setting ``person_template``
  turns this off and then an existing template stays.

The installer calls these; nothing here decides when.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from typing import Optional

from engine import formats, fsio, paths, settings
from engine.settings import Notice
from engine.setup import assets

WRITE = "write"  # would be / was written
KEPT = "kept"  # exists: left as it is
ALREADY = "already"  # the starters were written once: nothing to do
OFF = "off"  # the setting turns the person template off


@dataclass(frozen=True)
class Step:
    path: str
    action: str
    status: str = fsio.UNCHANGED


@dataclass(frozen=True)
class Result:
    status: str  # written / unchanged / error / preview
    steps: tuple[Step, ...] = ()
    notices: tuple[Notice, ...] = ()


def starter_notes() -> dict[str, str]:
    """In-vault path -> text of the starter notes (person template apart)."""
    template = paths.ROLES["person_template"]
    return {rel: text for rel, text in assets.starter_files().items() if rel != template}


def person_template_text() -> str:
    return assets.starter_files()[paths.ROLES["person_template"]]


def is_marked(gate: fsio.Gate) -> bool:
    """Were the starters written once? A mark that cannot be read counts as
    written: when in doubt, never write a note the user may have deleted."""
    try:
        gate.read(paths.starters_mark_relpath())
    except FileNotFoundError:
        return False
    except (fsio.Unreadable, OSError, ValueError):
        return True
    return True


def _exists(gate: fsio.Gate, rel: str) -> bool:
    try:
        gate.read(rel)
    except FileNotFoundError:
        return False
    except (fsio.Unreadable, OSError, ValueError):
        return True  # there, even if unreadable: never written over
    return True


def write_once(vault: str, *, preview: bool = False, gate: Optional[fsio.Gate] = None,
               now: Optional[datetime.datetime] = None) -> Result:
    """Write the missing starter notes and the mark, unless the mark says
    they were written before (then nothing at all). A note that exists stays
    as it is. When a write fails the mark is not written, so the next
    installation completes the missing ones."""
    gate = gate if gate is not None else fsio.Gate(vault)
    if is_marked(gate):
        return Result(fsio.UNCHANGED, (Step(paths.starters_mark_relpath(), ALREADY),),
                      (Notice("setup.starters_already", {}),))
    steps: list[Step] = []
    notices: list[Notice] = []
    failed = False
    for rel, text in sorted(starter_notes().items()):
        if _exists(gate, rel):
            steps.append(Step(rel, KEPT))
            notices.append(Notice("setup.starter_kept", {"path": rel}))
            continue
        if preview:
            steps.append(Step(rel, WRITE))
            continue
        result = gate.create(rel, text)
        steps.append(Step(rel, WRITE, result.status))
        if result.status not in (fsio.WRITTEN, fsio.UNCHANGED):
            failed = True
            if result.notice is not None:
                notices.append(result.notice)
    mark_rel = paths.starters_mark_relpath()
    if preview:
        return Result("preview", tuple(steps + [Step(mark_rel, WRITE)]), tuple(notices))
    if failed:
        return Result(fsio.ERROR, tuple(steps), tuple(notices))
    moment = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    mark = formats.stamp(formats.STARTERS_MARK, {
        "written": moment.isoformat(timespec="seconds"),
        "files": [s.path for s in steps if s.action == WRITE],
    })
    result = gate.create(mark_rel, json.dumps(mark, ensure_ascii=False, indent=2) + "\n")
    steps.append(Step(mark_rel, WRITE, result.status))
    if result.status not in (fsio.WRITTEN, fsio.UNCHANGED):
        return Result(fsio.ERROR, tuple(steps), tuple(notices) + ((result.notice,) if result.notice else ()))
    return Result(fsio.WRITTEN, tuple(steps), tuple(notices))


def ensure_person_template(vault: str, *, preview: bool = False, gate: Optional[fsio.Gate] = None,
                           loaded: Optional[settings.Loaded] = None) -> Result:
    """Write ``Modelli/Persona.md`` when it is missing and the setting is
    on. Never over an existing file; with the setting off nothing is written
    and nothing removed."""
    gate = gate if gate is not None else fsio.Gate(vault)
    rel = paths.ROLES["person_template"]
    values = loaded if loaded is not None else settings.load_for(gate.root, gate.workspace)
    if not values.values["person_template"]:
        return Result(fsio.UNCHANGED, (Step(rel, OFF),), (Notice("setup.person_template_off", {}),))
    if _exists(gate, rel):
        return Result(fsio.UNCHANGED, (Step(rel, KEPT),), (Notice("setup.starter_kept", {"path": rel}),))
    if preview:
        return Result("preview", (Step(rel, WRITE),))
    result = gate.create(rel, person_template_text())
    status = fsio.WRITTEN if result.status in (fsio.WRITTEN, fsio.UNCHANGED) else fsio.ERROR
    return Result(status, (Step(rel, WRITE, result.status),),
                  (result.notice,) if result.notice is not None and status == fsio.ERROR else ())
