"""``lesson``: add lesson candidates, list them.

::

    lesson add --file <request file> [--preview]
    lesson list

``add`` takes the save shape with the lessons part only:
``{"session_key"?, "repeat_key"?, "lessons": [{"lesson", "source", "scope"}, ...]}``
(input file rules, output, exit status: ``engine.commands.save``). ``list``
reads ``Memoria/Lezioni-Candidate.md`` and prints every candidate, open and
closed: ``{"command", "status": "ok", "lessons": [...], "open": <count>}``.
"""

from __future__ import annotations

from typing import Any, BinaryIO, Optional

from engine import fsio, paths, records, session
from engine.commands import common, save
from engine.settings import Notice

USAGE = "lesson add --file <file> [--preview] | lesson list"
EXIT_ERROR = 5  # boundaries: number-ok


def _lesson_json(item: records.Lesson) -> dict[str, Any]:
    return {"id": item.id, "lesson": item.lesson, "source": item.source, "scope": item.scope,
            "state": item.state, "session_prefix": item.session_prefix,
            "created": item.created.isoformat() if item.created else None, "closed_by": item.closed_by}


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    if argv[:1] == ["add"]:
        return save.run_save(argv[1:], vault=vault, cwd=cwd, out=out, command="lesson",
                             parts=(session.PART_LESSONS,), usage=USAGE, workspace=workspace,
                             wait_seconds=wait_seconds)
    if argv != ["list"]:
        return save.usage_error(out, "lesson", USAGE)
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, "lesson", Notice("commands.no_vault", {"path": vault}), EXIT_ERROR)
    gate = fsio.Gate(root, workspace=workspace)
    try:
        found = records.lessons(gate)
    except fsio.Unreadable as exc:
        return common.error(out, "lesson", exc.notice, EXIT_ERROR)
    common.emit(out, {"command": "lesson", "status": "ok", "lessons": [_lesson_json(i) for i in found],
                      "open": sum(1 for i in found if i.state == records.LESSON_OPEN), "notices": []})
    return 0
