"""Archiving: the monthly archive and the decision ledger (``memory.archive``, layer 2).

When ``Memoria/Sessioni.md`` or ``Memoria/Argomenti-Aperti.md`` is over
its cap, :func:`collect` moves old records into ``Memoria/Archivio/<YYYY-MM>.md``
(the month of the run; the record keeps its own date) and copies the decision lines of the
cards it moves into ``Memoria/Decisioni.md``.

**What moves.** A record is a dated heading and everything below it.

* Session cards (``memory.card``): never a card of an open session, an
  orphan card written within the open window, the newest card of the file, a
  future-dated card, or a card that holds a heading whose date cannot be read
  (that undated record stays in place, so the card above it stays too).
* Topics (``memory.topics``): only closed topics with a readable closing date;
  never an open (running or waiting) topic, never the newest closed topic,
  never other sections of the file.

Order: oldest first; moving stops once the file is under the early-warning
share of its cap (``prewarn_ratio``). From a file that is not over its cap
only records already in the archive (a cut run) are taken out. When only
content that may not move keeps a file over its cap, nothing moves and a
notice proposes shortening it by hand. Of byte-identical records only the
uppermost moves; the others stay, with a notice (no line is dropped).

**Writing order** (under the vault lock, every write through ``fsio.Gate``):
decision ledger, the archive file, then the live files (the topics file,
then the card file). Every write is atomic
and repeat-safe by content: an entry already in an archive file of the last
``archive_dedupe_months`` months and of this month is not written again,
and a record still in a live file whose entry is already archived is taken
out of the live file (the second half of a cut run), unless it is a copy an
earlier run left on purpose (the entry's mark counts the copies). So a run cut at
any point is completed by the next one, without a loss or a double, and
without a journal (one that sits in a machine's workspace would not travel
with a synced vault).

**Open lines of the archived cards.** The next step and the open
questions of every card the run moves, when the card was saved within
``carried_card_days``, are copied verbatim into the carried section at the
end of ``Memoria/Argomenti-Aperti.md`` (``memory.topics``), each under the
heading of the card it came from. A line whose text is already there (in the
section, or as an open topic's next step or question) is not copied again.
The newest cards' lines go first; copying stops at the first line that would
take the file over ``carried_stop_ratio`` of its cap (above the share an
archive run brings the file down to, so a run that archives topics too still
has room to copy), and the result lists the lines not copied (the archive
still runs). A line holding a Markdown heading line is not copied either (it
would break the file's sections) and is listed too. The text goes through the
secret rule (from inside the vault: masked when the filter is on); a line
holding a full session key is not copied and not listed, only a notice says
so. The topics file is written before
the card file, so a cut run is completed by the next one like any other step.

**No model.** Records are moved and copied verbatim; nothing is summarised
or rewritten.
"""

from __future__ import annotations

import datetime
import os
import posixpath
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional

from engine import fsio, lang, mdfile, paths, secretscan, settings
from engine.lang import archive_words as W
from engine.lang import card_words
from engine.memory import card, topics
from engine.settings import Notice

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

CARDS = card.ROLE  # Memoria/Sessioni.md
TOPICS = topics.ROLE  # Memoria/Argomenti-Aperti.md
SOURCES = (CARDS, TOPICS)

# Why a record stays where it is (counts in :class:`SourceReport.kept`).
KEPT_OPEN = "open"  # an open session's card, a recent orphan card, an open topic
KEPT_NEWEST = "newest"  # the newest card of the file, the newest closed topic
KEPT_FUTURE = "future"  # a future-dated card
KEPT_UNDATED = "undated"  # holds (or is) a heading whose date cannot be read

_RETRY_KEYS = ("fsio.conflict_changed", "fsio.already_exists", "fsio.conflict_missing")
_MARK_PREFIX = f"<!-- {W.MARK_WORD} "
_ENTRY_MARK = re.compile("^" + re.escape(_MARK_PREFIX) + re.escape(W.MARK_FROM) + r"=(?P<source>\S+)"
                         + r"(?: " + re.escape(W.MARK_COPIES) + r"=(?P<copies>[1-9][0-9]{0,5}))? -->$")
# ``- Deciso: ...``, ``- Deciso da Ada: ...``; and the former ``- Decisione: ...``,
# ``- Decisione (Ada): ...`` of older cards.
_DECISION = re.compile(r"^[-*+][ \t]+(?:" + re.escape(card_words.DECISION_WORD)
                       + r"(?:[ \t]+" + re.escape(card_words.DECISION_BY_WORD) + r"[ \t]+[^:\n]+?)?"
                       + r"|" + re.escape(card_words.FORMER_DECISION_WORD) + r"(?:[ \t]*\([^()\n]*\))?)"
                       + r"[ \t]*:", re.IGNORECASE)
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_CARD_END_MARK = re.compile(r"^<!--\s*" + re.escape(card_words.MARK_END) + r"\s+"
                            + re.escape(card_words.MARK_WORD) + r"\s.*-->\s*$")
_LIST_ITEM = re.compile(r"^[-*+][ \t]+")

# Why a carried line was not copied (:attr:`CarriedLine.reason`).
NOT_COPIED_NEAR_CAP = "near_cap"  # the topics file reached carried_stop_ratio of its cap
NOT_COPIED_HEADING = "heading"  # the line holds a Markdown heading line
# A line holding a full session key is never written, not even in the result:
# a notice only (archive.carried_session_key).


# ---------------------------------------------------------------------------
# model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Entry:
    """A record that may move. ``[start, end)`` is what leaves the live text
    (the record and the blank lines after it); ``text`` is the record itself,
    verbatim, ending with one newline."""

    source: str  # in-vault path of the live file
    start: int
    end: int
    text: str
    order: tuple  # sort key: oldest first, then file position
    month: tuple[int, int]  # (year, month) of the run: its archive file (product owner, 2026-12-09)
    date: str  # the record's date as shown (ISO day)
    decisions: str = ""  # the card's decision group for the ledger ("" when none)
    copies: int = 1  # byte-identical movable copies in the live file when it was archived

    @property
    def heading(self) -> str:
        return self.text.split("\n", 1)[0]

    @property
    def block(self) -> str:
        """The entry as it stands in an archive file: hidden mark + record.
        The mark counts the identical copies the live file held (``copie=``)
        when there were more than one: one moved, the others stayed."""
        count = f" {W.MARK_COPIES}={self.copies}" if self.copies > 1 else ""
        return f"{_MARK_PREFIX}{W.MARK_FROM}={self.source}{count} -->\n" + self.text

    @property
    def target(self) -> str:
        return paths.archive_month_relpath(*self.month)


@dataclass(frozen=True)
class Move:
    """One record the run moves (or, in a preview, would move)."""

    heading: str
    date: str
    to: str  # archive file
    already_archived: bool  # the entry was in the archive already (a cut run completed)


@dataclass(frozen=True)
class SourceReport:
    """One live file. ``size``/``size_after``: the measure its cap applies to
    (for the card file without open sessions' cards)."""

    path: str
    size: int
    cap: int
    size_after: int
    moved: tuple[Move, ...] = ()
    kept: Mapping[str, int] = field(default_factory=dict)

    @property
    def over_cap(self) -> bool:
        return self.size > self.cap

    def as_json(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "cap": self.cap, "over_cap": self.over_cap,
                "size_after": self.size_after,
                "moved": [{"heading": m.heading, "date": m.date, "to": m.to,
                           "already_archived": m.already_archived} for m in self.moved],
                "kept": dict(self.kept)}


@dataclass(frozen=True)
class CarriedLine:
    """A next step or open question of a moved card: copied into the topics
    file, or (with ``reason``) not."""

    card: str  # the heading of the card it comes from, without the "## "
    kind: str  # topics.KIND_NEXT_STEP or topics.KIND_QUESTION
    text: str  # as copied (masked when the secret filter is on)
    reason: str = ""

    def as_json(self) -> dict[str, Any]:
        out = {"card": self.card, "kind": self.kind, "text": self.text}
        if self.reason:
            out["reason"] = self.reason
        return out


@dataclass(frozen=True)
class BrokenLink:
    """A link that worked before the move and does not after it."""

    path: str  # the file the link is in after the move
    link: str  # the link as written
    line: int  # its line in that file


@dataclass(frozen=True)
class Result:
    """``status``: WRITTEN (something moved or was completed), UNCHANGED
    (nothing to do, or nothing may move), CONFLICT, ERROR. With ``preview``
    nothing was written; the status says what the run would do. ``paths``:
    files written (or that would be). ``notice``: why, for CONFLICT and
    ERROR; ``notices``: warnings and information."""

    status: str
    paths: tuple[str, ...] = ()
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    preview: bool = False
    sources: tuple[SourceReport, ...] = ()
    decisions_added: int = 0
    broken_links: tuple[BrokenLink, ...] = ()
    carried: tuple[CarriedLine, ...] = ()  # copied into the topics file
    not_carried: tuple[CarriedLine, ...] = ()  # left out, with the reason

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, UNCHANGED)

    @property
    def needed(self) -> bool:
        """A live file is over its cap (archiving had something to decide)."""
        return any(s.over_cap for s in self.sources)

    def as_json(self) -> dict[str, Any]:
        return {"files": [s.as_json() for s in self.sources],
                "decisions": {"path": paths.ROLES["decisions"], "added": self.decisions_added},
                "broken_links": [{"path": b.path, "link": b.link, "line": b.line} for b in self.broken_links],
                "carried": {"path": paths.ROLES[TOPICS], "copied": [c.as_json() for c in self.carried],
                            "not_copied": [c.as_json() for c in self.not_carried]}}


class _Stop(Exception):
    def __init__(self, status: str, notice: Notice):
        super().__init__(notice.key)
        self.status, self.notice = status, notice


# ---------------------------------------------------------------------------
# records of the live files
# ---------------------------------------------------------------------------
def _has_unreadable_date(text: str) -> bool:
    """Does ``text`` hold a heading that looks dated but whose date cannot be
    read (such a record stays in place)?"""
    return any(record.undated for record in mdfile.parse(text).records)


def _span_end(text: str, end: int) -> int:
    """``end`` moved over the blank lines that follow it."""
    while end < len(text) and text[end] == "\n":
        end += 1
    return end


def _verbatim(text: str) -> str:
    return text.rstrip("\n") + "\n"


def decision_lines(card_text: str) -> list[str]:
    """The decision lines of a card (``- Deciso: ...``, ``- Deciso da Ada:
    ...``; on older cards ``- Decisione: ...``, ``- Decisione (Ada): ...``),
    each with its continuation lines, verbatim. Lines inside a code fence are
    not decisions."""
    lines = card_text.split("\n")
    out: list[str] = []
    fence = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        opened = _FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence:
                fence = ""
            i += 1
            continue
        if opened:
            fence = opened.group(1)[0]
            i += 1
            continue
        if not _DECISION.match(line):
            i += 1
            continue
        out.append(line)
        i += 1
        while i < len(lines):
            nxt = lines[i]
            if nxt.strip() and nxt[:1] in (" ", "\t"):
                out.append(nxt)
                i += 1
            elif not nxt.strip() and i + 1 < len(lines) and lines[i + 1].strip() \
                    and lines[i + 1][:1] in (" ", "\t"):
                out.append(nxt)
                i += 1
            else:
                break
    return out


def _decision_group(card_text: str) -> str:
    """The card's group in the ledger: the card's heading (its date) and its
    decision lines, verbatim; "" when the card has no decision."""
    lines = decision_lines(card_text)
    if not lines:
        return ""
    return card_text.split("\n", 1)[0] + "\n" + "\n".join(lines) + "\n"


def _list_items(body: str) -> list[str]:
    """The items of a card's list section, each with its continuation lines
    (indented, or after a blank line when an indented line follows)."""
    lines = body.split("\n")
    items: list[list[str]] = []
    current: list[str] = []
    for i, line in enumerate(lines):
        if not line.strip():
            following = next((nxt for nxt in lines[i + 1:] if nxt.strip()), None)
            if current and following is not None and following[:1] in (" ", "\t"):
                current.append(line)
            elif current:
                items.append(current)
                current = []
        elif _LIST_ITEM.match(line) or not current:
            if current:
                items.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        items.append(current)
    return ["\n".join(item).rstrip() for item in items]


def open_lines(card_text: str) -> list[tuple[str, str]]:
    """``(kind, text)`` of a card's next step (the whole paragraph) and of
    each of its open questions (one list item each), verbatim; the card's end
    mark is left out. A section runs to the next of the card's own section
    headings (or the card's end): a heading line written inside a field
    belongs to the field's text."""
    wanted = {lang.fold(card_words.SECTION_NEXT_STEP): topics.KIND_NEXT_STEP,
              lang.fold(card_words.SECTION_QUESTIONS): topics.KIND_QUESTION}
    own = {lang.fold(name) for name in (card_words.SECTION_NEXT_STEP, card_words.SECTION_DONE,
                                        card_words.SECTION_QUESTIONS, card_words.SECTION_DECISIONS,
                                        card_words.SECTION_REASONS, card_words.SECTION_LINKS)}
    heads = [s for s in mdfile.parse(card_text).sections
             if s.level == 3 and lang.fold(s.title) in own]  # boundaries: number-ok
    out: list[tuple[str, str]] = []
    for at, section in enumerate(heads):
        kind = wanted.get(lang.fold(section.title))
        if kind is None:
            continue
        end = heads[at + 1].start if at + 1 < len(heads) else len(card_text)
        lines = card_text[section.start:end].split("\n")[1:]
        body = "\n".join(line for line in lines if not _CARD_END_MARK.match(line)).strip("\n").rstrip()
        if not body.strip():
            continue
        if kind == topics.KIND_NEXT_STEP:
            out.append((kind, body))
        else:
            out += [(kind, item) for item in _list_items(body)]
    return out


def _card_entries(text: str, open_prefixes: frozenset[str], now: datetime.datetime
                  ) -> tuple[list[Entry], dict[str, int]]:
    month = (now.year, now.month)
    rel = paths.ROLES[CARDS]
    doc = card.parse(text)
    newest = card.newest_card(doc, now)
    kept = {KEPT_OPEN: 0, KEPT_NEWEST: 0, KEPT_FUTURE: 0, KEPT_UNDATED: 0}
    entries = []
    for c in doc.cards:
        if c.at > now:
            kept[KEPT_FUTURE] += 1
        elif card.is_open(c, open_prefixes, now):
            kept[KEPT_OPEN] += 1
        elif newest is not None and c.start == newest.start:
            kept[KEPT_NEWEST] += 1
        elif _has_unreadable_date(c.text):
            kept[KEPT_UNDATED] += 1
        else:
            body = _verbatim(c.text)
            entries.append(Entry(rel, c.start, _span_end(doc.text, c.end), body,
                                 (c.at.astimezone(datetime.timezone.utc), c.start),
                                 month, c.local.date().isoformat(),
                                 _decision_group(body)))
    return entries, kept


def _topic_entries(text: str, now: datetime.datetime) -> tuple[list[Entry], dict[str, int]]:
    month = (now.year, now.month)
    rel = paths.ROLES[TOPICS]
    parsed = topics.parse(text)
    kept = {KEPT_OPEN: len(parsed.open_topics), KEPT_NEWEST: 0, KEPT_FUTURE: 0, KEPT_UNDATED: 0}
    dated = []
    for t in parsed.closed_topics:
        if t.closed_on is None or _has_unreadable_date(text[t.start:t.end]):
            kept[KEPT_UNDATED] += 1
        else:
            dated.append(t)
    newest = max(dated, key=lambda t: (t.closed_on, t.start)) if dated else None
    entries = []
    for t in dated:
        if t is newest:
            kept[KEPT_NEWEST] += 1
            continue
        entries.append(Entry(rel, t.start, t.end, _verbatim(text[t.start:t.end]), (t.closed_on, t.start),
                             month, t.closed_on.isoformat()))
    return entries, kept


def _remove(text: str, entries: Iterable[Entry]) -> str:
    """``text`` without the entries' spans (only blank lines around them
    change)."""
    chosen = sorted(entries, key=lambda e: e.start)
    if not chosen:
        return text
    out, at = [], 0
    for entry in chosen:
        out.append(text[at:entry.start])
        at = entry.end
    out.append(text[at:])
    new = "".join(out)
    if chosen[-1].end >= len(text) and new.endswith("\n\n"):
        new = new.rstrip("\n") + "\n"
    return new


def _same_source(marked: str, source: str) -> bool:
    try:
        return paths.current_relpath(marked) == paths.current_relpath(source)
    except ValueError:
        return marked == source


def _archived_copies(container: str, entry: Entry) -> Optional[int]:
    """When ``entry`` is a whole entry of the archive text ``container`` (its
    mark from the same live file on the line above, the end or a blank line
    and the next mark after it): the copies its mark counts; else None."""
    piece = entry.text
    at = container.find(piece)
    while at != -1:
        mark_end = at - 1
        mark_start = container.rfind("\n", 0, mark_end) + 1 if mark_end > 0 else 0
        mark = _ENTRY_MARK.match(container[mark_start:mark_end]) if mark_end >= 0 else None
        after = container[at + len(piece):]
        # an entry archived before a role rename names the file by its former path
        if mark is not None and _same_source(mark["source"], entry.source) and (
                not after.strip() or (after.startswith("\n") and after.lstrip("\n").startswith(_MARK_PREFIX))):
            return int(mark["copies"] or 1)
        at = container.find(piece, at + 1)
    return None


def _present(container: str, piece: str, *, next_mark: bool) -> bool:
    """Is ``piece`` (ending with a newline) a whole entry of ``container``:
    at a line start and followed by the end, or by a blank line (and, for the
    archive, the next entry's mark)?"""
    at = container.find(piece)
    while at != -1:
        after = container[at + len(piece):]
        if at == 0 or container[at - 1] == "\n":
            if not after.strip():
                return True
            if after.startswith("\n") and (not next_mark or after.lstrip("\n").startswith(_MARK_PREFIX)):
                return True
        at = container.find(piece, at + 1)
    return False


# ---------------------------------------------------------------------------
# links (links in the cards are checked after the move)
# ---------------------------------------------------------------------------
class _View:
    """Files as they are before or after the move: the files the run changes
    from ``texts``, the others from the vault."""

    def __init__(self, texts: Mapping[str, Optional[str]], exists: Callable[[str], bool],
                 read: Callable[[str], Optional[str]]):
        self.texts, self._exists, self._read = texts, exists, read

    def exists(self, rel: str) -> bool:
        key = _key(rel)
        for name, text in self.texts.items():
            if _key(name) == key:
                return text is not None
        return self._exists(rel)

    def text(self, rel: str) -> Optional[str]:
        key = _key(rel)
        for name, text in self.texts.items():
            if _key(name) == key:
                return text
        return self._read(rel)


def _key(rel: str) -> str:
    return lang.fold(rel)


def _candidates(target: str, source: str) -> list[str]:
    if target.startswith("/"):
        bases = [target.lstrip("/")]
    else:
        bases = [posixpath.join(posixpath.dirname(source), target), target]
    out = []
    for base in bases:
        norm = posixpath.normpath(base)
        if norm.startswith("..") or norm in (".", ""):
            continue
        out.append(norm)
        if not norm.lower().endswith(paths.ARCHIVE_FILE_SUFFIX):
            out.append(norm + paths.ARCHIVE_FILE_SUFFIX)
    return out


def _works(link: mdfile.Link, source: str, view: _View, changed: Iterable[str]) -> Optional[bool]:
    """True: the link reaches its file (and heading); False: it does not;
    None: the move cannot change it (a web address, or a bare note name that
    names none of the files the run changes)."""
    if link.kind == "url":
        return None
    target = link.target
    if not target:
        found: Optional[str] = source
    elif "/" not in target and not target.startswith("."):
        name = target if target.lower().endswith(paths.ARCHIVE_FILE_SUFFIX) else target + paths.ARCHIVE_FILE_SUFFIX
        found = next((rel for rel in changed if _key(posixpath.basename(rel)) == _key(name)), None)
        if found is None:
            return None
        if not view.exists(found):
            return False
    else:
        found = next((c for c in _candidates(target, source) if view.exists(c)), None)
        if found is None:
            return False
    if not link.heading:
        return True
    text = view.text(found)
    if text is None:
        return not found.lower().endswith(paths.ARCHIVE_FILE_SUFFIX)  # not a note: the heading is not ours to judge
    wanted = _key(" ".join(link.heading.split("#")[-1].split()))
    return any(_key(" ".join(s.title.split())) == wanted for s in mdfile.parse(text).sections)


def _broken_links(moved: Mapping[str, list[Entry]], before: Mapping[str, Optional[str]],
                  after: Mapping[str, Optional[str]], exists: Callable[[str], bool],
                  read: Callable[[str], Optional[str]]) -> tuple[BrokenLink, ...]:
    """Links in the moved records and in what stays in the live files that
    worked before the move and do not after it."""
    changed = tuple(after)
    old, new = _View(before, exists, read), _View(after, exists, read)
    found: list[BrokenLink] = []

    def check(text: str, old_source: str, new_source: str, new_text: str, offset: int) -> None:
        for link in mdfile.parse(text).links:
            if _works(link, old_source, old, changed) is True and _works(link, new_source, new, changed) is False:
                line = new_text.count("\n", 0, offset + link.start) + 1
                found.append(BrokenLink(new_source, text[link.start:link.end], line))

    for source, entries in moved.items():
        live = after.get(source)
        if live is not None:
            check(live, source, source, live, 0)
        for entry in entries:
            target = after.get(entry.target) or ""
            at = target.rfind(entry.text)
            offset = at if at != -1 else 0
            check(entry.text, source, entry.target, target, offset)
    return tuple(found)


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------
def _measure(role: str, open_prefixes: frozenset[str], now: datetime.datetime) -> Callable[[str], int]:
    if role == CARDS:
        return lambda text: card.size_report(card.parse(text), open_prefixes, now).measured
    return len


def _cap(role: str) -> int:
    return settings.default("last_session_cap" if role == CARDS else "open_topics_cap")


def _window_start(now: datetime.datetime) -> int:
    """First month (as a month count) of the repeat check window."""
    return now.year * paths.MONTHS_IN_YEAR + now.month - 1 - settings.default("archive_dedupe_months")


def _read(gate: fsio.Gate, rel: str) -> Optional[fsio.TextFile]:
    try:
        return gate.read(rel)
    except FileNotFoundError:
        return None
    except fsio.Unreadable as exc:
        raise _Stop(ERROR, Notice("fsio.unreadable_" + exc.reason, {"path": rel})) from None
    except (IsADirectoryError, NotADirectoryError, PermissionError):
        raise _Stop(ERROR, Notice("fsio.unreadable_os", {"path": rel})) from None


def _archive_files(gate: fsio.Gate, months: Iterable[tuple[int, int]], now: datetime.datetime
                   ) -> dict[str, Optional[fsio.TextFile]]:
    """The archive files of the repeat window and the target months (None:
    not there yet). An archive file that cannot be read stops the run: the
    repeat check needs it."""
    start = _window_start(now)
    wanted = {paths.archive_month_relpath(*m) for m in months}
    try:
        _rel, folder = gate.resolve(paths.ROLES["archive_dir"])
        with os.scandir(folder) as found:
            for item in found:
                month = paths.archive_month_of(item.name)
                if month is not None and month[0] * paths.MONTHS_IN_YEAR + month[1] - 1 >= start:
                    wanted.add(paths.archive_month_relpath(*month))
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        raise _Stop(ERROR, Notice("archive.archive_unreadable", {"path": paths.ROLES["archive_dir"]})) from None
    out: dict[str, Optional[fsio.TextFile]] = {}
    for rel in sorted(wanted):
        try:
            out[rel] = _read(gate, rel)
        except _Stop:
            raise _Stop(ERROR, Notice("archive.archive_unreadable", {"path": rel})) from None
    return out


def _new_archive_text(month: tuple[int, int], blocks: list[str], current: Optional[str]) -> str:
    joined = "\n".join(blocks)
    if current is None:
        head = (f"---\n{W.VISIBILITY_FIELD}: {W.VISIBILITY_VALUE}\n---\n"
                f"# {W.ARCHIVE_TITLE} {month[0]:04d}-{month[1]:02d}\n")
        return head + "\n" + joined
    return current.rstrip("\n") + "\n\n" + joined if current.strip() else joined


def _new_ledger_text(groups: list[str], current: Optional[str]) -> str:
    joined = "\n".join(groups)
    if current is None or not current.strip():
        return f"# {W.DECISIONS_TITLE}\n\n" + joined
    return current.rstrip("\n") + "\n\n" + joined


def _vault_exists(gate: fsio.Gate) -> Callable[[str], bool]:
    def exists(rel: str) -> bool:
        try:
            return os.path.isfile(paths.from_vault_relpath(gate.root, rel))
        except ValueError:
            return False
    return exists


def _vault_reader(gate: fsio.Gate) -> Callable[[str], Optional[str]]:
    cache: dict[str, Optional[str]] = {}

    def read(rel: str) -> Optional[str]:
        if rel not in cache:
            try:
                cache[rel] = gate.read(rel).text if rel.lower().endswith(paths.ARCHIVE_FILE_SUFFIX) else None
            except (OSError, ValueError, fsio.Unreadable):
                cache[rel] = None
        return cache[rel]
    return read


def _carry(gate: fsio.Gate, moved_cards: Iterable[Entry], base: str, now: datetime.datetime
           ) -> tuple[str, list[CarriedLine], list[CarriedLine], list[Notice]]:
    """The topics file text ``base`` with the open lines of the moved recent
    cards added; the lines copied, the lines not copied (both oldest card
    first, as they stand in the file), the notices."""
    since = now - datetime.timedelta(days=settings.default("carried_card_days"))
    # newest card first: when room runs out, the lines of the oldest cards stay out
    recent = sorted((e for e in moved_cards if e.order[0] >= since), key=lambda e: e.order, reverse=True)
    found = [(rank, e.heading[len("## "):].strip(), kind, text)
             for rank, e in enumerate(recent) for kind, text in open_lines(e.text)]
    if not found:
        return base, [], [], []
    rel = paths.ROLES[TOPICS]
    notices: list[Notice] = []
    out: list[tuple[int, int, CarriedLine]] = []  # (card rank, position, line), copied or not

    originals = [text for _r, _c, _k, text in found]

    def guard(names: Iterable[int]) -> secretscan.Guarded:
        return secretscan.guard(gate.root, [(str(i), originals[i]) for i in names], cwd=gate.root, path=rel,
                                workspace=gate.workspace)

    names = list(range(len(found)))
    guarded = guard(names)
    if guarded.refused:  # a full session key: that line is never written, not even in the result
        keyed = {place.field for place in guarded.places}
        for i in names:
            if str(i) in keyed:
                _rank, source, _kind, _text = found[i]
                notices.append(Notice("archive.carried_session_key", {"card": source, "path": rel}))
        names = [i for i in names if str(i) not in keyed]
        guarded = guard(names)
    texts = dict(zip(names, guarded.texts))

    present = {line.key for line in topics.carried(base)}
    for topic in topics.parse(base).open_topics:
        present |= {topics.carried_key(t) for t in (topic.next_step, topic.question and topic.question.text) if t}
    limit = settings.default("open_topics_cap") * settings.default("carried_stop_ratio")
    current, stopped = base, False
    for i in names:
        rank, source, kind, _text = found[i]
        line = CarriedLine(source, kind, texts[i])
        key = topics.carried_key(line.text)
        if key in present:
            continue
        present.add(key)
        if mdfile.parse(line.text).sections:  # a heading line would break the topics file's sections
            out.append((rank, i, replace(line, reason=NOT_COPIED_HEADING)))
            notices.append(Notice("archive.carried_heading", {"card": source, "path": rel}))
            continue
        if not stopped:
            trial = topics.add_carried(current, [topics.Carried(kind, source, line.text)])
            stopped = len(trial) > limit
            if not stopped:
                current = trial
        out.append((rank, i, replace(line, reason=NOT_COPIED_NEAR_CAP) if stopped else line))
    out.sort(key=lambda item: (-item[0], item[1]))
    copied = [line for _r, _i, line in out if not line.reason]
    not_copied = [line for _r, _i, line in out if line.reason]
    # the secret notices speak of what is written only
    written = [i for _r, i, line in out if not line.reason]
    notices[:0] = guard(written).notices if written else tuple(
        n for n in guarded.notices if n.key != "secretscan.masked")
    stopped_count = sum(1 for line in not_copied if line.reason == NOT_COPIED_NEAR_CAP)
    if stopped_count:
        notices.append(Notice("archive.carried_stopped", {"path": rel, "count": stopped_count}))
    text = topics.add_carried(base, [topics.Carried(c.kind, c.card, c.text) for c in copied])
    return text, copied, not_copied, notices


def _attempt(gate: fsio.Gate, open_prefixes: frozenset[str], now: datetime.datetime, preview: bool) -> Result:
    live = {role: _read(gate, paths.ROLES[role]) for role in SOURCES}
    reports: dict[str, SourceReport] = {}
    plans: dict[str, tuple[list[Entry], dict[str, int], Callable[[str], int]]] = {}
    for role in SOURCES:
        current = live[role]
        if current is None:
            continue
        rel, cap = paths.ROLES[role], _cap(role)
        measure = _measure(role, open_prefixes, now)
        size = measure(current.text)
        reports[role] = SourceReport(rel, size, cap, size)
        # Every file is looked at, over its cap or not: a record already in the
        # archive (a cut run) leaves the live file whatever its size.
        if role == CARDS:
            entries, kept = _card_entries(current.text, open_prefixes, now)
        else:
            entries, kept = _topic_entries(current.text, now)
        if entries or size > cap:
            plans[role] = (entries, kept, measure)
    if not plans:
        return Result(UNCHANGED, preview=preview, sources=tuple(reports.values()))

    months = {e.month for entries, _k, _m in plans.values() for e in entries}
    archives = _archive_files(gate, months, now)
    archive_texts = {rel: (f.text if f is not None else None) for rel, f in archives.items()}
    needs_ledger = any(e.decisions for e in plans.get(CARDS, ([], {}, len))[0])
    ledger_rel = paths.ROLES["decisions"]
    ledger = _read(gate, ledger_rel) if needs_ledger else None

    def archived(entry: Entry) -> Optional[int]:
        found = [c for c in (_archived_copies(text, entry) for text in archive_texts.values() if text is not None)
                 if c is not None]
        return max(found) if found else None

    notices: list[Notice] = []
    chosen: dict[str, list[Entry]] = {}
    new_live: dict[str, str] = {}
    for role, (entries, kept, measure) in plans.items():
        text, cap = live[role].text, _cap(role)
        target = cap * settings.default("prewarn_ratio")
        # Byte-identical records: one copy (the uppermost) may move, the others
        # stay (product owner, 2026-12-09). An entry already in the archive
        # leaves the live file only while the live file holds more copies than
        # the archived mark says stayed behind (copies - 1): the part of a cut
        # run (this one's or an earlier one's) still to do, never a kept copy.
        groups: dict[str, list[Entry]] = {}
        for entry in sorted(entries, key=lambda e: e.start):
            groups.setdefault(entry.text, []).append(entry)
        firsts = [replace(same[0], copies=len(same)) for same in groups.values()]
        done_before = {e.text: archived(e) for e in firsts}
        picked = [e for e in firsts if done_before[e.text] is not None
                  and len(groups[e.text]) > done_before[e.text] - 1]
        candidates = sorted((e for e in firsts if done_before[e.text] is None), key=lambda e: e.order)
        current = _remove(text, picked)
        over = measure(text) > cap
        for entry in candidates if over else ():
            if measure(current) < target:
                break
            picked.append(entry)
            current = _remove(text, picked)
        chosen[role], new_live[role] = picked, current
        after = measure(current)
        picked_sorted = sorted(picked, key=lambda e: e.order)
        moves = tuple(Move(e.heading, e.date, e.target, done_before[e.text] is not None) for e in picked_sorted)
        for entry in picked_sorted:
            if len(groups[entry.text]) > 1:
                notices.append(Notice("archive.duplicate_kept", {
                    "path": paths.ROLES[role], "heading": entry.heading, "count": len(groups[entry.text]) - 1}))
        reports[role] = replace(reports[role], size_after=after, moved=moves, kept=kept)
        rel = paths.ROLES[role]
        if not over:
            continue
        if not picked:
            notices.append(Notice("archive.only_open_content", {"path": rel, "size": after, "cap": cap}))
        elif after > cap:
            notices.append(Notice("archive.still_over_cap", {"path": rel, "size": after, "cap": cap}))
        if kept[KEPT_UNDATED]:
            notices.append(Notice("archive.undated_kept", {"path": rel, "count": kept[KEPT_UNDATED]}))
        carried_count = len(topics.carried(current)) if role == TOPICS and (not picked or after > cap) else 0
        if carried_count:  # the carried lines are no open work: they can go once done
            notices.append(Notice("archive.carried_kept", {"path": rel, "count": carried_count}))

    # open lines of the moved cards: copied into the topics file
    topics_now = live.get(TOPICS)
    topics_base = new_live[TOPICS] if TOPICS in new_live else (topics_now.text if topics_now is not None else "")
    topics_text, carried_lines, not_carried, carry_notices = _carry(gate, chosen.get(CARDS, []), topics_base, now)
    notices += carry_notices
    if carried_lines:
        new_live[TOPICS] = topics_text
        if TOPICS in reports:
            reports[TOPICS] = replace(reports[TOPICS], size_after=len(topics_text))

    # decision ledger: the moved cards' decision lines, with the card's date
    groups: list[str] = []
    ledger_text = ledger.text if ledger is not None else None
    for entry in sorted(chosen.get(CARDS, []), key=lambda e: e.order):
        group = entry.decisions
        if group and group not in groups and not (ledger_text is not None
                                                  and _present(ledger_text, group, next_mark=False)):
            groups.append(group)

    # archive files: entries not archived yet, once each
    appended: dict[str, list[str]] = {}
    seen: set[str] = set()
    for role in SOURCES:
        for entry in sorted(chosen.get(role, []), key=lambda e: e.order):
            if entry.text in seen or archived(entry) is not None:
                continue
            seen.add(entry.text)
            appended.setdefault(entry.target, []).append(entry.block)

    writes: list[tuple[str, str, Optional[fsio.TextFile]]] = []  # (rel, new text, current)
    if groups:
        writes.append((ledger_rel, _new_ledger_text(groups, ledger_text), ledger))
    after_texts: dict[str, Optional[str]] = dict(archive_texts)
    for rel in sorted(appended):
        month = paths.archive_month_of(posixpath.basename(rel))
        new_text = _new_archive_text(month, appended[rel], archive_texts.get(rel))
        after_texts[rel] = new_text
        writes.append((rel, new_text, archives.get(rel)))
    before_texts: dict[str, Optional[str]] = dict(archive_texts)
    # the topics file before the card file: the cards' open lines are copied
    # before the cards leave (a cut run is completed by the next one)
    for role in (TOPICS, CARDS):
        if chosen.get(role) or (role == TOPICS and carried_lines):
            rel = paths.ROLES[role]
            current_file = live.get(role)
            before_texts[rel] = current_file.text if current_file is not None else None
            after_texts[rel] = new_live[role]
            writes.append((rel, new_live[role], current_file))

    moved_by_source = {paths.ROLES[r]: v for r, v in chosen.items() if v}
    broken = _broken_links(moved_by_source, before_texts, after_texts, _vault_exists(gate), _vault_reader(gate))
    notices += [Notice("archive.link_broken", {"path": b.path, "link": b.link, "line": b.line}) for b in broken]

    base = Result(UNCHANGED, preview=preview, notices=tuple(notices), sources=tuple(reports.values()),
                  decisions_added=len(groups), broken_links=broken, carried=tuple(carried_lines),
                  not_carried=tuple(not_carried))
    if not writes:
        return base
    if preview:
        return replace(base, status=WRITTEN, paths=tuple(rel for rel, _t, _c in writes))
    written: list[str] = []
    extra: list[Notice] = []
    for rel, new_text, current in writes:
        if current is None:
            result = gate.create(rel, new_text)
        else:
            result = gate.write(rel, new_text, expected=current.fingerprint)
        extra += result.notices
        if not result.ok:
            return replace(base, status=result.status, paths=tuple(written), notice=result.notice,
                           notices=base.notices + tuple(extra))
        if result.status == WRITTEN:
            written.append(rel)
    return replace(base, status=WRITTEN if written else UNCHANGED, paths=tuple(written),
                   notices=base.notices + tuple(extra))


def collect(gate: fsio.Gate, *, open_prefixes: Iterable[str] = (), now: Optional[datetime.datetime] = None,
            preview: bool = False) -> Result:
    """Archive what is over its cap (see the module text).

    ``open_prefixes``: card prefixes of the open sessions
    (``session.open_prefixes``; the caller adds its own session). ``now``:
    an aware time (default: now). Under the vault lock the files are read and
    written; a file changed under the lock by a writer that does not lock is
    read again (``card_write_attempts``). ``preview`` takes no lock and
    writes nothing: the result lists what would move."""
    moment = card.aware(now)
    prefixes = frozenset(open_prefixes)
    try:
        if preview:
            return _attempt(gate, prefixes, moment, True)
        result = Result(ERROR)
        for _ in range(settings.default("card_write_attempts")):
            with gate.locked() as recovered:
                result = _attempt(gate, prefixes, moment, False)
            settled = tuple(r.notice for r in recovered if r.notice is not None)
            if settled:
                result = replace(result, notices=settled + result.notices)
            if not (result.status == CONFLICT and result.notice is not None and result.notice.key in _RETRY_KEYS):
                break
        return result
    except _Stop as stop:
        return Result(stop.status, notice=stop.notice, preview=preview)
    except fsio.Busy:
        return Result(CONFLICT, notice=Notice("fsio.busy", {"path": paths.ROLES["memory_dir"]}), preview=preview)
    except OSError:
        return Result(ERROR, notice=Notice("fsio.lock_failed", {"path": paths.ROLES["memory_dir"]}),
                      preview=preview)


__all__ = [
    "CARDS", "CONFLICT", "ERROR", "KEPT_FUTURE", "KEPT_NEWEST", "KEPT_OPEN", "KEPT_UNDATED", "SOURCES",
    "NOT_COPIED_HEADING", "NOT_COPIED_NEAR_CAP", "UNCHANGED", "WRITTEN", "BrokenLink", "CarriedLine",
    "Entry", "Move", "Result", "SourceReport", "collect", "decision_lines", "open_lines",
]
