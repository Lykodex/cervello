"""``record``: a work receipt alone.

::

    record --file <request file> [--preview]

The request file has the save shape with the receipt part only:
``{"session_key"?, "client"?, "repeat_key"?, "receipt": {...}}``. Input file
rules, output and exit status: ``engine.commands.save``.
"""

from __future__ import annotations

from typing import BinaryIO, Optional

from engine import paths, session
from engine.commands import save

USAGE = "record --file <file> [--preview]"


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    return save.run_save(argv, vault=vault, cwd=cwd, out=out, command="record", parts=(session.PART_RECEIPT,),
                         usage=USAGE, workspace=workspace, wait_seconds=wait_seconds)
