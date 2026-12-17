"""``health``: the health report.

    health [--json]

Italian lines for a person, the most important first (a half-finished
installation or upgrade on top); ``--json``: one JSON object (status, items
with their level, message and data). Reads only. Exit status 0 when nothing
is a problem, 3 when something is.
"""

from __future__ import annotations

from typing import BinaryIO, Optional

from engine import health, lang, naming, paths
from engine.commands import common
from engine.settings import Notice

NAME = "health"
JSON = "--json"
EXIT_PROBLEM = 3  # boundaries: number-ok
EXIT_USAGE = 2
_STATUS_LINE = {health.OK: "health.status_ok", health.WARNING: "health.status_warning",
                health.UNKNOWN: "health.status_unknown", health.PROBLEM: "health.status_problem"}
_MARK = {health.OK: "  ", health.WARNING: "! ", health.UNKNOWN: "? ", health.PROBLEM: "!!"}


def _text(notice: Notice) -> str:
    return health.render(notice)


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None) -> int:
    if argv not in ([], [JSON]):
        return common.error(out, NAME, Notice("health.usage", {"entry": naming.ENTRY_FILE}), EXIT_USAGE)
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, NAME, Notice("commands.no_vault", {"path": vault}), EXIT_USAGE)
    report = health.full(root, workspace=workspace)
    code = EXIT_PROBLEM if report.status == health.PROBLEM else 0
    items = report.ordered()
    if argv == [JSON]:
        common.emit(out, {"command": NAME, "status": report.status,
                          "items": [{"key": i.key, "level": i.level, "message_key": i.notice.key,
                                     "message": _text(i.notice), "data": dict(i.data)} for i in items]})
        return code
    lines = [lang.message(_STATUS_LINE[report.status])]
    lines += [_MARK[level] + " " + text for level, text in health.human_lines(report)]
    out.write(("\n".join(lines) + "\n").encode("utf-8"))
    out.flush()
    return code
