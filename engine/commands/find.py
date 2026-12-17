"""``find``: explicit search.

    find <words> [--also <other words>]... [--list] [--include-archived] [--limit <n>]

Read-only, so the query comes from the command line, quoted or not. ``--also``
adds an extra query to the same search (other words, another language). ``--list``
gives the list view (no section text). ``--include-archived`` adds archived
and retired notes, marked as not live. Private notes never appear.

The index is refreshed first (single flight: when another refresh runs, the
current index is searched and ``index`` says ``busy``).

Output: one JSON object. ``status`` is ``found`` or ``not_found`` (a result
of its own) or ``error``; nothing found while the index could not be
refreshed is ``error`` (``search.index_stale``), not ``not_found``. Exit
status: :data:`EXIT_CODES`.
"""

from __future__ import annotations

from typing import Any, BinaryIO, Optional, Sequence

from engine import index, paths, search
from engine.commands import common
from engine.lang.base import LanguageUnit
from engine.settings import Notice

NAME = "find"
ALSO, LIST, ARCHIVED, LIMIT = "--also", "--list", "--include-archived", "--limit"
ERROR = "error"
EXIT_CODES = {search.FOUND: 0, search.NOT_FOUND: 3, ERROR: 5}  # boundaries: number-ok

INDEX_CURRENT = "current"
INDEX_BUSY = "busy"
INDEX_STALE = "stale"


def _parse(argv: list[str]) -> Optional[tuple[list[str], bool, bool, Optional[int]]]:
    """Words need no quotes (0.12.8): the bare words right after ``find``
    make the query, and the bare words right after an ``--also`` make one
    extra query, so ``find senza glutine --also gluten free celiaci`` is two
    queries, ``senza glutine`` and ``gluten free celiaci``. A quoted value is
    the same words. Once there is a query, words after ``--list``,
    ``--include-archived`` or ``--limit <n>`` belong to no query and are a
    usage error; before any query those options may come first
    (``find --list miele castagno``)."""
    queries: list[str] = []
    listing = archived = False
    limit: Optional[int] = None
    open_query = False  # the last token was a word of queries[-1] or its --also
    index_ = 0
    while index_ < len(argv):
        token = argv[index_]
        if token == ALSO and queries and index_ + 1 < len(argv) and not argv[index_ + 1].startswith("--"):
            queries.append(argv[index_ + 1])
            open_query, index_ = True, index_ + 2
        elif token == LIST and not listing:
            listing, open_query, index_ = True, False, index_ + 1
        elif token == ARCHIVED and not archived:
            archived, open_query, index_ = True, False, index_ + 1
        elif token == LIMIT and limit is None and index_ + 1 < len(argv) and argv[index_ + 1].isascii() \
                and argv[index_ + 1].isdigit():
            limit, open_query, index_ = int(argv[index_ + 1]), False, index_ + 2
        elif not token.startswith("--") and (open_query or not queries):
            if open_query:
                queries[-1] = f"{queries[-1]} {token}"
            else:
                queries.append(token)
            open_query, index_ = True, index_ + 1
        else:
            return None
    if not queries or limit == 0:
        return None
    return queries, listing, archived, limit


def _change(change: search.Change) -> dict[str, Any]:
    return {"kind": change.kind, "date": change.date, "line": change.line, "new": change.new_text,
            "links": list(change.links), "note": change.note, "on_heading": change.on_heading}


def _hit(hit: search.Hit, listing: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"path": hit.path, "title": hit.title, "heading": hit.heading,
                           "parents": list(hit.parents), "headings": list(hit.headings), "line": hit.line,
                           "date": hit.date, "state": hit.state, "live": hit.state == index.LIVE}
    if not listing:
        out["text"] = hit.text
        out["truncated"] = hit.truncated
        out["changes"] = [_change(c) for c in hit.changes]
        out["heading_changed"] = hit.heading_changed
    out["notices"] = [common.render(n) for n in hit.notices]
    return out


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None,
        languages: Optional[Sequence[LanguageUnit]] = None) -> int:
    parsed = _parse(argv)
    if parsed is None:
        return common.error(out, NAME, Notice("commands.find_usage", {}), EXIT_CODES[ERROR])
    queries, listing, archived, limit = parsed
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, NAME, Notice("commands.no_vault", {"path": vault}), EXIT_CODES[ERROR])
    notices: list[Notice] = []
    with index.Index(root, workspace=workspace, languages=languages) as idx:
        report = idx.refresh()
        state = INDEX_CURRENT
        if report.status == index.BUSY:
            state = INDEX_BUSY
            notices.append(Notice("commands.index_busy", {}))
        elif report.status == index.ERROR:
            state = INDEX_STALE
            if report.notice is not None:
                notices.append(report.notice)
        result = search.find(idx, queries, include_archived=archived, limit=limit, one_per_note=listing)
    status = result.status
    if state == INDEX_STALE and status == search.NOT_FOUND:
        # the index could not be refreshed (a workspace the sandbox does not
        # let us write): "nothing found" would not be true (0.12.5)
        status = ERROR
        result = search.Result(search.NOT_FOUND, notice=Notice("search.index_stale", {}))
    payload: dict[str, Any] = {"command": NAME, "status": status,
                               "view": "list" if listing else "sections", "index": state}
    if result.notice is not None:
        rendered = common.render(result.notice)
        payload["message_key"], payload["message"] = rendered["key"], rendered["message"]
    payload["results"] = [_hit(hit, listing) for hit in result.hits]
    payload["notices"] = [common.render(n) for n in notices]
    common.emit(out, payload)
    return EXIT_CODES[status]
