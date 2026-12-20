"""``reindex``: refresh the search index, or rebuild it.

    reindex [--full]

Read-only for the vault: only the workspace changes. Output: one JSON object
with ``status`` (``done``, ``partial``, ``busy``, ``error``), the counts of
the refresh and the index data the health report shows (skipped cloud files, unreadable notes,
notes made private because of their
visibility field, duplicate ids, sensitive folders...). Exit status:
:data:`EXIT_CODES`.
"""

from __future__ import annotations

from typing import Any, BinaryIO, Optional, Sequence

from engine import index, paths
from engine.commands import common
from engine.lang.base import LanguageUnit
from engine.settings import Notice

NAME = "reindex"
FULL = "--full"
EXIT_CODES = {index.DONE: 0, index.PARTIAL: 3, index.BUSY: 4, index.ERROR: 5}  # boundaries: number-ok


def stats_payload(stats: index.Stats) -> dict[str, Any]:
    return {
        "files": stats.files,
        "sections": stats.units,
        "last_refresh": stats.last_refresh,
        "complete": stats.complete,
        "cloud_skipped": list(stats.cloud_skipped),
        "unreadable": [{"path": p, "reason": r} for p, r in stats.unreadable],
        "private_suspect": list(stats.private_suspect),
        "duplicate_ids": [{"id": i, "paths": list(w)} for i, w in stats.duplicate_ids],
        "sensitive_folders": list(stats.sensitive_folders),
        "conflict_copies": list(stats.conflict_copies),
        "links_outside": list(stats.links_outside),
        "metadata_warnings": list(stats.metadata_warnings),
        "status_conflicts": list(stats.status_conflicts),
        "pending": list(stats.pending),
        "folders_unreadable": list(stats.folders_unreadable),
        "excluded_invalid": list(stats.excluded_invalid),
    }


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None,
        languages: Optional[Sequence[LanguageUnit]] = None) -> int:
    if argv not in ([], [FULL]):
        return common.error(out, NAME, Notice("commands.reindex_usage", {}), EXIT_CODES[index.ERROR])
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, NAME, Notice("commands.no_vault", {"path": vault}), EXIT_CODES[index.ERROR])
    with index.Index(root, workspace=workspace, languages=languages) as idx:
        report = idx.refresh(full=argv == [FULL])
        stats = idx.stats()
    notices: list[Notice] = []
    if report.notice is not None:
        notices.append(report.notice)
    if report.status == index.BUSY:
        notices.append(Notice("commands.reindex_busy", {}))
    elif report.status == index.PARTIAL:
        notices.append(Notice("commands.reindex_partial", {"remaining": report.remaining}))
    notices.extend(stats.notices())
    payload = {
        "command": NAME,
        "status": report.status,
        "full": report.full,
        "counts": {"scanned": report.scanned, "read": report.read, "unchanged": report.unchanged,
                   "removed": report.removed, "remaining": report.remaining},
        "seconds": round(report.seconds, 3),  # boundaries: number-ok (milliseconds)
        "index": stats_payload(stats),
        "notices": [common.render(n) for n in notices],
    }
    common.emit(out, payload)
    return EXIT_CODES[report.status]
