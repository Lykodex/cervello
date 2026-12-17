"""``topic``: add, update or close open topics; promote or drop a line
carried from an archived card.

::

    topic --file <request file> [--preview]

The request file has the save shape with the topics part only:
``{"repeat_key"?, "topics": [{"op": "add"|"update"|"close"|"promote"|"drop", ...},
...]}``
(one object instead of the list is one topic). Input file rules, output and
exit status: ``engine.commands.save``.
"""

from __future__ import annotations

from typing import BinaryIO, Optional

from engine import paths, session
from engine.commands import save

USAGE = "topic --file <file> [--preview]"


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    return save.run_save(argv, vault=vault, cwd=cwd, out=out, command="topic", parts=(session.PART_TOPICS,),
                         usage=USAGE, workspace=workspace, wait_seconds=wait_seconds)
