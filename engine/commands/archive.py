"""``archive``: archiving and the decision ledger.

::

    archive [--preview]

Moves old records of ``Memoria/Sessioni.md`` and
``Memoria/Argomenti-Aperti.md`` that are over their caps into
``Memoria/Archivio/<YYYY-MM>.md`` and copies the moved cards' decision lines
into ``Memoria/Decisioni.md``; the next step and open questions of the
moved recent cards are copied into the carried section of
``Memoria/Argomenti-Aperti.md`` (``memory.archive.collect``). The open
sessions come from the session records (``session.open_prefixes``). Under
the vault lock; ``--preview`` takes no lock and writes nothing, it lists
what would move.

Output: one JSON object, UTF-8: ``command``, ``status`` (``written``,
``unchanged``, ``conflict``, ``error``; ``preview`` with ``would_be``),
``paths``, ``files`` (each live file: ``path``, ``size``, ``cap``,
``over_cap``, ``size_after``, ``moved`` [``heading``, ``date``, ``to``,
``already_archived``], ``kept``), ``decisions`` (``path``, ``added``),
``broken_links``, ``carried`` (``path``, ``copied`` [``card``, ``kind``,
``text``], ``not_copied`` [the same and ``reason``]), ``message_key`` +
``message`` for a conflict or an error,
``notices``. Exit status: :data:`EXIT_CODES`. No business logic here.
"""

from __future__ import annotations

from typing import Any, BinaryIO, Optional

from engine import fsio, paths, session
from engine.commands import common
from engine.memory import archive, card
from engine.settings import Notice

PREVIEW_OPTION = "--preview"
PREVIEW = "preview"
USAGE = "archive [--preview]"

EXIT_CODES = {
    fsio.WRITTEN: 0,
    fsio.UNCHANGED: 0,
    fsio.CONFLICT: 4,  # boundaries: number-ok
    fsio.ERROR: 5,  # boundaries: number-ok
}


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    if argv not in ([], [PREVIEW_OPTION]):
        return common.error(out, "archive", Notice("commands.save_usage", {"usage": USAGE}),
                            EXIT_CODES[fsio.ERROR])
    preview = argv == [PREVIEW_OPTION]
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, "archive", Notice("commands.no_vault", {"path": vault}), EXIT_CODES[fsio.ERROR])
    gate = fsio.Gate(root, workspace=workspace, wait_seconds=wait_seconds)
    now = card.aware(None)
    result = archive.collect(gate, open_prefixes=session.open_prefixes(gate.workspace, now), now=now,
                             preview=preview)
    payload: dict[str, Any] = {"command": "archive"}
    if preview:
        payload["status"], payload["would_be"] = PREVIEW, result.status
    else:
        payload["status"] = result.status
    payload["paths"] = list(result.paths)
    payload.update(result.as_json())
    if result.notice is not None:
        rendered = common.render(result.notice)
        payload["message_key"], payload["message"] = rendered["key"], rendered["message"]
    payload["notices"] = [common.render(n) for n in result.notices]
    common.emit(out, payload)
    return EXIT_CODES[result.status]
