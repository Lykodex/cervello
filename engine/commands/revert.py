"""``revert [--plan] [--human]``: undo a half upgrade, or go back to the
previous version. Shares the output of
:mod:`engine.commands.upgrade`."""

from __future__ import annotations

from typing import BinaryIO, Optional

from engine import paths
from engine.commands import common
from engine.commands import upgrade as shared
from engine.settings import Notice
from engine.upgrade import transaction

NAME = "revert"
OPTIONS = {"--plan", "--human"}


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, upgrader: Optional[transaction.Upgrader] = None) -> int:
    options = shared.parse(argv, OPTIONS)
    if options is None:
        return shared.usage(out, NAME)
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, NAME, Notice("commands.no_vault", {"path": vault}),
                            shared.EXIT_CODES[transaction.ERROR])
    upgrader = upgrader or transaction.Upgrader(root, workspace=workspace)
    return shared.finish(out, NAME, upgrader.revert(plan_only=bool(options.get("--plan"))),
                         bool(options.get("--human")))
