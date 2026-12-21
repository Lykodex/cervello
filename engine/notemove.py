"""Moving notes, with their links (owner decision, 2026-12-21): the
``note move`` command.

Request (from a file, as the other writing commands)::

    {"moves": [{"from": "conoscenze/a.md", "to": "conoscenze/tesi/a.md"}, ...],
     "repeat_key"?: "..."}

(one object ``{"from": ..., "to": ...}`` instead of the list is one move).

* Only existing ``.md`` notes move, never over an existing file; not from
  or into the memory folder, the receipts, the views, the templates, the
  system folders, and the knowledge index itself does not move. Each move
  is one rename (:func:`fsio.move`): the note's bytes stay as they were.
* A move this command did before (a trace in the workspace, kept as long
  as repeat records) counts as done when its source is gone and its
  destination there: the same request again finishes the links and changes
  nothing else. A missing source without that trace is an error, never
  "already moved": an unrelated note at the destination keeps its links.
* Not from or into a folder the link scan skips (hidden, temporary, trash):
  the links there would not follow.
* The first move that cannot be done stops the later ones; the moves done
  stay done and the result lists them (each is whole in itself).
* Links: in every note of the vault but the history files (session cards,
  decision log, archive, receipts, views) and the system folders, links
  that reach a moved note by its path are pointed at the new path, in the
  same run: ``[[path]]``, ``[[path.md]]``, with ``#heading``, ``|text`` or
  ``!``; ``[text](path.md)`` and ``[text](<path.md>)`` written from the
  vault root or relative to the linking note's folder. A moved note's own
  relative links are rewritten for its new folder. Links by bare name
  (``[[name]]``) stay: Obsidian finds them by name. Code is never touched
  (:mod:`engine.mdfile` reads links outside code only).
* ``preview``: what would move and which notes' links would change, with
  how many; nothing is written.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import posixpath
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional
from urllib.parse import quote, unquote

from engine import formats, fsio, mdfile, paths, settings
from engine.settings import Notice

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

MOVED = "moved"
ALREADY = "already"  # done by an earlier run
PLANNED = "planned"  # preview

_NOTE_SUFFIX = ".md"
_FIXED_TOP = ("memory_dir", "receipts_dir", "views_dir", "templates_dir")
# History, left as written (as for the role renames): cards, decision log,
# archive, receipts, views.
_HISTORY_FILES = ("last_session", "decisions")
_HISTORY_DIRS = ("archive_dir", "receipts_dir", "views_dir")


class MoveError(Exception):
    """The request cannot be used; ``notice`` says why."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


@dataclass(frozen=True)
class Move:
    source: str
    dest: str


@dataclass(frozen=True)
class MoveRequest:
    moves: tuple[Move, ...]
    repeat_key: Optional[str] = None


@dataclass(frozen=True)
class MoveOutcome:
    status: str  # WRITTEN, UNCHANGED, CONFLICT, ERROR
    moves: tuple[tuple[str, str, str], ...] = ()  # (from, to, MOVED/ALREADY/PLANNED)
    links: tuple[tuple[str, int], ...] = ()  # (note, links changed)
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    preview: bool = False
    done: Mapping[str, str] = field(default_factory=dict)  # old stored path -> new, moved now or before

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, UNCHANGED)


# ---------------------------------------------------------------------------
# request
# ---------------------------------------------------------------------------
def _invalid(name: str) -> MoveError:
    return MoveError(Notice("notes.move_request_invalid", {"field": name}))


def parse_move(data: Any) -> MoveRequest:
    """Check the shape of a move request (paths are checked on the vault)."""
    if not isinstance(data, Mapping):
        raise _invalid("moves")
    repeat_key = data.get("repeat_key")
    if repeat_key is not None and (not isinstance(repeat_key, str) or not repeat_key.strip()):
        raise _invalid("repeat_key")
    if "moves" in data:
        if set(data) - {"moves", "repeat_key"}:
            raise _invalid(sorted(set(data) - {"moves", "repeat_key"})[0])
        items = data["moves"]
        if isinstance(items, Mapping):
            items = [items]
        if not isinstance(items, list) or not items:
            raise _invalid("moves")
    else:
        if set(data) - {"from", "to", "repeat_key"}:
            raise _invalid(sorted(set(data) - {"from", "to", "repeat_key"})[0])
        items = [{k: data[k] for k in ("from", "to") if k in data}]
    moves = []
    for i, item in enumerate(items):
        where = f"moves[{i}]"
        if not isinstance(item, Mapping) or set(item) != {"from", "to"}:
            raise _invalid(where)
        for key in ("from", "to"):
            if not isinstance(item[key], str) or not item[key].strip():
                raise _invalid(f"{where}.{key}")
        moves.append(Move(item["from"].strip(), item["to"].strip()))
    return MoveRequest(tuple(moves), repeat_key)


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def _fixed(rel: str) -> bool:
    """A path these moves never take from or put into."""
    if paths.is_reserved_relpath(rel):
        return True
    top = rel.split("/")[0].casefold()
    if any(top == paths.ROLES[role].casefold() for role in _FIXED_TOP):
        return True
    return rel.casefold() == paths.ROLES["knowledge_index"].casefold()


def _check(gate: fsio.Gate, moves: tuple[Move, ...]) -> list[tuple[str, str]]:
    """Stored (from, to) pairs; MoveError for a path that cannot be used."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for move in moves:
        pair = []
        for raw in (move.source, move.dest):
            try:
                rel, _target = gate.resolve(raw)
            except (ValueError, TypeError):
                raise MoveError(Notice("fsio.invalid_path", {"path": str(raw)})) from None
            if not rel.casefold().endswith(_NOTE_SUFFIX):
                raise MoveError(Notice("notes.move_not_note", {"path": rel}))
            if _fixed(rel):
                raise MoveError(Notice("notes.move_fixed", {"path": rel}))
            if _skipped_folder(rel):
                raise MoveError(Notice("notes.move_hidden", {"path": rel}))
            pair.append(rel)
        source, dest = pair
        if source.casefold() == dest.casefold():
            raise MoveError(Notice("notes.move_same", {"path": source}))
        for rel in pair:
            if rel.casefold() in seen:
                raise MoveError(Notice("notes.move_twice", {"path": rel}))
            seen.add(rel.casefold())
        out.append((source, dest))
    return out


def _skipped_folder(rel: str) -> bool:
    """A path inside a folder the link scan does not walk."""
    skip_names = {name.casefold() for name in settings.default("index_skip_folders")}
    return any(part.startswith(".") or part.casefold() in skip_names for part in rel.split("/")[:-1])


def _trace_key(source: str, dest: str) -> str:
    return "note-move\n" + source.casefold() + "\n" + dest.casefold()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _remember_move(gate: fsio.Gate, source: str, dest: str) -> None:
    """Trace of a move done (best effort; the repeat records' file and format)."""
    key = _trace_key(source, dest)
    record = formats.stamp(formats.REPEAT_RECORD, {
        "key_sha256": _sha256(key), "request": _sha256(key),
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    data = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
    try:
        fsio.write_workspace_file(gate.workspace, gate.workspace.request_record(key), data)
    except (OSError, ValueError):
        pass


def _moved_before(gate: fsio.Gate, source: str, dest: str) -> bool:
    key = _trace_key(source, dest)
    try:
        with open(gate.workspace.request_record(key), "rb") as handle:
            record = json.loads(handle.read().decode("utf-8"))
        created = datetime.datetime.fromisoformat(record["created"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if formats.check(formats.REPEAT_RECORD, record) != formats.OK or record.get("key_sha256") != _sha256(key):
        return False
    if created.tzinfo is None:
        return False
    age = datetime.datetime.now(datetime.timezone.utc) - created
    return age <= datetime.timedelta(days=settings.default("repeat_keep_days"))


def _exists(gate: fsio.Gate, rel: str) -> bool:
    try:
        return os.path.lexists(paths.from_vault_relpath(gate.root, rel))
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# links
# ---------------------------------------------------------------------------
def _norm(path: str) -> Optional[str]:
    """A stored path from a link's path, or None when it leaves the vault."""
    out = posixpath.normpath(path.lstrip("/"))
    if out in (".", "") or out == ".." or out.startswith("../"):
        return None
    return out


def _wiki(text: str, link: mdfile.Link, moves: Mapping[str, str]) -> Optional[tuple[int, int, str]]:
    target = link.target
    if not target or target.startswith(("./", "../")):  # relative wiki paths: left as written
        return None
    has_suffix = target.casefold().endswith(_NOTE_SUFFIX)
    key = _norm(target if has_suffix else target + _NOTE_SUFFIX)
    if key is None or key.casefold() not in moves:
        return None
    new = moves[key.casefold()]
    new_target = new if has_suffix else new[:-len(_NOTE_SUFFIX)]
    inner = link.start + (3 if link.embed else 2)  # boundaries: number-ok ("![[" / "[[")
    at = text.find(target, inner, link.end)
    if at < 0:
        return None
    return at, at + len(target), new_target


def _destination(text: str, start: int, end: int) -> Optional[tuple[int, int, bool]]:
    """(start, end, in angle brackets) of an inline link's destination."""
    opening = text.find("](", start, end)
    if opening < 0:
        return None
    i = opening + 2
    while i < end and text[i] in " \t":
        i += 1
    if i < end and text[i] == "<":
        close = text.find(">", i + 1, end)
        return (i + 1, close, True) if close > 0 else None
    begin, depth = i, 0
    while i < end:
        ch = text[i]
        if ch in " \t\n":
            break
        if ch == "\\":
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        i += 1
    return (begin, i, False) if i > begin else None


def _new_path(path_part: str, old_loc: str, new_loc: str, moves: Mapping[str, str],
              exists: Callable[[str], bool]) -> Optional[str]:
    """The path a link's ``path_part`` (as written, maybe %-encoded) should
    have now, or None when it stays. A path relative to the linking note's
    folder is tried first, then one from the vault root."""
    path = unquote(path_part)
    if not path:
        return None
    from_root = path.startswith("/")
    relative = None if from_root else _norm(posixpath.join(posixpath.dirname(old_loc), path))
    plain = _norm(path)
    if relative is not None and exists(relative):
        new_target = moves.get(relative.casefold(), relative)
        new_path = posixpath.relpath(new_target, posixpath.dirname(new_loc) or ".")
        return None if new_path == posixpath.normpath(path) else new_path
    if plain is not None and exists(plain):
        new_target = moves.get(plain.casefold(), plain)
        return None if new_target == plain else ("/" if from_root else "") + new_target
    return None


def _markdown(text: str, link: mdfile.Link, old_loc: str, new_loc: str, moves: Mapping[str, str],
              exists: Callable[[str], bool]) -> Optional[tuple[int, int, str]]:
    found = _destination(text, link.start, link.end)
    if found is None:
        return None
    begin, end, bracketed = found
    path_part, hash_sign, heading = text[begin:end].partition("#")
    new_path = _new_path(path_part, old_loc, new_loc, moves, exists)
    if new_path is None:
        return None
    if bracketed:
        written = new_path
    elif "%" in path_part:
        written = quote(new_path, safe="/")
    elif any(ch in new_path for ch in " \t()<>"):  # a bare destination cannot hold these
        return begin, end, "<" + new_path + hash_sign + heading + ">"
    else:
        written = new_path
    return begin, end, written + hash_sign + heading


def relink(text: str, old_loc: str, new_loc: str, moves: Mapping[str, str],
           exists: Callable[[str], bool]) -> tuple[str, int]:
    """``text`` (a note that was at ``old_loc`` and is at ``new_loc``) with
    its links into moved notes pointing at their new paths, and how many
    links changed. ``moves``: case-folded old stored path -> new stored
    path. ``exists(stored path)`` says whether a linked file is there (a
    moved note's old path counts as there)."""
    edits: list[tuple[int, int, str]] = []
    for link in mdfile.parse(text).links:
        if link.kind == "wiki":
            edit = _wiki(text, link, moves)
        elif link.kind == "md":
            edit = _markdown(text, link, old_loc, new_loc, moves, exists)
        else:
            edit = None
        if edit is not None:
            edits.append(edit)
    for begin, end, new in sorted(edits, reverse=True):
        text = text[:begin] + new + text[end:]
    return text, len(edits)


def _skipped_dirs() -> set[str]:
    return {paths.ROLES[role].casefold() for role in _HISTORY_DIRS}


def _skipped_files() -> set[str]:
    return {paths.ROLES[role].casefold() for role in _HISTORY_FILES}


def _notes(root: str) -> list[str]:
    """Stored paths of the notes whose links may change, in walk order."""
    skipped_dirs = _skipped_dirs()
    skipped_files = _skipped_files()
    skip_names = {name.casefold() for name in settings.default("index_skip_folders")}
    found: list[str] = []
    for current, dirs, files in os.walk(root):
        rel_dir = os.path.relpath(current, root).replace(os.sep, "/")
        kept = []
        for name in sorted(dirs):
            rel = name if rel_dir == "." else rel_dir + "/" + name
            if name.startswith(".") or name.casefold() in skip_names or rel.casefold() in skipped_dirs:
                continue
            if paths.is_reserved_relpath(rel) or os.path.islink(os.path.join(current, name)):
                continue
            kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            rel = name if rel_dir == "." else rel_dir + "/" + name
            if name.startswith(".") or not name.casefold().endswith(_NOTE_SUFFIX):
                continue
            if rel.casefold() in skipped_files:
                continue
            found.append(rel)
    return found


def _relink_all(gate: fsio.Gate, done: Mapping[str, str], *, preview: bool,
                planned: bool) -> tuple[list[tuple[str, int]], list[Notice]]:
    """Rewrite the links of every note into ``done`` (old -> new). With
    ``planned`` the moves have not happened yet (preview): notes are found
    at their old paths."""
    folded = {old.casefold(): new for old, new in done.items()}
    back = {new.casefold(): old for old, new in done.items()}
    moved_to = {new.casefold() for new in done.values()}

    def exists(rel: str) -> bool:
        key = rel.casefold()
        if key in folded:
            return True
        if planned and key in moved_to:
            return False
        return _exists(gate, rel)

    changed: list[tuple[str, int]] = []
    notices: list[Notice] = []
    for rel in _notes(gate.root):
        if planned:
            old_loc, new_loc = rel, folded.get(rel.casefold(), rel)
        else:
            old_loc, new_loc = back.get(rel.casefold(), rel), rel
        try:
            current = gate.read(rel)
        except (FileNotFoundError, fsio.Unreadable, OSError):
            continue
        new_text, count = relink(current.text, old_loc, new_loc, folded, exists)
        if not count or new_text == current.text:
            continue
        if preview:
            changed.append((new_loc, count))
            continue
        result = gate.write(rel, new_text, expected=current.fingerprint)
        if result.ok:
            changed.append((rel, count))
        elif result.notice is not None:
            notices.append(Notice("notes.move_links_left", {"path": rel}))
    return changed, notices


# ---------------------------------------------------------------------------
# command
# ---------------------------------------------------------------------------
def move_notes(gate: fsio.Gate, request: MoveRequest, *, preview: bool = False) -> MoveOutcome:
    """Run a move request (see the module docstring)."""
    try:
        pairs = _check(gate, request.moves)
    except MoveError as exc:
        return MoveOutcome(ERROR, notice=exc.notice, preview=preview)
    try:
        with gate.locked() as recovered:
            outcome = _run(gate, pairs, preview)
    except fsio.Busy:
        return MoveOutcome(CONFLICT, notice=Notice("fsio.busy", {"path": pairs[0][0]}), preview=preview)
    except OSError:
        return MoveOutcome(ERROR, notice=Notice("fsio.lock_failed", {"path": pairs[0][0]}), preview=preview)
    extra = tuple(r.notice for r in recovered if r.notice is not None)
    if extra:
        outcome = MoveOutcome(outcome.status, outcome.moves, outcome.links, outcome.notice,
                              extra + outcome.notices, outcome.preview, outcome.done)
    return outcome


def _run(gate: fsio.Gate, pairs: list[tuple[str, str]], preview: bool) -> MoveOutcome:
    rows: list[tuple[str, str, str]] = []
    done: dict[str, str] = {}
    stop: Optional[tuple[str, Notice]] = None
    moved_now = False
    for source, dest in pairs:
        there, target_there = _exists(gate, source), _exists(gate, dest)
        if not there and target_there and _moved_before(gate, source, dest):
            rows.append((source, dest, ALREADY))
            done[source] = dest
            continue
        if not there:
            stop = (ERROR, Notice("notes.not_found", {"path": source}))
            break
        if target_there:
            stop = (CONFLICT, Notice("fsio.already_exists", {"path": dest}))
            break
        if preview:
            rows.append((source, dest, PLANNED))
            done[source] = dest
            continue
        result = fsio.move(gate, source, dest)
        if result.status != WRITTEN:
            stop = (result.status if result.status in (CONFLICT, ERROR) else ERROR,
                    result.notice or Notice("fsio.write_failed", {"path": dest}))
            break
        _remember_move(gate, source, dest)
        rows.append((source, dest, MOVED))
        done[source] = dest
        moved_now = True
    links, notices = _relink_all(gate, done, preview=preview, planned=preview) if done else ([], [])
    if stop is not None:
        status, notice = stop
        return MoveOutcome(status, tuple(rows), tuple(links), notice, tuple(notices), preview, done)
    status = WRITTEN if (moved_now or links or (preview and rows and any(r[2] == PLANNED for r in rows))) \
        else UNCHANGED
    return MoveOutcome(status, tuple(rows), tuple(links), None, tuple(notices), preview, done)


__all__ = ["ALREADY", "MOVED", "MoveError", "MoveOutcome", "MoveRequest", "PLANNED",
           "move_notes", "parse_move", "relink"]
