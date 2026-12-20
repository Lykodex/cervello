"""Role renames (layer 1): a vault an older version set up keeps its memory
files under the role names of that version; this module moves them to the
current names (``paths.ROLES``) and back.

* **Which.** ``paths.FORMER_ROLES``: the card file and the knowledge folder.
  A former name moves only when it is a real file or folder (not a link)
  and the current name does not exist; when both exist nothing moves, nothing is
  merged or deleted (:func:`conflicts`, said by the health report). Names
  match without regard to case where the disk does; the former spelling on
  disk is recorded and given back.
* **Only an older vault.** Names move only when the record says the vault
  came from a version before ``paths.RENAMED_SINCE`` (state ``due``, written
  by :func:`prepare`, the setup step of such an upgrade) and the vault's
  active version is ``RENAMED_SINCE`` or later. No record (a new vault, a
  folder the system was never installed in) means nothing to do: a folder of
  the person's own that happens to bear a former name is never moved.
* **Record first.** Before anything moves, the record in the local area
  (``paths.renames_relpath``, it goes with the vault) gets what will move;
  after the move the entry is marked done. A run cut at any point is
  finished by the next one; a name marked done is never moved again, on this
  computer or another one the vault is synced to.
* **Links.** Only the knowledge index (``paths.ROLES["knowledge_index"]``)
  is changed: its links into the former folder point to the new one. Its
  fingerprints before and after are kept in the record. No other file is
  touched.
* **Back** (:func:`undo`): run by the updater when going back to a version
  before ``paths.RENAMED_SINCE``, under the lock, before the active version
  changes. The record first says ``back`` (nothing moves forward again until
  an upgrade prepares it anew); then the session cards the system wrote in
  the current heading form get the former one (that version reads only that
  one), every current name goes back to the former one (recorded or not: a
  name this version created is given the former one too, except a current
  name that was there before the upgrade), each under the conflict rule of
  the forward way, and the index's links go back.

Who calls :func:`apply`: the event engine at an opening or a message and
the command entry, never while an install, upgrade or revert is half done
(they check). Nothing here takes a decision about when.
"""

from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

from engine import formats, fsio, paths, release
from engine.lang import card_words as cw
from engine.settings import Notice

# Link openings rewritten in the knowledge index: wiki links, Markdown links
# (with or without angle brackets). Matched without regard to case.
_LINK_OPENING = r"(\[\[|\]\(<?)"

DUE = "due"  # an older vault: its former names move
BACK = "back"  # gone back before the renames: nothing moves forward
_STATES = (DUE, BACK)


@dataclass(frozen=True)
class Pair:
    role: str
    old: str  # stored path under the former name
    new: str  # stored path under the current name

    @property
    def old_name(self) -> str:
        """The former path as the person reads it (a folder ends with ``/``)."""
        return self.old + ("/" if self.role.endswith("_dir") else "")

    @property
    def new_name(self) -> str:
        return self.new + ("/" if self.role.endswith("_dir") else "")

    def shown(self) -> str:
        """``old → new`` as the person reads it."""
        return f"{self.old_name} → {self.new_name}"


def pairs() -> tuple[Pair, ...]:
    return tuple(Pair(role, old, paths.ROLES[role]) for role, old in paths.FORMER_ROLES.items())


def before(version: Any) -> bool:
    """Is ``version`` one before the renames?"""
    return release.is_version(version) and release.version_key(str(version)) < release.version_key(
        paths.RENAMED_SINCE)


def _active_since(vault: str) -> bool:
    active = release.active_version(vault)
    return active is not None and not before(active)


def _kind(vault: str, rel: str) -> Optional[str]:
    """``"real"``, ``"link"`` or None (missing) for a stored path."""
    try:
        st = os.lstat(paths.from_vault_relpath(vault, rel))
    except (OSError, ValueError):
        return None
    return "link" if paths.is_link_stat(st) else "real"


def _on_disk(vault: str, rel: str) -> str:
    """``rel`` with its last part spelled as on disk (a disk that ignores
    case finds ``Knowledge`` for ``knowledge``)."""
    parent, _, name = rel.rpartition("/")
    try:
        names = os.listdir(paths.from_vault_relpath(vault, parent) if parent else vault)
    except (OSError, ValueError):
        return rel
    if name in names:
        return rel
    found = sorted(n for n in names if n.casefold() == name.casefold())
    return (parent + "/" if parent else "") + found[0] if found else rel


def _on_disk_pending(vault: str) -> tuple[Pair, ...]:
    return tuple(Pair(p.role, _on_disk(vault, p.old), p.new) for p in pairs()
                 if _kind(vault, p.old) == "real" and _kind(vault, p.new) is None)


def _on_disk_conflicts(vault: str) -> tuple[Pair, ...]:
    return tuple(Pair(p.role, _on_disk(vault, p.old), p.new) for p in pairs()
                 if _kind(vault, p.old) == "real" and _kind(vault, p.new) is not None)


def pending(vault: str, *, older: bool = False) -> tuple[Pair, ...]:
    """Former names that can move now: on disk (two ``lstat`` per pair),
    then the record (read only when the disk has one). ``older``: the vault
    is known to come from a version before the renames (the setup step of
    such an upgrade), the record is not asked."""
    found = _on_disk_pending(vault)
    if not found or older:
        return found
    doc = _record_quietly(vault)
    if not _open(vault, doc):
        return ()
    done = _done_roles(doc)
    return tuple(p for p in found if p.role not in done)


def conflicts(vault: str, *, older: bool = False) -> tuple[Pair, ...]:
    """Former names that stand beside the current one (nothing moves), in a
    vault whose names move (``older`` as :func:`pending`)."""
    found = _on_disk_conflicts(vault)
    if not found or older:
        return found
    return found if _open(vault, _record_quietly(vault)) else ()


# ---------------------------------------------------------------------------
# record
# ---------------------------------------------------------------------------
class RecordUnreadable(Exception):
    """The record is there but cannot be read: nothing is guessed."""


def _valid_entry(entry: Any) -> bool:
    if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in ("role", "from", "to")):
        return False
    role = entry["role"]
    return (role in paths.FORMER_ROLES and entry["to"] == paths.ROLES[role]
            and entry["from"].casefold() == paths.FORMER_ROLES[role].casefold()
            and isinstance(entry.get("when", ""), str) and isinstance(entry.get("done", False), bool))


def _valid_index(index: Any) -> bool:
    if index is None:
        return True
    return (isinstance(index, dict) and all(isinstance(index.get(k, ""), str) for k in ("path", "before", "after"))
            and isinstance(index.get("done", False), bool))


def _valid(doc: Any) -> bool:
    if formats.check(formats.RENAMES_RECORD, doc) != formats.OK:
        return False
    renamed, existed = doc.get("renamed"), doc.get("existed", [])
    current = {paths.ROLES[r] for r in paths.FORMER_ROLES}
    return (doc.get("state", DUE) in _STATES and isinstance(renamed, list) and all(_valid_entry(e) for e in renamed)
            and len({e["role"] for e in renamed}) == len(renamed)
            and isinstance(existed, list) and all(isinstance(x, str) and x in current for x in existed)
            and _valid_index(doc.get("index")))


def read_record(gate: fsio.Gate) -> Optional[dict]:
    """The record, None when there is none. RecordUnreadable otherwise
    (every field is checked: a damaged one is never half used)."""
    try:
        doc = json.loads(gate.read(paths.renames_relpath()).text)
    except FileNotFoundError:
        return None
    except (fsio.Unreadable, OSError, ValueError) as exc:
        raise RecordUnreadable(str(exc)) from None
    if not _valid(doc):
        raise RecordUnreadable("format")
    return doc


def _record_quietly(vault: str, gate: Optional[fsio.Gate] = None) -> Optional[dict]:
    """The record, None when there is none or it cannot be read."""
    if not os.path.lexists(paths.from_vault_relpath(vault, paths.renames_relpath())):
        return None
    try:
        return read_record(gate or fsio.Gate(vault))
    except RecordUnreadable:
        return None


def _save(gate: fsio.Gate, doc: dict) -> fsio.WriteResult:
    return gate.write(paths.renames_relpath(), json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


def _open(vault: str, doc: Optional[dict]) -> bool:
    """Do names move forward in this vault now?"""
    return doc is not None and doc.get("state", DUE) == DUE and _active_since(vault)


def _done_roles(doc: dict) -> set[str]:
    return {e["role"] for e in doc["renamed"] if e.get("done")}


def _entry(doc: Optional[dict], role: str) -> Optional[dict]:
    return next((e for e in doc["renamed"] if e["role"] == role), None) if doc else None


def _settled(vault: str, doc: dict) -> list[dict]:
    """Entries moved but not yet marked done (a run cut after its move)."""
    return [e for e in doc["renamed"] if not e.get("done")
            and _kind(vault, e["from"]) is None and _kind(vault, e["to"]) == "real"]


def _index_open(vault: str, doc: dict) -> bool:
    entry = _entry(doc, "knowledge_dir")
    return bool(entry) and not (doc.get("index") or {}).get("done") and _kind(vault, entry["to"]) == "real" \
        and _kind(vault, entry["from"]) is None


def needed(vault: str, gate: Optional[fsio.Gate] = None) -> bool:
    """Is there anything to do: a name to move, or a step of an earlier run
    still open? No record, an unreadable one, a vault going back or an
    active version before the renames: nothing."""
    doc = _record_quietly(vault, gate)
    if not _open(vault, doc):
        return False
    done = _done_roles(doc)
    return any(p.role not in done for p in _on_disk_pending(vault)) or bool(_settled(vault, doc)) \
        or _index_open(vault, doc)


def prepare(gate: fsio.Gate) -> fsio.WriteResult:
    """The setup step of an upgrade from a version before the renames: a new
    record that lets the former names move at the new engine's first run.
    The current names already there are noted: they are the person's own,
    going back leaves them."""
    existed = [paths.ROLES[r] for r in paths.FORMER_ROLES if _kind(gate.root, paths.ROLES[r]) is not None]
    return _save(gate, formats.stamp(formats.RENAMES_RECORD, {"state": DUE, "renamed": [], "existed": existed}))


def knowledge_moved(vault: str) -> bool:
    """Was the knowledge folder of this vault moved (and the vault not gone
    back since)?"""
    doc = _record_quietly(vault)
    entry = _entry(doc, "knowledge_dir")
    return bool(entry) and doc.get("state", DUE) == DUE and (bool(entry.get("done")) or entry in _settled(vault, doc))


# ---------------------------------------------------------------------------
# the knowledge index's links
# ---------------------------------------------------------------------------
def _links(folder: str) -> "re.Pattern[str]":
    """Links into ``folder`` (any case): group 1 is the opening."""
    return re.compile(_LINK_OPENING + re.escape(folder) + "/", re.IGNORECASE)


def _relink(text: str, old_dir: str, new_dir: str) -> tuple[Optional[str], int]:
    """``text`` with its links into ``old_dir`` pointing into ``new_dir``,
    and how many; None when there is none, or when some link already points
    into ``new_dir`` (then the change could not be undone exactly)."""
    if _links(new_dir).search(text):
        return None, 0
    new, count = _links(old_dir).subn(lambda m: m.group(1) + new_dir + "/", text)
    return (new, count) if count else (None, 0)


def _index_rel(folder: str) -> str:
    return folder + "/" + paths.ROLES["knowledge_index"].split("/", 1)[1]


def _index_step(gate: fsio.Gate, doc: dict) -> tuple[int, list[Notice]]:
    """Rewrite the index's links once (record first). Returns how many
    links changed."""
    old_dir, new_dir = paths.FORMER_ROLES["knowledge_dir"], paths.ROLES["knowledge_dir"]
    rel = paths.ROLES["knowledge_index"]
    info = doc.get("index") or {}
    if info.get("done"):
        return 0, []
    try:
        current = gate.read(rel)
    except FileNotFoundError:
        current = None
    except (fsio.Unreadable, OSError, ValueError):
        return 0, [Notice("renames.index_unreadable", {"path": rel})]
    if current is not None and "after" in info and current.fingerprint == info["after"]:
        doc["index"] = dict(info, done=True)  # written by a run cut before saying so
        _save(gate, doc)
        return 0, []
    new, count = _relink(current.text, old_dir, new_dir) if current is not None else (None, 0)
    if new is None or (info and current is not None and current.fingerprint != info.get("before")):
        doc["index"] = {"path": rel, "done": True}
        _save(gate, doc)
        return 0, []
    doc["index"] = {"path": rel, "before": current.fingerprint, "after": fsio.fingerprint(new), "done": False}
    saved = _save(gate, doc)
    if not saved.ok:
        return 0, [saved.notice] if saved.notice else []
    written = gate.write(rel, new, expected=current.fingerprint)
    if not written.ok:
        return 0, [written.notice] if written.notice else []
    doc["index"]["done"] = True
    _save(gate, doc)
    return count, []


def _index_back(gate: fsio.Gate, old_dir: str) -> tuple[int, Optional[Notice], bool]:
    """The index, now in ``old_dir`` again: its links into the current
    folder point into ``old_dir`` (the mirror of the forward way; left as it
    is, and said, when it links into both). (links changed, notice, failed)."""
    rel = _index_rel(old_dir)
    try:
        current = gate.read(rel)
    except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
        return 0, None, False
    back, count = _relink(current.text, paths.ROLES["knowledge_dir"], old_dir)
    if back is None:
        mixed = _links(paths.ROLES["knowledge_dir"]).search(current.text) is not None
        return 0, Notice("renames.index_kept", {"path": rel}) if mixed else None, False
    written = gate.write(rel, back, expected=current.fingerprint)
    if not written.ok:
        return 0, written.notice or Notice("fsio.write_failed", {"path": rel}), True
    return count, None, False


# ---------------------------------------------------------------------------
# session cards back to the former heading form
# ---------------------------------------------------------------------------
# Only cards the system wrote: a heading in the current form right above the
# card's start mark (a card's text can hold neither a heading-like line nor a
# mark-like one). The forms are ``memory.card``'s; tests keep the two in step.
_NOW_HEADING = re.compile(r"^## (?P<day>\d{1,2}) (?P<month>\S+) (?P<year>\d{4})"
                          + re.escape(cw.HEADING_TIME_SEPARATOR) + r"(?P<hour>\d{2}):(?P<minute>\d{2})(?P<rest>.*)$")
_START_MARK = re.compile(r"^<!-- " + re.escape(cw.MARK_WORD) + " " + re.escape(cw.MARK_SESSION)
                         + r"=(?P<owner>\S+) (?:" + re.escape(cw.MARK_ID) + r"=\S+ )?"
                         + re.escape(cw.MARK_OFFSET) + r"=[+-]\d{2}:\d{2} -->$")
_END_MARK = re.compile(r"^<!-- " + re.escape(cw.MARK_END) + " " + re.escape(cw.MARK_WORD) + r" .*-->$")
_DECIDED = re.compile(r"^(?P<lead>- )" + re.escape(cw.DECISION_WORD) + r"(?: " + re.escape(cw.DECISION_BY_WORD)
                      + r" (?P<by>[^:\n]+?))?: ")
_MONTH_OF = {name: number for number, name in enumerate(cw.MONTHS, 1)}
FORMER_SEPARATOR = " · "  # the former heading's separator


def cards_back_text(text: str) -> tuple[str, int]:
    """``text`` (a card file) with every system-written card in the current
    heading form put back in the former one, its decision lines too (a name
    in round brackets gets square ones: the former form allows no round
    bracket in it); and how many cards changed."""
    lines = text.split("\n")
    out: list[str] = []
    count = 0
    i = 0
    while i < len(lines):
        head = _NOW_HEADING.match(lines[i])
        mark = _START_MARK.match(lines[i + 1]) if head and i + 1 < len(lines) else None
        month = _MONTH_OF.get(head["month"]) if mark else None
        if not month:
            out.append(lines[i])
            i += 1
            continue
        owner = mark["owner"]
        prefix = None if owner == cw.MARK_NO_SESSION else owner
        rest = head["rest"]
        tail = f" ({cw.HEADING_SESSION_WORD} {prefix})"
        if prefix is not None and rest.endswith(tail):
            rest = rest[:-len(tail)]
        label = rest[len(cw.HEADING_LABEL_SEPARATOR):] if rest.startswith(cw.HEADING_LABEL_SEPARATOR) else rest.strip()
        former = f"## {int(head['year']):04d}-{month:02d}-{int(head['day']):02d} {head['hour']}:{head['minute']}"
        former += (FORMER_SEPARATOR + label if label else "") + (FORMER_SEPARATOR + prefix if prefix else "")
        out += [former, lines[i + 1]]
        i += 2
        count += 1
        while i < len(lines) and not _END_MARK.match(lines[i]) and not _NOW_HEADING.match(lines[i]):
            decided = _DECIDED.match(lines[i])
            if decided:
                # the former form takes no bracket in the name: round ones become square
                by = f" ({decided['by'].replace('(', '[').replace(')', ']')})" if decided["by"] else ""
                lines[i] = decided["lead"] + cw.FORMER_DECISION_WORD + by + ": " + lines[i][decided.end():]
            out.append(lines[i])
            i += 1
    return "\n".join(out), count


def _cards_back(gate: fsio.Gate, rel: str) -> tuple[int, Optional[Notice]]:
    try:
        current = gate.read(rel)
    except FileNotFoundError:
        return 0, None
    except (fsio.Unreadable, OSError, ValueError):
        return 0, Notice("renames.index_unreadable", {"path": rel})
    text, count = cards_back_text(current.text)
    if not count:
        return 0, None
    written = gate.write(rel, text, expected=current.fingerprint)
    return (count, None) if written.ok else (0, written.notice or Notice("fsio.write_failed", {"path": rel}))


def cards_to_put_back(gate: fsio.Gate) -> int:
    """How many cards :func:`undo` would put back in the former heading form
    (for a revert's plan): only when the card file goes back."""
    if not any(p.role == "last_session" for p in planned_back(gate)):
        return 0
    try:
        return cards_back_text(gate.read(paths.ROLES["last_session"]).text)[1]
    except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
        return 0


# ---------------------------------------------------------------------------
# forward and back
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Result:
    moved: tuple[Pair, ...] = ()  # forward: moved now; back: moved back now
    kept: tuple[Pair, ...] = ()  # could not move (the other name exists)
    links: int = 0  # index links changed
    notices: tuple[Notice, ...] = ()  # problems
    failed: bool = False  # a write failed: the record stays, a later run finishes

    def notice(self) -> Optional[Notice]:
        """The one line that tells what moved forward (None when nothing did)."""
        if not self.moved:
            return None
        return Notice("renames.done", {"names": "; ".join(p.shown() for p in self.moved)})


def _stamp(now: Optional[datetime.datetime]) -> str:
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")


def _unreadable() -> Result:
    return Result(notices=(Notice("renames.record_unreadable", {"path": paths.renames_relpath()}),), failed=True)


def apply(gate: fsio.Gate, *, now: Optional[datetime.datetime] = None) -> Result:
    """Move the former names that can move and fix the index's links,
    under the vault lock (fsio.Busy when it cannot be had). Nothing unless
    the record says the vault came from an older version and the active
    version is one after the renames."""
    with gate.locked():
        try:
            doc = read_record(gate)
        except RecordUnreadable:
            return _unreadable()
        root = gate.root
        if not _open(root, doc):
            return Result()
        done = _done_roles(doc)
        todo = [p for p in _on_disk_pending(root) if p.role not in done]
        added = [p for p in todo if _entry(doc, p.role) is None]
        if added:
            doc["renamed"] = doc["renamed"] + [{"role": p.role, "from": p.old, "to": p.new, "when": _stamp(now)}
                                               for p in added]
            saved = _save(gate, doc)
            if not saved.ok:
                return Result(notices=(saved.notice,) if saved.notice else (), failed=True)
        moved, kept, notices = [], [], []
        for found in todo:
            entry = _entry(doc, found.role)
            pair = Pair(found.role, entry["from"], entry["to"])
            result = fsio.move(gate, pair.old, pair.new)
            if result.status == fsio.WRITTEN:
                moved.append(pair)
            elif result.status == fsio.CONFLICT:
                kept.append(pair)
            elif not result.ok and result.notice is not None:
                notices.append(result.notice)
        settled = _settled(root, doc)
        for entry in settled:
            entry["done"] = True
        if settled:
            saved = _save(gate, doc)
            if not saved.ok and saved.notice is not None:
                notices.append(saved.notice)
        links = 0
        if _index_open(root, doc) and _entry(doc, "knowledge_dir").get("done"):
            links, more = _index_step(gate, doc)
            notices += more
        return Result(tuple(moved), tuple(kept), links, tuple(notices), failed=bool(notices))


def _back_plan(root: str, doc: Optional[dict]) -> list[tuple[Pair, bool]]:
    """Each current name that goes back: (pair, whether it can move; False
    when the former name exists again). A current name that was there before
    the upgrade (the person's own) stays; so does a link."""
    existed = set(doc.get("existed", ())) if doc else set()
    plan = []
    for role, former in paths.FORMER_ROLES.items():
        entry = _entry(doc, role)
        new = paths.ROLES[role]
        if _kind(root, new) != "real" or (new in existed and not (entry and entry.get("done"))):
            continue
        pair = Pair(role, entry["from"] if entry else former, new)
        plan.append((pair, _kind(root, pair.old) is None))
    return plan


def planned_back(gate: fsio.Gate) -> tuple[Pair, ...]:
    """What :func:`undo` would move back (for a revert's plan)."""
    try:
        doc = read_record(gate)
    except RecordUnreadable:
        return ()
    return tuple(pair for pair, can in _back_plan(gate.root, doc) if can)


def undo(gate: fsio.Gate) -> Result:
    """Move the current names back to the former ones and the index's links
    with them, under the lock the caller holds (or takes here). The record
    stays, saying ``back``. Run again (a cut revert resumed), it does what is
    left."""
    with gate.locked():
        try:
            doc = read_record(gate)
        except RecordUnreadable:
            return _unreadable()
        root = gate.root
        plan = _back_plan(root, doc)
        if (plan or doc is not None) and (doc is None or doc.get("state", DUE) != BACK):
            doc = dict(doc or formats.stamp(formats.RENAMES_RECORD, {"renamed": []}), state=BACK)
            saved = _save(gate, doc)
            if not saved.ok:
                return Result(notices=(saved.notice,) if saved.notice else (), failed=True)
        moved, kept, notices = [], [], []
        if any(pair.role == "last_session" and can for pair, can in plan):
            _count, problem = _cards_back(gate, paths.ROLES["last_session"])
            if problem is not None:
                return Result(notices=(problem,), failed=True)
        for pair, can in plan:
            result = fsio.move(gate, pair.new, pair.old) if can else None
            if result is not None and result.status == fsio.WRITTEN:
                moved.append(pair)
            elif result is None or result.status == fsio.CONFLICT:
                kept.append(pair)
                notices.append(Notice("renames.back_kept", {"old": pair.old_name, "new": pair.new_name}))
            elif not result.ok:
                return Result(tuple(moved), tuple(kept), 0, tuple(notices) + (
                    (result.notice,) if result.notice else ()), failed=True)
        links = 0
        entry = _entry(doc, "knowledge_dir")
        old_dir = entry["from"] if entry else paths.FORMER_ROLES["knowledge_dir"]
        if _kind(root, old_dir) == "real" and _kind(root, paths.ROLES["knowledge_dir"]) is None:
            links, problem, failed = _index_back(gate, old_dir)
            if problem is not None:
                notices.append(problem)
            if failed:
                return Result(tuple(moved), tuple(kept), 0, tuple(notices), failed=True)
        return Result(tuple(moved), tuple(kept), links, tuple(notices))


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------
_SKIPPED_TOP = ("memory_dir", "receipts_dir", "views_dir")


def links_to_former(vault: str) -> list[str]:
    """Notes outside the memory folder, the receipts and the views (history,
    left as written) that still link into the former knowledge folder (any
    of the three link forms, any case), as stored paths in walk order. Empty
    for a vault whose knowledge folder this module did not move."""
    if not knowledge_moved(vault):
        return []
    needle = _links(paths.FORMER_ROLES["knowledge_dir"])
    skipped = {paths.ROLES[r].casefold() for r in _SKIPPED_TOP}
    root = os.path.abspath(vault)
    found: list[str] = []
    for current, dirs, files in os.walk(root):
        rel_dir = os.path.relpath(current, root).replace(os.sep, "/")
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and (d if rel_dir == "." else rel_dir + "/" + d).casefold() not in skipped)
        for name in sorted(files):
            if name.startswith(".") or not name.lower().endswith((".md", ".markdown")):
                continue
            try:
                text = fsio.read_text(os.path.join(current, name)).text
            except (OSError, fsio.Unreadable):
                continue
            if needle.search(text):
                found.append(name if rel_dir == "." else rel_dir + "/" + name)
    return found


def describe(result: Result) -> dict[str, Any]:
    """A result as plain data (command output, tests)."""
    return {"moved": [{"from": p.old, "to": p.new} for p in result.moved],
            "kept": [{"from": p.old, "to": p.new} for p in result.kept], "links": result.links}


__all__ = ["BACK", "DUE", "Pair", "RecordUnreadable", "Result", "apply", "before", "cards_back_text",
           "cards_to_put_back", "conflicts", "describe", "knowledge_moved", "links_to_former", "needed", "pairs",
           "pending", "planned_back", "prepare", "read_record", "undo"]
