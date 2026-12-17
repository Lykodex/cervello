"""``digest``: the latest work receipts, machine-readable.

::

    digest [--limit <n>]

Read only: no lock, nothing written. Output: ``{"command", "status": "ok",
"receipts": [...]}`` newest first (``records.Digest.as_json``); the agent
tells the story itself. Exit status 0, or 5 for an error.
"""

from __future__ import annotations

from typing import BinaryIO, Optional

from engine import fsio, paths, records
from engine.commands import common
from engine.settings import Notice

USAGE = "digest [--limit <n>]"
EXIT_ERROR = 5  # boundaries: number-ok


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    limit: Optional[int] = None
    if argv:
        if len(argv) != 2 or argv[0] != "--limit" or not argv[1].isdigit():  # boundaries: number-ok
            return common.error(out, "digest", Notice("commands.save_usage", {"usage": USAGE}), EXIT_ERROR)
        limit = int(argv[1])
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, "digest", Notice("commands.no_vault", {"path": vault}), EXIT_ERROR)
    result = records.digest(fsio.Gate(root, workspace=workspace), limit=limit)
    if result.notice is not None:
        return common.error(out, "digest", result.notice, EXIT_ERROR)
    common.emit(out, {"command": "digest", **result.as_json(), "notices": []})
    return 0
