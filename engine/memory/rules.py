"""Rule items: ``Memoria/Regole.md`` and ``Memoria/Regole-Dettaglio.md``
(``memory.rules``, layer 2).

Uses ``fsio``, ``mdfile``, ``secretscan`` (layer 1) and layer 0. There is no
command: the agent writes rules through a later path;
this module gives the data form and the operations. The message context reads with
:func:`read`, :func:`measure` and :func:`select`; health with
:func:`check`.

Files (words in ``engine.lang.rule_words``)::

    # Regole                                  (Regole.md)

    - **Conferma prima del push** · 2026-12-09 · fissata
      - Regola: non fare push senza chiedere.
      - Condizione: il ramo è condiviso.
      - Eccezione: rami personali di prova.
      - Perché: un push sbagliato ha rotto il lavoro di altri.

    - Regole del progetto api: ~/Progetti/api/REGOLE.md

    # Regole · dettaglio                      (Regole-Dettaglio.md)

    - **Conferma prima del push**
      - Parole dell'utente: «Non fare mai push senza chiedermelo.»
      - Episodio: 2026-12-08, push su main senza conferma.
      - Motivazione: long text; more lines are indented
        by four spaces.

* An item starts at a line, at the left margin, whose text begins with a
  bold name (after an optional list bullet or heading marker). It runs to
  the next item, project pointer, Markdown heading or the end of the file.
  The bold name is the key that pairs the two files: compared folded
  (case, accents, apostrophes, Unicode form) with white space collapsed.
* Reading is lenient (hand-written files); writing only changes the bytes
  of the items a request names. Nothing here rewrites or removes a rule on
  its own: every write is an explicit operation.
* A merge or a shortening never drops a condition or an exception: a merge
  request that would is refused, a shortening cannot remove one.
* An operation writes both files under one lock. Each file's change is
  computed from that file alone, so a run cut between the two writes is
  completed by running the same request again; meanwhile :func:`check`
  shows the name as unmatched.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, NamedTuple, Optional

from engine import fsio, lang, mdfile, paths, secretscan, settings
from engine.lang import rule_words as W
from engine.settings import Notice

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

# Roles (paths.ROLES) of the two files.
RULES = "rules"
DETAIL = "rules_detail"
ROLES = (RULES, DETAIL)

# Field names (request names too).
RULE = "rule"
CONDITION = "condition"
EXCEPTION = "exception"
REASON = "reason"
DATE = "date"
SAID = "said"
EVENT = "event"
RATIONALE = "rationale"
LOOSE = ""  # lines under a name before any field line

# Operations of :func:`apply`.
ADD = "add"
UPDATE = "update"
SHORTEN = "shorten"
MERGE = "merge"
DELETE = "delete"
SET_POINTER = "set_pointer"
REMOVE_POINTER = "remove_pointer"

# Hygiene levels of :class:`Size`.
SIZE_OK = "ok"
SIZE_NEAR = "near"
SIZE_OVER = "over"

_LABELS: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    RULES: {RULE: W.FIELD_RULE, CONDITION: W.FIELD_CONDITION, EXCEPTION: W.FIELD_EXCEPTION,
            REASON: W.FIELD_REASON, DATE: W.FIELD_DATE},
    DETAIL: {SAID: W.FIELD_SAID, EVENT: W.FIELD_EVENT, RATIONALE: W.FIELD_RATIONALE},
}
_FIELD_OF = {role: {lang.fold(s): name for name, spellings in labels.items() for s in spellings}
             for role, labels in _LABELS.items()}
REQUIRED: Mapping[str, tuple[str, ...]] = {RULES: (RULE, REASON), DETAIL: (SAID, EVENT, RATIONALE)}
_SINGLE = {RULES: (RULE, REASON, DATE), DETAIL: (SAID, EVENT, RATIONALE)}
_PINNED = frozenset(lang.fold(word) for word in W.PINNED)

_BULLET = r"(?:[-*+]|\d{1,9}[.)])"
_HEAD = re.compile(rf"(?P<lead>(?:{_BULLET}[ \t]+|#{{1,6}}[ \t]+)?)\*\*(?P<name>[^*\n]+?)\*\*(?P<rest>.*)")
_FIELD = re.compile(rf"(?P<lead>[ \t]*(?:{_BULLET}[ \t]+)?)(?P<label>[^:\n]+?)[ \t]*:(?P<value>.*)")
_POINTER_LEAD = re.compile(rf"(?:{_BULLET}[ \t]+)?")
_HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_WORD = re.compile(r"\w+")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_LIST_PUNCTUATION = re.compile(r"(?<!\w)[,;]+(?!\w)|^[ \t]*[(\[]|[)\]][ \t]*$")
_BULLET_LINE = re.compile(rf"[ \t]*{_BULLET}[ \t]+")
_BLANK_SPLIT = re.compile(r"(\n[ \t]*\n)")
_HEAD_TRIM = " \t·-–—,;|()[]:"
_FIELD_INDENT_MAX = 3  # boundaries: number-ok (deeper lines continue a value)
_CONTINUATION = "    "  # indent of a value's further lines


# ---------------------------------------------------------------------------
# model
# ---------------------------------------------------------------------------
def name_key(name: str) -> str:
    """The pairing key of a rule name: folded (case, accents,
    apostrophe spellings, Unicode form), white space collapsed, surrounding
    emphasis and a trailing colon or full stop dropped."""
    key = " ".join(lang.fold(name).split()).strip("*_ ")
    return key.rstrip(":.").strip()


def _norm(text: str) -> str:
    """Comparison form of a field value (folded, white space collapsed)."""
    return " ".join(lang.fold(text).split())


@dataclass(frozen=True)
class Field:
    """A field line and its further lines. ``[start, end)`` covers them in
    the file text; ``value`` is the text after the label with the further
    lines' indentation removed."""

    name: str
    label: str
    value: str
    start: int
    end: int
    line: int


@dataclass(frozen=True)
class Entry:
    """One item of either file. ``[start, end)`` runs from the name line to
    the end of the item's last non-blank line; ``head_end`` ends the name
    line. ``fields`` tile ``[head_end, end)``."""

    role: str
    name: str
    lead: str
    dates: tuple[datetime.date, ...]  # every day the rule was set or changed, sorted, no repeats
    pinned: bool
    head_extra: str
    fields: tuple[Field, ...]
    start: int
    head_end: int
    end: int
    line: int
    unclear: tuple[int, ...] = ()  # lines holding a known label that is not a field line

    @property
    def key(self) -> str:
        return name_key(self.name)

    @property
    def date(self) -> Optional[datetime.date]:
        """The last day the rule was set or changed."""
        return self.dates[-1] if self.dates else None

    def values(self, name: str) -> tuple[str, ...]:
        return tuple(f.value for f in self.fields if f.name == name and f.value.strip())

    def first(self, name: str) -> Optional[str]:
        found = self.values(name)
        return found[0] if found else None

    @property
    def rule(self) -> Optional[str]:
        return self.first(RULE)

    @property
    def reason(self) -> Optional[str]:
        return self.first(REASON)

    @property
    def conditions(self) -> tuple[str, ...]:
        return self.values(CONDITION)

    @property
    def exceptions(self) -> tuple[str, ...]:
        return self.values(EXCEPTION)

    @property
    def said(self) -> Optional[str]:
        return self.first(SAID)

    @property
    def event(self) -> Optional[str]:
        return self.first(EVENT)

    @property
    def rationale(self) -> Optional[str]:
        return self.first(RATIONALE)

    @property
    def missing(self) -> tuple[str, ...]:
        """Required fields the item lacks (the date too, in ``Regole.md``)."""
        out = tuple(name for name in REQUIRED[self.role] if not self.first(name))
        if self.role == RULES and self.date is None:
            out += (DATE,)
        return out

    @property
    def repeated(self) -> tuple[str, ...]:
        """Single fields written more than once (the first one counts)."""
        return tuple(name for name in _SINGLE[self.role] if len(self.values(name)) > 1)


@dataclass(frozen=True)
class Pointer:
    """A project rules pointer line of ``Regole.md``."""

    project: str
    target: str
    start: int
    end: int
    line: int

    @property
    def key(self) -> str:
        return name_key(self.project)


@dataclass(frozen=True)
class RuleFile:
    """One parsed rule file (normalised text)."""

    role: str
    text: str
    entries: tuple[Entry, ...]
    pointers: tuple[Pointer, ...] = ()
    exists: bool = True
    path: str = ""  # a topic folder's file (conoscenze/<argomento>/Regole.md); empty: the role's file

    @property
    def relpath(self) -> str:
        return self.path or paths.ROLES[self.role]

    def find(self, name: str) -> tuple[Entry, ...]:
        key = name_key(name)
        return tuple(e for e in self.entries if e.key == key)

    def pointers_for(self, project: str) -> tuple[Pointer, ...]:
        key = name_key(project)
        return tuple(p for p in self.pointers if p.key == key)

    def entry_text(self, entry: Entry) -> str:
        return self.text[entry.start:entry.end]


@dataclass(frozen=True)
class Rules:
    """Both files of a vault."""

    rules: RuleFile
    detail: RuleFile

    def of(self, role: str) -> RuleFile:
        return self.rules if role == RULES else self.detail


@dataclass(frozen=True)
class Size:
    """``Regole.md`` against its cap, and the pinned rules against their
    share of the rules allowance."""

    chars: int
    cap: int
    ratio: float
    level: str
    rules: int
    pinned: int
    pinned_chars: int
    pinned_limit: int

    @property
    def pinned_over(self) -> bool:
        return self.pinned_chars > self.pinned_limit


@dataclass(frozen=True)
class Selection:
    """What of ``Regole.md`` fits a budget: whole items only,
    pinned ones first; then file order, reasons dropping before items."""

    text: str
    complete: bool
    rules_total: int
    rules_shown: int
    pinned_total: int
    pinned_shown: int
    reasons_dropped: int

    @property
    def skipped(self) -> int:
        return self.rules_total - self.rules_shown


@dataclass(frozen=True)
class Check:
    """Health data of the two files (unmatched names)."""

    only_rules: tuple[str, ...]  # names in Regole.md without a detail entry
    only_detail: tuple[str, ...]  # detail entries without a rule
    duplicates: tuple[tuple[str, str], ...]  # (in-vault path, name) written twice in one file
    incomplete: tuple[tuple[str, str, tuple[str, ...]], ...]  # (path, name, missing fields)
    pointer_duplicates: tuple[str, ...]  # projects with more than one pointer
    size: Size
    unclear: tuple[tuple[str, str, int], ...] = ()  # (path, name, line): a label no write can place

    @property
    def matched(self) -> bool:
        return not self.only_rules and not self.only_detail

    def notices(self) -> tuple[Notice, ...]:
        rules_rel = paths.ROLES[RULES]
        out = list(_unmatched_notices(self.only_rules, self.only_detail))
        out += [Notice("rules.duplicate_name", {"name": name, "path": rel}) for rel, name in self.duplicates]
        out += [Notice("rules.fields_missing", {"name": name, "path": rel, "fields": field_labels(missing)})
                for rel, name, missing in self.incomplete]
        out += [Notice("rules.item_unclear", {"name": name, "path": rel, "line": line})
                for rel, name, line in self.unclear]
        out += [Notice("rules.pointer_duplicate", {"project": project, "path": rules_rel})
                for project in self.pointer_duplicates]
        out += _size_notices(self.size)
        return tuple(out)


@dataclass(frozen=True)
class Result:
    """Outcome of a rule operation.

    ``status``: written, unchanged, conflict or error (with ``preview``:
    what the call would do). ``paths``: in-vault paths written (or that would
    be). ``notice``: why, for conflict and error. ``notices``: informational.
    ``data``: ``name`` (or ``project``) of the item.
    """

    status: str
    paths: tuple[str, ...] = ()
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    secrets: tuple[secretscan.Place, ...] = ()
    preview: bool = False
    data: Mapping[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, UNCHANGED)


class _Stop(Exception):
    def __init__(self, status: str, notice: Notice, **data: Any):
        super().__init__(notice.key)
        self.status, self.notice, self.data = status, notice, data


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------
def _day(match: re.Match) -> Optional[datetime.date]:
    try:
        return datetime.date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def _dates(text: str) -> tuple[datetime.date, ...]:
    """Every readable ISO date in ``text``, sorted, no repeats."""
    return _date_list(d for d in (_day(m) for m in _ISO_DATE.finditer(text)) if d is not None)


def _date_list(days: Iterable[datetime.date]) -> tuple[datetime.date, ...]:
    return tuple(sorted(set(days)))


def _indent(line: str) -> int:
    width = 0
    for char in line:
        if char == " ":
            width += 1
        elif char == "\t":
            width += len(_CONTINUATION)
        else:
            break
    return width


def _head(line: str) -> Optional[re.Match]:
    """The name-line match of ``line`` (left margin, bold name), or None.
    A change mark in bold at the start (``- **cambiato 2026-12-09**: …``) is not a name."""
    match = _HEAD.fullmatch(line)
    if match is None or not name_key(match["name"]):
        return None
    bold = match.start("name") - len("**")
    if any(mark.mark_start == bold for mark in mdfile.change_marks(line)):
        return None
    return match


def _pointer(line: str) -> Optional[tuple[str, str]]:
    """(project, target) of a pointer line at the left margin, or None."""
    content = line[_POINTER_LEAD.match(line).end():]
    for label in W.POINTER_LABEL:
        if lang.fold(content[:len(label)]) != lang.fold(label) or content[len(label):len(label) + 1] not in (" ", "\t"):
            continue
        project, colon, target = content[len(label):].partition(":")
        if colon and project.strip() and target.strip():
            return project.strip(), target.strip()
    return None


def _head_parts(rest: str) -> tuple[tuple[datetime.date, ...], bool, str]:
    """(dates, pinned, what else the name line says). A date that cannot be
    read stays in what else the line says (it is written back as it was)."""
    days = []
    extra = rest
    for match in _ISO_DATE.finditer(rest):
        day = _day(match)
        if day is not None:
            days.append(day)
            extra = extra[:match.start()] + " " * len(match.group(0)) + extra[match.end():]
    pinned = False
    for symbol in W.PIN_SYMBOLS:
        if symbol in extra:
            pinned, extra = True, extra.replace(symbol, " ")
    for word in _WORD.finditer(extra):
        if lang.fold(word.group(0)) in _PINNED:
            pinned = True
            extra = extra[:word.start()] + " " * len(word.group(0)) + extra[word.end():]
            break
    if days:  # the commas, semicolons and brackets around a list of dates
        extra = _LIST_PUNCTUATION.sub(" ", extra)
    extra = " ".join(extra.split()).strip(_HEAD_TRIM)
    return _date_list(days), pinned, extra


def _bulleted(line: str) -> bool:
    return _BULLET_LINE.match(line) is not None


def _field_line(role: str, line: str) -> Optional[tuple[str, str, str]]:
    """(field name, label as written, value) of a field line, or None. A
    list item with a known label is a field at any depth (tab, nested list:
    Obsidian writes both); without a bullet only up to three spaces deep
    (deeper lines continue a value)."""
    if _indent(line) > _FIELD_INDENT_MAX and not _bulleted(line):
        return None
    match = _FIELD.fullmatch(line)
    if match is None:
        return None
    raw = match["label"]
    label = raw.strip("*_ \t")
    name = _FIELD_OF[role].get(lang.fold(label))
    if name is None:
        return None
    value = match["value"]
    if raw.lstrip().startswith("**") and "**" not in raw.lstrip()[2:] and value.lstrip().startswith("**"):
        value = value.lstrip()[2:]  # "**Regola:** text"
    return name, label, value.strip()


def _looks_like_label(line: str) -> bool:
    """A line whose text starts with a known label and a colon (any file)."""
    match = _FIELD.fullmatch(line.strip())
    if match is None:
        return False
    label = lang.fold(match["label"].strip("*_ \t"))
    return any(label in names for names in _FIELD_OF.values())


def _value(first: str, more: list[str]) -> str:
    lines = [first] + [line[min(_indent(line), len(_CONTINUATION)):] if line[:1] != "\t" else line[1:]
                       for line in more]
    lines = [line.rstrip() for line in lines]
    while len(lines) > 1 and not lines[-1]:
        lines.pop()
    return "\n".join(lines).strip("\n")


@dataclass
class _Pending:
    """A field line being read and its further lines."""

    name: str
    label: str
    first: str
    start: int
    line: int
    more: list = field(default_factory=list)


class _Builder:
    def __init__(self, role: str, text: str, start: int, head_end: int, line: int, match: re.Match):
        self.role, self.text = role, text
        self.start, self.head_end, self.line = start, head_end, line
        self.match = match
        self.fields: list[_Pending] = []
        self.unclear: list[int] = []
        self.last_content = head_end  # end of the last non-blank line seen

    def add_line(self, line: str, start: int, end: int, number: int, *, fenced: bool) -> None:
        found = None if fenced else _field_line(self.role, line)
        if found is not None:
            self.fields.append(_Pending(found[0], found[1], found[2], start, number))
        elif not fenced and _bulleted(line):  # a list item of its own: kept as written, never a value
            self.fields.append(_Pending(LOOSE, "", line, start, number))
        elif not self.fields:
            if line.strip():
                self.fields.append(_Pending(LOOSE, "", line, start, number))
        else:
            if not fenced and _looks_like_label(line):  # cannot be placed safely: writes stop
                self.unclear.append(number)
            self.fields[-1].more.append(line)
        if line.strip():
            self.last_content = end

    def build(self) -> Entry:
        end = self.last_content
        fields = []
        for here, after in zip(self.fields, self.fields[1:] + [None]):
            stop = max(min(after.start if after else end, end), here.start)
            value = _value(here.first, here.more) if here.name else "\n".join([here.first] + here.more).strip("\n")
            fields.append(Field(here.name, here.label, value, here.start, stop, here.line))
        if fields and fields[0].start > self.head_end:  # blank lines right under the name
            fields[0] = replace(fields[0], start=self.head_end)
        dates, pinned, extra = _head_parts(self.match["rest"])
        entry = Entry(self.role, self.match["name"].strip(), self.match["lead"], dates, pinned, extra,
                      tuple(fields), self.start, self.head_end, end, self.line, tuple(self.unclear))
        if entry.role == RULES and not entry.dates and entry.first(DATE):
            entry = replace(entry, dates=_dates(entry.first(DATE) or ""))
        return entry


def parse(text: str, role: str = RULES) -> RuleFile:
    """Parse one rule file (normalised text: ``\\n``, no mark). ``role``:
    :data:`RULES` or :data:`DETAIL` (which field labels count)."""
    if role not in ROLES:
        raise ValueError(role)
    body = mdfile.parse(text).body_start if text else 0
    entries: list[Entry] = []
    pointers: list[Pointer] = []
    current: Optional[_Builder] = None
    fence = ""
    offset = 0
    blank_before = False
    for number, raw in enumerate(text.split("\n"), 1):
        start, offset = offset, offset + len(raw) + 1
        end = min(offset, len(text))
        if start < body or (start >= len(text) and not raw):
            continue
        after_blank, blank_before = blank_before, not raw.strip()
        if fence:
            if raw.strip().startswith(fence) and not raw.strip().strip(fence[0]):
                fence = ""
            if current is not None:
                current.add_line(raw, start, end, number, fenced=True)
            continue
        if current is not None and after_blank and raw.strip() and not raw[:1].isspace() \
                and _field_line(role, raw) is None and _head(raw) is None:
            entries.append(current.build())  # free text on the left margin after a blank line
            current = None
        opening = _FENCE.match(raw)
        if opening:
            fence = opening.group(1)
            if current is not None:
                current.add_line(raw, start, end, number, fenced=True)
            continue
        head = _head(raw)
        if head is not None and current is not None and _field_line(role, raw) is not None:
            head = None  # "- **Condizioni:** text" under a name is a field line
        pointer = _pointer(raw) if head is None and not raw[:1].isspace() else None
        if head is not None or pointer is not None or _HEADING.match(raw):
            if current is not None:
                entries.append(current.build())
                current = None
        if head is not None:
            current = _Builder(role, text, start, end, number, head)
        elif pointer is not None:
            pointers.append(Pointer(pointer[0], pointer[1], start, end, number))
        elif current is not None:
            current.add_line(raw, start, end, number, fenced=False)
    if current is not None:
        entries.append(current.build())
    return RuleFile(role, text, tuple(entries), tuple(pointers))


def _read_file(gate: fsio.Gate, role: str) -> tuple[RuleFile, Optional[fsio.TextFile]]:
    try:
        current = gate.read(paths.ROLES[role])
    except FileNotFoundError:
        return RuleFile(role, "", (), (), exists=False), None
    return parse(current.text, role), current


def read(gate: fsio.Gate) -> Rules:
    """Both rule files of the vault (no lock). A missing file is empty with
    ``exists`` False; an unreadable one raises :class:`fsio.Unreadable`."""
    return Rules(_read_file(gate, RULES)[0], _read_file(gate, DETAIL)[0])


# ---------------------------------------------------------------------------
# pairing, size, selection, health data
# ---------------------------------------------------------------------------
def pairing(rules: RuleFile, detail: RuleFile) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(names only in ``Regole.md``, names only in ``Regole-Dettaglio.md``),
    in file order, as written."""
    rule_keys = {e.key for e in rules.entries}
    detail_keys = {e.key for e in detail.entries}

    def unique(entries: Iterable[Entry], other: set[str]) -> tuple[str, ...]:
        seen: set[str] = set()
        out = []
        for entry in entries:
            if entry.key not in other and entry.key not in seen:
                seen.add(entry.key)
                out.append(entry.name)
        return tuple(out)

    return unique(rules.entries, detail_keys), unique(detail.entries, rule_keys)


def size_level(chars: int) -> str:
    """Hygiene level of a ``Regole.md`` of ``chars`` characters."""
    cap = settings.default("rules_cap")
    if chars > cap:
        return SIZE_OVER
    if chars >= cap * settings.default("prewarn_ratio"):
        return SIZE_NEAR
    return SIZE_OK


def measure(rules: RuleFile, allowance: Optional[int] = None) -> Size:
    """Size of ``Regole.md`` against its cap; pinned rules against
    ``pinned_rules_max_share`` of ``allowance`` (the rules share of the
    opening; default the cap)."""
    cap = settings.default("rules_cap")
    share = cap if allowance is None else allowance
    pinned = [e for e in rules.entries if e.pinned]
    pinned_chars = sum(len(rules.entry_text(e)) for e in pinned)
    chars = len(rules.text)
    return Size(chars, cap, chars / cap, size_level(chars), len(rules.entries), len(pinned), pinned_chars,
                int(share * settings.default("pinned_rules_max_share")))


def _size_notices(size: Size) -> tuple[Notice, ...]:
    out = []
    rel = paths.ROLES[RULES]
    if size.level != SIZE_OK:
        key = "rules.over_cap" if size.level == SIZE_OVER else "rules.near_cap"
        out.append(Notice(key, {"path": rel, "size": size.chars, "cap": size.cap}))
    if size.pinned_over:
        out.append(Notice("rules.pinned_over", {"path": rel, "size": size.pinned_chars, "limit": size.pinned_limit}))
    return tuple(out)


def _unmatched_notices(only_rules: tuple[str, ...], only_detail: tuple[str, ...]) -> tuple[Notice, ...]:
    out = []
    if only_rules:
        out.append(Notice("rules.only_in_rules", {"names": ", ".join(only_rules), "path": paths.ROLES[DETAIL]}))
    if only_detail:
        out.append(Notice("rules.only_in_detail", {"names": ", ".join(only_detail), "path": paths.ROLES[RULES]}))
    return tuple(out)


def check_files(rules: RuleFile, detail: RuleFile) -> Check:
    """Health data of two parsed files (see :func:`check`)."""
    only_rules, only_detail = pairing(rules, detail)
    duplicates = []
    incomplete = []
    unclear = []
    for doc in (rules, detail):
        seen: set[str] = set()
        for entry in doc.entries:
            if entry.key in seen:
                duplicates.append((doc.relpath, entry.name))
            seen.add(entry.key)
            if entry.missing:
                incomplete.append((doc.relpath, entry.name, entry.missing))
            if entry.unclear:
                unclear.append((doc.relpath, entry.name, entry.unclear[0]))
    projects = []
    for pointer in rules.pointers:
        if len(rules.pointers_for(pointer.project)) > 1 and pointer.key not in {name_key(p) for p in projects}:
            projects.append(pointer.project)
    return Check(only_rules, only_detail, tuple(duplicates), tuple(incomplete), tuple(projects), measure(rules),
                 tuple(unclear))


def check(gate: fsio.Gate) -> Check:
    """Health data: unmatched names, names written twice in a file,
    items missing required fields, duplicate project pointers, size.
    Reads only; raises :class:`fsio.Unreadable` as :func:`read`."""
    both = read(gate)
    return check_files(both.rules, both.detail)


def topic_pair(relpath: str) -> Optional[tuple[str, str, str]]:
    """(role, rules path, detail path) of a topic folder's rule file, else
    None (:func:`paths.topic_rule_files`)."""
    return paths.topic_rule_files(relpath)


def _read_topic_file(gate: fsio.Gate, rel: str, role: str) -> RuleFile:
    try:
        current = gate.read(rel)
    except FileNotFoundError:
        return RuleFile(role, "", (), (), exists=False, path=rel)
    return replace(parse(current.text, role), path=rel)


def _topic_edit_notices(gate: fsio.Gate, pair: tuple[str, str, str]) -> tuple[Notice, ...]:
    """:func:`edit_notices` for a topic folder's rule files: the same
    pairing and item warnings, with that folder's paths. No size warning
    here: the note length limit covers these files (``memory.notelimit``)."""
    role, rules_rel, detail_rel = pair
    try:
        topic_rules = _read_topic_file(gate, rules_rel, RULES)
        topic_detail = _read_topic_file(gate, detail_rel, DETAIL)
    except (fsio.Unreadable, OSError):
        return ()
    found = check_files(topic_rules, topic_detail)
    edited_rel, other_rel = (rules_rel, detail_rel) if role == RULES else (detail_rel, rules_rel)
    here, there = (found.only_rules, found.only_detail) if role == RULES else (found.only_detail, found.only_rules)
    out = []
    if here:
        out.append(Notice("rules.edit_add_other", {"edited": edited_rel, "other": other_rel,
                                                   "names": ", ".join(here)}))
    if there:
        out.append(Notice("rules.edit_remove_other", {"edited": edited_rel, "other": other_rel,
                                                      "names": ", ".join(there)}))
    out += [Notice("rules.duplicate_name", {"name": name, "path": rel}) for rel, name in found.duplicates]
    out += [Notice("rules.fields_missing", {"name": name, "path": rel, "fields": field_labels(missing)})
            for rel, name, missing in found.incomplete]
    out += [Notice("rules.item_unclear", {"name": name, "path": rel, "line": line})
            for rel, name, line in found.unclear]
    return tuple(out)


def retarget_pointers(gate: fsio.Gate, moves: Mapping[str, str]) -> tuple[str, ...]:
    """Point the project pointers of ``Regole.md`` whose target is a moved
    file (``moves``: old stored path -> new, compared case-folded) at its
    new path. Under the vault lock; returns the projects changed (empty
    when none, or when the file is missing or unreadable)."""
    folded = {paths.normalize_relpath(old).casefold(): new for old, new in moves.items()}
    rel = paths.ROLES[RULES]
    try:
        return _retarget_locked(gate, rel, folded)
    except (fsio.Busy, OSError):
        return ()


def _retarget_locked(gate: fsio.Gate, rel: str, folded: Mapping[str, str]) -> tuple[str, ...]:
    with gate.locked():
        try:
            current = gate.read(rel)
        except (FileNotFoundError, fsio.Unreadable, OSError):
            return ()
        doc = parse(current.text, RULES)
        text, changed = doc.text, []
        for pointer in reversed(doc.pointers):
            try:
                key = paths.normalize_relpath(pointer.target).casefold()
            except ValueError:
                continue
            segment = text[pointer.start:pointer.end]
            at = segment.find(pointer.target, segment.find(":") + 1)
            if key in folded and at >= 0:  # only the target changes; the label stays as written
                at += pointer.start
                text = text[:at] + folded[key] + text[at + len(pointer.target):]
                changed.append(pointer.project)
        if not changed or not gate.write(rel, text, expected=current.fingerprint).ok:
            return ()
    return tuple(reversed(changed))


def edit_notices(gate: fsio.Gate, relpath: str) -> tuple[Notice, ...]:
    """Warnings after a general edit of ``relpath`` (``note edit``/``note
    new``): when it is one of the rule files, what :func:`check` finds; else
    nothing. Never refuses and never writes (decision: warn, do not refuse).

    The agent writes the two files in the same turn (owner's rule text,
    2026-12-09), so right after one edit the other file may simply not be
    done yet. An unmatched name says what to do in the other file: a name
    only in the edited file was added here (add it there too); a name only
    in the other file is missing here, most often removed (remove it there
    too, or put it back here)."""
    edited = paths.normalize_relpath(relpath)
    roles = {paths.ROLES[role].casefold(): role for role in ROLES}
    role = roles.get(edited.casefold())
    if role is None:
        pair = topic_pair(edited)
        return _topic_edit_notices(gate, pair) if pair is not None else ()
    try:
        found = check(gate)
    except (fsio.Unreadable, OSError):
        return ()
    edited_rel, other_rel = paths.ROLES[role], paths.ROLES[DETAIL if role == RULES else RULES]
    here, there = (found.only_rules, found.only_detail) if role == RULES else (found.only_detail, found.only_rules)
    out = []
    if here:
        out.append(Notice("rules.edit_add_other", {"edited": edited_rel, "other": other_rel,
                                                   "names": ", ".join(here)}))
    if there:
        out.append(Notice("rules.edit_remove_other", {"edited": edited_rel, "other": other_rel,
                                                      "names": ", ".join(there)}))
    out += [n for n in found.notices() if n.key not in _UNMATCHED_KEYS]
    return tuple(out)


_UNMATCHED_KEYS = ("rules.only_in_rules", "rules.only_in_detail")


def _without_reason(doc: RuleFile, entry: Entry) -> str:
    parts = [doc.text[entry.start:entry.head_end]]
    parts += [doc.text[f.start:f.end] for f in entry.fields if f.name != REASON]
    return "".join(parts).rstrip("\n")


def select(rules: RuleFile, budget: int) -> Selection:
    """The part of ``Regole.md`` that fits ``budget`` characters, cut only
    at item boundaries. The whole text when it fits. Otherwise
    the items (rules, pointers, paragraphs of other text) in file order;
    pinned rules are chosen first and whole; then the rest in file order;
    when not everything fits, reasons of unpinned rules drop first (from the
    end), then whole items. Never cut from the end of the text."""
    entries = rules.entries
    pinned_total = sum(1 for e in entries if e.pinned)
    if len(rules.text) <= budget:
        return Selection(rules.text, True, len(entries), len(entries), pinned_total, pinned_total, 0)
    units = _units(rules)
    full = [u.text for u in units]
    short = [_without_reason(rules, u.item) if u.kind == RULES and not u.item.pinned and u.item.reason else None
             for u in units]
    cost = [len(t) + len("\n\n") for t in full]
    chosen: set[int] = set()
    room = budget
    for index in [i for i, u in enumerate(units) if u.pinned]:
        if cost[index] <= room:
            chosen.add(index)
            room -= cost[index]
    rest = [i for i in range(len(units)) if i not in chosen and not units[i].pinned]
    texts = list(full)
    need = sum(cost[i] for i in rest)
    dropped = 0
    for index in reversed(rest):  # reasons drop first, from the end
        if need <= room:
            break
        if short[index] is not None:
            need -= len(full[index]) - len(short[index])
            texts[index] = short[index]
            cost[index] = len(short[index]) + len("\n\n")
            dropped += 1
    for index in rest:
        if cost[index] <= room:
            chosen.add(index)
            room -= cost[index]
    for index in rest:  # reasons of rules that are not shown do not count as dropped
        if index not in chosen and texts[index] != full[index]:
            dropped -= 1
    out = []
    for index in sorted(chosen):
        if out:  # a blank line where the file has one before this item
            before = units[index - 1]
            gap = rules.text[before.start + len(before.text):units[index].start]
            out.append("\n\n" if _BLANK_LINE.search(gap) else "\n")
        out.append(texts[index])
    text = "".join(out) + ("\n" if out else "")
    shown = [units[i].item for i in chosen if units[i].kind == RULES]
    return Selection(text, len(chosen) == len(units) and dropped == 0, len(entries), len(shown),
                     pinned_total, sum(1 for e in shown if e.pinned), dropped)


class _Unit(NamedTuple):
    kind: str  # RULES, "pointer" or "text"
    start: int
    item: Any
    text: str

    @property
    def pinned(self) -> bool:
        return self.kind == RULES and self.item.pinned


def _units(rules: RuleFile) -> list[_Unit]:
    """(kind, start, item, text) tiles in file order: RULES items, pointers
    (``"pointer"``) and paragraphs of the other text (``"text"``)."""
    spans: list[tuple[int, int, str, Any]] = [(e.start, e.end, RULES, e) for e in rules.entries]
    spans += [(p.start, p.end, "pointer", p) for p in rules.pointers]
    spans.sort(key=lambda s: s[0])
    units: list[_Unit] = []
    position = 0

    def paragraphs(a: int, b: int) -> None:
        chunk = rules.text[a:b]
        offset = a
        for part in _BLANK_SPLIT.split(chunk):
            if part.strip() and not _BLANK_LINE.fullmatch(part):
                lead = len(part) - len(part.lstrip("\n"))
                units.append(_Unit("text", offset + lead, None, part.strip("\n")))
            offset += len(part)

    for start, end, kind, item in spans:
        paragraphs(position, start)
        units.append(_Unit(kind, start, item, rules.text[start:end].rstrip("\n")))
        position = end
    paragraphs(position, len(rules.text))
    return units


# ---------------------------------------------------------------------------
# rendering and splicing
# ---------------------------------------------------------------------------
def _label(name: str) -> str:
    for labels in _LABELS.values():
        if name in labels:
            return labels[name][0]
    raise KeyError(name)


def field_labels(names: Iterable[str]) -> str:
    """Field names as the user sees them in the file (the labels the system
    writes), joined: never the internal names."""
    return ", ".join(_label(name) for name in names)


def _field_text(name: str, value: str, lead: str = "  - ", label: Optional[str] = None) -> str:
    lines = value.split("\n")
    out = f"{lead}{label or _label(name)}: {lines[0]}".rstrip() + "\n"
    out += "".join((_CONTINUATION + line if line.strip() else "") + "\n" for line in lines[1:])
    return out


def _head_text(name: str, lead: str = "- ", dates: Iterable[datetime.date] = (),
               pinned: bool = False, extra: str = "") -> str:
    parts = [W.DATE_SEPARATOR.join(d.isoformat() for d in dates), W.PINNED[0] if pinned else "", extra]
    return f"{lead}**{name}**" + "".join(W.SEPARATOR + p for p in parts if p) + "\n"


def render_rule(name: str, dates: Iterable[datetime.date], rule: str, reason: str, conditions: Iterable[str] = (),
                exceptions: Iterable[str] = (), pinned: bool = False) -> str:
    """An item of ``Regole.md`` as the system writes it (ends with ``\\n``).
    ``dates``: every day the rule was set or changed (written sorted)."""
    out = _head_text(name, dates=_date_list(dates), pinned=pinned) + _field_text(RULE, rule)
    out += "".join(_field_text(CONDITION, c) for c in conditions)
    out += "".join(_field_text(EXCEPTION, e) for e in exceptions)
    return out + _field_text(REASON, reason)


def render_detail(name: str, said: str, event: str, rationale: str) -> str:
    """An item of ``Regole-Dettaglio.md`` as the system writes it."""
    return _head_text(name) + _field_text(SAID, said) + _field_text(EVENT, event) + \
        _field_text(RATIONALE, rationale)


def render_pointer(project: str, target: str) -> str:
    return f"- {W.POINTER_LABEL[0]} {project}: {target}\n"


def _template(role: str) -> str:
    return f"# {W.RULES_TITLE if role == RULES else W.DETAIL_TITLE}\n"


def _append(text: str, role: str, block: str) -> str:
    """``block`` at the end, one blank line before it (a new file gets its
    title first)."""
    if not text.strip():
        text = _template(role)
    if not text.endswith("\n"):
        text += "\n"
    if not text.endswith("\n\n"):
        text += "\n"
    return text + block


def _cut(text: str, start: int, end: int) -> str:
    """``text`` without ``[start, end)`` and the blank lines after it (or,
    when nothing follows, the blank lines before it)."""
    after = end
    while True:
        nxt = text.find("\n", after)
        line = text[after:] if nxt < 0 else text[after:nxt + 1]
        if line and not line.strip():
            after += len(line)
        else:
            break
    if after >= len(text):
        before = start
        while before > 0:
            prev = text.rfind("\n", 0, before - 1)
            line = text[prev + 1:before]
            if line.strip():
                break
            before = prev + 1
        return text[:before] + text[after:] if before > 0 else text[after:]
    return text[:start] + text[after:]


def _block_of(doc: RuleFile, entry: Entry) -> str:
    """The item's text as :func:`_edit_entry` returns it (ends with a line break)."""
    old = doc.entry_text(entry)
    return old if old.endswith("\n") else old + "\n"


def _splice(text: str, start: int, end: int, block: str) -> str:
    """Replace ``[start, end)`` (an item without its trailing blank lines)
    with ``block``; the line break that ended the item stays."""
    if end <= len(text) and text[start:end].endswith("\n"):
        return text[:start] + block + text[end:]
    return text[:start] + block.rstrip("\n") + text[end:]


def _edit_entry(doc: RuleFile, entry: Entry, *, name: Optional[str] = None, day: Optional[datetime.date] = None,
                pinned: Optional[bool] = None, set_fields: Mapping[str, str] = {},
                remove: Mapping[str, Iterable[str]] = {}, add: Mapping[str, Iterable[str]] = {}) -> str:
    """The item's new block: only what is asked changes; other lines, labels
    as written and continuation lines stay byte for byte."""
    head = doc.text[entry.start:entry.head_end]
    if not head.endswith("\n"):
        head += "\n"
    new_name = name if name is not None else entry.name
    new_pinned = entry.pinned if pinned is None else pinned
    new_dates = _date_list(entry.dates + ((day,) if day is not None else ()))
    if new_name != entry.name or new_pinned != entry.pinned or new_dates != entry.dates:
        head = _head_text(new_name, entry.lead or "", new_dates, new_pinned, entry.head_extra)
    pieces: list[tuple[Optional[Field], str]] = []
    for f in entry.fields:
        piece = doc.text[f.start:f.end]
        pieces.append((f, piece if piece.endswith("\n") else piece + "\n"))
    gone = {kind: {_norm(t) for t in texts} for kind, texts in remove.items()}
    kept: list[tuple[Optional[Field], str]] = []
    done: set[str] = set()
    for f, piece in pieces:
        if f is not None and f.name in gone and _norm(f.value) in gone[f.name]:
            continue
        if f is not None and f.name in set_fields:
            if f.name in done:  # a repeated single field: the first one carries the value
                continue
            done.add(f.name)
            if f.value == set_fields[f.name]:  # same text: the line stays as written
                kept.append((f, piece))
                continue
            first_line = doc.text[f.start:f.end].lstrip("\n").split("\n", 1)[0]
            match = _FIELD.fullmatch(first_line)
            lead = match["lead"] if match and match["lead"] else "  - "
            piece = _field_text(f.name, set_fields[f.name], lead, f.label or None)
        kept.append((f, piece))
    for name_of, value in set_fields.items():
        if name_of not in done:
            kept = _insert_field(kept, name_of, _field_text(name_of, value))
    for name_of, values in add.items():
        have = {_norm(f.value) for f, _p in kept if f is not None and f.name == name_of}
        for value in values:
            if _norm(value) not in have:
                have.add(_norm(value))
                kept = _insert_field(kept, name_of, _field_text(name_of, value))
    block = head + "".join(piece for _f, piece in kept)
    return block


# Where a new field line goes: after the last field of the same kind, else
# after the last field that comes before it in the written order.
_ORDER = {RULES: (LOOSE, DATE, RULE, CONDITION, EXCEPTION, REASON), DETAIL: (LOOSE, SAID, EVENT, RATIONALE)}


def _insert_field(pieces: list, name: str, text: str) -> list:
    order = _ORDER[RULES] if name in _ORDER[RULES] else _ORDER[DETAIL]
    rank = order.index(name)
    at = 0
    for index, (f, _piece) in enumerate(pieces):
        if f is not None and f.name and f.name in order and order.index(f.name) <= rank:
            at = index + 1
    return pieces[:at] + [(None, text)] + pieces[at:]


# ---------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------
def _invalid(name: str) -> _Stop:
    return _Stop(ERROR, Notice("rules.request_invalid", {"field": name}))


def _check_fields(data: Any, allowed: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise _invalid("request")
    for name in data:
        if name not in allowed:
            raise _Stop(ERROR, Notice("rules.request_unknown_field", {"field": str(name)}))
    return data


def _text(data: Mapping[str, Any], name: str, *, required: bool, one_line: bool = True,
          where: Optional[str] = None) -> Optional[str]:
    shown = where or name
    if name not in data or data[name] is None:
        if required:
            raise _invalid(shown)
        return None
    value = data[name]
    if not isinstance(value, str) or not value.strip():
        raise _invalid(shown)
    problem = fsio.text_problem(value, paths.ROLES[RULES])
    if problem is not None:
        raise _Stop(ERROR, problem)
    value = fsio.normalize_text(value)
    if one_line and "\n" in value.strip():
        raise _Stop(ERROR, Notice("rules.one_line", {"field": shown}))
    if any(_bulleted(line) or _looks_like_label(line) for line in value.strip("\n").split("\n")[1:]):
        raise _invalid(shown)  # a further line would read back as a field or a list item of its own
    return value.strip() if one_line else value.strip("\n")


def _name(data: Mapping[str, Any], name: str, *, required: bool = True) -> Optional[str]:
    value = _text(data, name, required=required)
    if value is None:
        return None
    if "*" in value or _head("**" + value + "**") is None:  # bold name, not a change mark
        raise _invalid(name)
    return " ".join(value.split())


def _list(data: Mapping[str, Any], name: str) -> Optional[tuple[str, ...]]:
    """A list of one-line texts (a single text is one item); None when absent."""
    if name not in data or data[name] is None:
        return None
    value = data[name]
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) and not isinstance(items, tuple):
        raise _invalid(name)
    out = []
    for index, _item in enumerate(items):
        out.append(_text({"v": items[index]}, "v", required=True, where=f"{name}[{index}]") or "")
    return tuple(out)


def _bool(data: Mapping[str, Any], name: str) -> Optional[bool]:
    if name not in data or data[name] is None:
        return None
    if not isinstance(data[name], bool):
        raise _invalid(name)
    return data[name]


_RULE_SIDE_TEXT = ("name", "new_name", RULE, REASON, "project", "target")
_RULE_SIDE_LISTS = ("conditions", "exceptions", "add_conditions", "add_exceptions")
_DETAIL_SIDE = (SAID, EVENT, RATIONALE)


def _guard(gate: fsio.Gate, request: dict, cwd: Optional[str], lookups: tuple[str, ...]
           ) -> tuple[dict, tuple[secretscan.Place, ...], tuple[Notice, ...]]:
    """The secret rule (``secretscan.guard``) on every text the request
    writes; names used only to find an item are not written, not scanned."""
    out = dict(request)
    places: tuple[secretscan.Place, ...] = ()
    notices: tuple[Notice, ...] = ()
    for role, names in ((RULES, _RULE_SIDE_TEXT + _RULE_SIDE_LISTS), (DETAIL, _DETAIL_SIDE)):
        pairs: list[tuple[str, str]] = []
        for name in names:
            if name in lookups or out.get(name) is None:
                continue
            value = out[name]
            if isinstance(value, tuple):
                pairs += [(f"{name}[{i}]", v) for i, v in enumerate(value)]
            else:
                pairs.append((name, value))
        if not pairs:
            continue
        guarded = secretscan.guard(gate.root, pairs, cwd=cwd, path=paths.ROLES[role], workspace=gate.workspace)
        notices += guarded.notices
        places += guarded.places
        if guarded.refused:
            raise _Stop(ERROR, guarded.notices[-1], secrets=places, notices=notices[:-1])
        masked = dict(zip((n for n, _ in pairs), guarded.texts))
        for name in names:
            if isinstance(out.get(name), tuple) and name not in lookups:
                out[name] = tuple(masked[f"{name}[{i}]"] for i in range(len(out[name])))
            elif name in masked:
                out[name] = masked[name]
    return out, places, notices


def _parse(op: str, data: Any) -> tuple[dict, tuple[str, ...]]:
    """Validated request and the fields used only to find items."""
    if op == ADD:
        _check_fields(data, ("op", "name", RULE, "conditions", "exceptions", REASON, "pinned",
                             SAID, EVENT, RATIONALE))
        req = {"name": _name(data, "name"), RULE: _text(data, RULE, required=True),
               "conditions": _list(data, "conditions") or (), "exceptions": _list(data, "exceptions") or (),
               REASON: _text(data, REASON, required=True), "pinned": bool(_bool(data, "pinned")),
               SAID: _text(data, SAID, required=True, one_line=False),
               EVENT: _text(data, EVENT, required=True, one_line=False),
               RATIONALE: _text(data, RATIONALE, required=True, one_line=False)}
        return req, ()
    if op in (UPDATE, SHORTEN):
        allowed = ("op", "name", RULE, REASON, SAID, EVENT, RATIONALE)
        if op == UPDATE:
            allowed += ("new_name", "pinned", "add_conditions", "add_exceptions", "remove_conditions",
                        "remove_exceptions")
        elif isinstance(data, Mapping) and ({"remove_conditions", "remove_exceptions"} & set(data)):
            raise _Stop(ERROR, Notice("rules.shorten_drops", {}))
        _check_fields(data, allowed)
        req = {"name": _name(data, "name"), "new_name": _name(data, "new_name", required=False),
               RULE: _text(data, RULE, required=False), REASON: _text(data, REASON, required=False),
               "pinned": _bool(data, "pinned"),
               "add_conditions": _list(data, "add_conditions"), "add_exceptions": _list(data, "add_exceptions"),
               "remove_conditions": _list(data, "remove_conditions"),
               "remove_exceptions": _list(data, "remove_exceptions"),
               SAID: _text(data, SAID, required=False, one_line=False),
               EVENT: _text(data, EVENT, required=False, one_line=False),
               RATIONALE: _text(data, RATIONALE, required=False, one_line=False)}
        return req, ("name",)
    if op == MERGE:
        _check_fields(data, ("op", "names", "name", RULE, REASON, "conditions", "exceptions", "pinned",
                             SAID, EVENT, RATIONALE))
        names = data.get("names")
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise _invalid("names")
        sources = []
        for index, item in enumerate(names):
            value = _name({"n": item}, "n")
            if value is None:
                raise _invalid(f"names[{index}]")
            if name_key(value) not in {name_key(s) for s in sources}:
                sources.append(value)
        if len(sources) < 2:  # boundaries: number-ok (a merge joins two rules at least)
            raise _Stop(ERROR, Notice("rules.merge_sources", {}))
        req = {"names": tuple(sources), "name": _name(data, "name", required=False) or sources[0],
               RULE: _text(data, RULE, required=True), REASON: _text(data, REASON, required=True),
               "conditions": _list(data, "conditions"), "exceptions": _list(data, "exceptions"),
               "pinned": _bool(data, "pinned"),
               SAID: _text(data, SAID, required=False, one_line=False),
               EVENT: _text(data, EVENT, required=False, one_line=False),
               RATIONALE: _text(data, RATIONALE, required=False, one_line=False)}
        return req, ("names",) + (() if data.get("name") else ("name",))
    if op == DELETE:
        _check_fields(data, ("op", "name"))
        return {"name": _name(data, "name")}, ("name",)
    if op == SET_POINTER:
        _check_fields(data, ("op", "project", "target"))
        project = _text(data, "project", required=True) or ""
        if ":" in project or "*" in project:
            raise _invalid("project")
        return {"project": " ".join(project.split()), "target": _text(data, "target", required=True)}, ()
    if op == REMOVE_POINTER:
        _check_fields(data, ("op", "project"))
        return {"project": _text(data, "project", required=True)}, ("project",)
    raise _Stop(ERROR, Notice("rules.op_invalid", {"op": str(op)}))


# ---------------------------------------------------------------------------
# planning (each file's change from that file alone)
# ---------------------------------------------------------------------------
@dataclass
class _Plan:
    texts: dict  # role -> new text (absent: unchanged)
    order: tuple[str, ...]
    data: dict
    notices: list


def _clear(doc: RuleFile, entry: Optional[Entry]) -> None:
    """Refuse to change an item holding a label line that cannot be placed
    (a condition there could be lost): the item stays as it is."""
    if entry is not None and entry.unclear:
        raise _Stop(ERROR, Notice("rules.item_unclear", {"name": entry.name, "path": doc.relpath,
                                                         "line": entry.unclear[0]}))


def _loose(doc: RuleFile, entries: Iterable[Entry]) -> str:
    """The items' own list lines that are no field, as written (a merge
    carries them over)."""
    out = ""
    for entry in entries:
        for f in entry.fields:
            if not f.name:
                piece = doc.text[f.start:f.end].strip("\n")
                out += piece + "\n" if piece.strip() else ""
    return out


def _one(doc: RuleFile, name: str) -> Optional[Entry]:
    found = doc.find(name)
    if len(found) > 1:  # two items with one name (hand copy): no guessing
        raise _Stop(ERROR, Notice("rules.ambiguous", {"name": name, "path": doc.relpath}))
    return found[0] if found else None


def _rule_content(rule: Optional[str], reason: Optional[str], conditions: Iterable[str],
                  exceptions: Iterable[str], pinned: bool) -> tuple:
    return (_norm(rule or ""), _norm(reason or ""), sorted(_norm(c) for c in conditions),
            sorted(_norm(e) for e in exceptions), pinned)


def _entry_rule_content(e: Entry) -> tuple:
    return _rule_content(e.rule, e.reason, e.conditions, e.exceptions, e.pinned)


def _detail_content(said: Optional[str], event: Optional[str], rationale: Optional[str]) -> tuple:
    return _norm(said or ""), _norm(event or ""), _norm(rationale or "")


def _plan_add(both: Rules, req: dict, today: datetime.date) -> _Plan:
    name = req["name"]
    plan = _Plan({}, (DETAIL, RULES), {"name": name}, [])
    wanted_rule = _rule_content(req[RULE], req[REASON], req["conditions"], req["exceptions"], req["pinned"])
    wanted_detail = _detail_content(req[SAID], req[EVENT], req[RATIONALE])
    existing = {RULES: _one(both.rules, name), DETAIL: _one(both.detail, name)}
    for role, wanted, content in ((RULES, wanted_rule, _entry_rule_content),
                                  (DETAIL, wanted_detail, lambda e: _detail_content(e.said, e.event, e.rationale))):
        entry = existing[role]
        if entry is not None and content(entry) != wanted:
            raise _Stop(CONFLICT, Notice("rules.name_exists", {"name": name, "path": paths.ROLES[role]}))
    if existing[RULES] is None:
        block = render_rule(name, (today,), req[RULE], req[REASON], req["conditions"], req["exceptions"], req["pinned"])
        plan.texts[RULES] = _append(both.rules.text, RULES, block)
    if existing[DETAIL] is None:
        plan.texts[DETAIL] = _append(both.detail.text, DETAIL, render_detail(name, req[SAID], req[EVENT],
                                                                             req[RATIONALE]))
    if (existing[RULES] is None) != (existing[DETAIL] is None):
        missing = RULES if existing[RULES] is None else DETAIL
        plan.notices.append(Notice("rules.completed", {"name": name, "path": paths.ROLES[missing]}))
    return plan


def _plan_update(both: Rules, req: dict, today: datetime.date) -> _Plan:
    name, new_name = req["name"], req["new_name"]
    final = new_name or name
    plan = _Plan({}, (RULES, DETAIL), {"name": final}, [])
    rule_fields = {RULE: req[RULE], REASON: req[REASON]}
    detail_fields = {SAID: req[SAID], EVENT: req[EVENT], RATIONALE: req[RATIONALE]}
    rule_changes = any(v is not None for v in rule_fields.values()) or req["pinned"] is not None or any(
        req[k] for k in ("add_conditions", "add_exceptions", "remove_conditions", "remove_exceptions"))
    detail_changes = any(v is not None for v in detail_fields.values())
    found: dict[str, Optional[Entry]] = {}
    for role in ROLES:
        doc = both.of(role)
        entry = _one(doc, name)
        renamed = _one(doc, new_name) if new_name and name_key(new_name) != name_key(name) else None
        if entry is not None and renamed is not None:
            raise _Stop(CONFLICT, Notice("rules.name_exists", {"name": new_name, "path": doc.relpath}))
        found[role] = entry or renamed  # renamed: an earlier run renamed this file already
    if found[RULES] is None and found[DETAIL] is None:
        raise _Stop(ERROR, Notice("rules.not_found", {"name": name}))
    if not new_name:  # without a rename the name stays as written in the file
        final = (found[RULES] or found[DETAIL]).name
        plan.data["name"] = final
    if rule_changes or new_name:
        _clear(both.rules, found[RULES])
    if detail_changes or new_name:
        _clear(both.detail, found[DETAIL])
    # Regole.md
    entry = found[RULES]
    if entry is not None:
        removed = {CONDITION: req["remove_conditions"] or (), EXCEPTION: req["remove_exceptions"] or ()}
        for kind, values in removed.items():
            have = {_norm(v) for v in entry.values(kind)}
            for value in values:
                if _norm(value) not in have:
                    plan.notices.append(Notice("rules.condition_absent", {"name": final, "text": value}))
        sets = {k: v for k, v in rule_fields.items() if v is not None}
        added = {CONDITION: req["add_conditions"] or (), EXCEPTION: req["add_exceptions"] or ()}
        probe = parse(_edit_entry(both.rules, entry, set_fields=sets, remove=removed, add=added), RULES)
        # each change of the rule's own fields adds its day to the date list
        # (owner decision, 2026-12-09); a pin or a rename adds none
        changed = _entry_rule_content(replace(probe.entries[0], pinned=False)) != \
            _entry_rule_content(replace(entry, pinned=False))
        block = _edit_entry(both.rules, entry, name=new_name if new_name and new_name != entry.name else None,
                            day=today if changed else None, pinned=req["pinned"],
                            set_fields=sets, remove=removed, add=added)
        if block != _block_of(both.rules, entry):
            plan.texts[RULES] = _splice(both.rules.text, entry.start, entry.end, block)
    elif rule_changes:
        if req[RULE] and req[REASON]:  # the missing side is written again (repair)
            block = render_rule(final, (today,), req[RULE], req[REASON], req["add_conditions"] or (),
                                req["add_exceptions"] or (), bool(req["pinned"]))
            plan.texts[RULES] = _append(both.rules.text, RULES, block)
            plan.notices.append(Notice("rules.completed", {"name": final, "path": both.rules.relpath}))
        else:
            raise _Stop(ERROR, Notice("rules.side_missing", {"name": name, "path": both.rules.relpath}))
    # Regole-Dettaglio.md
    entry = found[DETAIL]
    if entry is not None:
        sets = {k: v for k, v in detail_fields.items() if v is not None}
        block = _edit_entry(both.detail, entry, name=new_name if new_name and new_name != entry.name else None,
                            set_fields=sets)
        if block != _block_of(both.detail, entry):
            plan.texts[DETAIL] = _splice(both.detail.text, entry.start, entry.end, block)
    elif detail_changes:
        if all(detail_fields.values()):
            plan.texts[DETAIL] = _append(both.detail.text, DETAIL,
                                         render_detail(final, req[SAID], req[EVENT], req[RATIONALE]))
            plan.notices.append(Notice("rules.completed", {"name": final, "path": both.detail.relpath}))
        else:
            raise _Stop(ERROR, Notice("rules.side_missing", {"name": name, "path": both.detail.relpath}))
    return plan


def _union(lists: Iterable[Iterable[str]]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for values in lists:
        for value in values:
            if _norm(value) not in seen:
                seen.add(_norm(value))
                out.append(value)
    return out


def _merge_present(doc: RuleFile, req: dict) -> list[Entry]:
    """The items a merge joins in one file: the sources there (and the
    target, when it is not a source but already there: an earlier run)."""
    sources = req["names"]
    target = req["name"]
    present = [e for e in (_one(doc, s) for s in sources) if e is not None]
    if name_key(target) not in {name_key(s) for s in sources}:
        existing = _one(doc, target)
        if existing is not None:
            if present:
                raise _Stop(CONFLICT, Notice("rules.name_exists", {"name": target, "path": doc.relpath}))
            present = [existing]
    return sorted(present, key=lambda e: e.start)


def _replace_items(doc: RuleFile, present: list[Entry], block: str) -> str:
    """The first item's place gets ``block``; the others go."""
    text = doc.text
    for entry in sorted(present[1:], key=lambda e: -e.start):
        text = _cut(text, entry.start, entry.end)
    first = present[0]
    return _splice(text, first.start, first.end, block)


def _plan_merge(both: Rules, req: dict, today: datetime.date) -> _Plan:
    target = req["name"]
    plan = _Plan({}, (RULES, DETAIL), {"name": target, "names": list(req["names"])}, [])
    rules_present = _merge_present(both.rules, req)
    detail_present = _merge_present(both.detail, req)
    for doc, present in ((both.rules, rules_present), (both.detail, detail_present)):
        for entry in present:
            _clear(doc, entry)
    if not rules_present and not detail_present:
        raise _Stop(ERROR, Notice("rules.not_found", {"name": ", ".join(req["names"])}))
    if rules_present:
        merged: dict[str, list[str]] = {}
        for kind, field_name in ((CONDITION, "conditions"), (EXCEPTION, "exceptions")):
            union = _union(e.values(kind) for e in rules_present)
            given = req[field_name]
            if given is None:
                merged[kind] = union
                continue
            kept = {_norm(v) for v in given}
            dropped = [v for v in union if _norm(v) not in kept]
            if dropped:  # a merge never drops a condition or an exception
                raise _Stop(ERROR, Notice("rules.merge_drops", {"texts": "; ".join(dropped)}))
            merged[kind] = list(given)
        pinned = req["pinned"] if req["pinned"] is not None else any(e.pinned for e in rules_present)
        wanted = _rule_content(req[RULE], req[REASON], merged[CONDITION], merged[EXCEPTION], pinned)
        same = len(rules_present) == 1 and rules_present[0].key == name_key(target) and \
            _entry_rule_content(rules_present[0]) == wanted
        if not same:
            dates = [day for e in rules_present for day in e.dates] + [today]  # the lists join, the merge adds its day
            block = render_rule(target, dates, req[RULE], req[REASON], merged[CONDITION], merged[EXCEPTION], pinned)
            block += _loose(both.rules, rules_present)
            plan.texts[RULES] = _replace_items(both.rules, rules_present, block)
    if detail_present:
        values = {}
        for kind in (SAID, EVENT, RATIONALE):
            joined = "\n".join(v for e in detail_present for v in e.values(kind))
            values[kind] = req[kind] if req[kind] is not None else joined
        same = len(detail_present) == 1 and detail_present[0].key == name_key(target) and \
            _detail_content(detail_present[0].said, detail_present[0].event, detail_present[0].rationale) == \
            _detail_content(values[SAID], values[EVENT], values[RATIONALE])
        if not same:
            block = render_detail(target, values[SAID] or "", values[EVENT] or "", values[RATIONALE] or "")
            block += _loose(both.detail, detail_present)
            plan.texts[DETAIL] = _replace_items(both.detail, detail_present, block)
    return plan


def _plan_delete(both: Rules, req: dict, today: datetime.date) -> _Plan:
    name = req["name"]
    plan = _Plan({}, (RULES, DETAIL), {"name": name}, [])
    for role in ROLES:
        doc = both.of(role)
        entry = _one(doc, name)
        if entry is not None:
            plan.texts[role] = _cut(doc.text, entry.start, entry.end)
    if not plan.texts:
        raise _Stop(UNCHANGED, Notice("rules.already_absent", {"name": name}), name=name)
    return plan


def _plan_set_pointer(both: Rules, req: dict, today: datetime.date) -> _Plan:
    project, target = req["project"], req["target"]
    plan = _Plan({}, (RULES,), {"project": project}, [])
    doc = both.rules
    found = doc.pointers_for(project)
    if len(found) > 1:
        raise _Stop(CONFLICT, Notice("rules.pointer_ambiguous", {"project": project, "path": doc.relpath}))
    line = render_pointer(project, target)
    if found:  # one pointer per project; a second one is never opened
        pointer = found[0]
        if _norm(pointer.target) != _norm(target):
            plan.texts[RULES] = _splice(doc.text, pointer.start, pointer.end, line)
        return plan
    if doc.pointers:  # next to the other pointers
        text, at = doc.text, doc.pointers[-1].end
        if not text[:at].endswith("\n"):
            text, at = text[:at] + "\n" + text[at:], at + 1
        plan.texts[RULES] = text[:at] + line + text[at:]
    else:
        plan.texts[RULES] = _append(doc.text, RULES, line)
    return plan


def _plan_remove_pointer(both: Rules, req: dict, today: datetime.date) -> _Plan:
    project = req["project"]
    plan = _Plan({}, (RULES,), {"project": project}, [])
    text = both.rules.text
    found = both.rules.pointers_for(project)
    if not found:
        raise _Stop(UNCHANGED, Notice("rules.pointer_absent", {"project": project}), project=project)
    for pointer in sorted(found, key=lambda p: -p.start):
        text = _cut(text, pointer.start, pointer.end)
    plan.texts[RULES] = text
    return plan


_PLANS = {ADD: _plan_add, UPDATE: _plan_update, SHORTEN: _plan_update, MERGE: _plan_merge,
          DELETE: _plan_delete, SET_POINTER: _plan_set_pointer, REMOVE_POINTER: _plan_remove_pointer}

_RETRY_KEYS = ("fsio.conflict_changed", "fsio.already_exists", "fsio.conflict_missing")


def _now(now: Optional[datetime.datetime]) -> datetime.datetime:
    return now if now is not None else datetime.datetime.now().astimezone()


def _after_notices(texts: Mapping[str, str]) -> tuple[Notice, ...]:
    """Notices on the files as the call leaves them: size of Regole.md and
    names without a counterpart."""
    rules_file = parse(texts[RULES], RULES)
    detail_file = parse(texts[DETAIL], DETAIL)
    return _unmatched_notices(*pairing(rules_file, detail_file)) + _size_notices(measure(rules_file))


def _run(gate: fsio.Gate, op: str, data: Any, *, cwd: Optional[str], now: Optional[datetime.datetime],
         preview: bool) -> Result:
    today = _now(now).date()
    first_rel = paths.ROLES[RULES]
    try:
        request, lookups = _parse(op, data)
        request, places, guard_notices = _guard(gate, request, cwd, lookups)

        def attempt() -> Result:
            files = {role: _read_file(gate, role) for role in ROLES}
            both = Rules(files[RULES][0], files[DETAIL][0])
            plan = _PLANS[op](both, request, today)
            base = Result(UNCHANGED, (), None, guard_notices + tuple(plan.notices), places, preview, plan.data)
            changes = [role for role in plan.order if role in plan.texts
                       and fsio.normalize_text(plan.texts[role]) != both.of(role).text]
            if not changes:
                return base
            final = {role: plan.texts.get(role, both.of(role).text) for role in ROLES}
            after = _after_notices(final)
            rels = tuple(paths.ROLES[role] for role in changes)
            if preview:
                return replace(base, status=WRITTEN, paths=rels, notices=base.notices + after)
            written: list[str] = []
            notices = base.notices
            for role in changes:
                current = files[role][1]
                outcome = gate.write(paths.ROLES[role], final[role],
                                     expected=current.fingerprint if current else None,
                                     create_only=current is None)
                notices += outcome.notices
                if not outcome.ok:
                    if written:  # one file written, the other not: the same request completes it
                        notices += (Notice("rules.half_written", {"written": ", ".join(written),
                                                                  "path": paths.ROLES[role]}),)
                    return replace(base, status=outcome.status, notice=outcome.notice, paths=tuple(written),
                                   notices=notices)
                if outcome.status == WRITTEN:
                    written.append(paths.ROLES[role])
            return replace(base, status=WRITTEN if written else UNCHANGED, paths=tuple(written),
                           notices=notices + after)

        if preview:  # nothing is written and no lock is taken
            return attempt()
        extra: tuple[Notice, ...] = ()
        result = Result(ERROR)
        for _attempt in range(settings.default("card_write_attempts")):
            with gate.locked() as recovered:
                result = attempt()
            extra += tuple(r.notice for r in recovered if r.notice is not None)
            # changed under the lock by a writer that does not lock (Obsidian):
            # read both again; each file's change is computed from that file
            if not (result.status == CONFLICT and result.notice is not None and result.notice.key in _RETRY_KEYS):
                break
        return replace(result, notices=extra + result.notices) if extra else result
    except _Stop as stop:
        notices = tuple(stop.data.pop("notices", ()))
        found = tuple(stop.data.pop("secrets", ()))
        if stop.status == UNCHANGED:  # informational, not a reason
            return Result(UNCHANGED, (), None, notices + (stop.notice,), found, preview, stop.data)
        return Result(stop.status, (), stop.notice, notices, found, preview, stop.data)
    except fsio.Unreadable as exc:  # either file: neither is written (unreadable is not missing)
        try:
            rel = paths.to_vault_relpath(gate.root, exc.path)
        except ValueError:
            rel = first_rel
        return Result(ERROR, (), Notice(exc.notice.key, {"path": rel}), preview=preview)
    except fsio.Busy:
        return Result(CONFLICT, (), Notice("fsio.busy", {"path": first_rel}), preview=preview)
    except OSError:
        return Result(ERROR, (), Notice("fsio.lock_failed", {"path": first_rel}), preview=preview)


# ---------------------------------------------------------------------------
# operations (only on an explicit request; nothing runs on its own)
# ---------------------------------------------------------------------------
def add(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
        now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Add a rule to both files.

    Request: ``name`` (one line, no ``*``), ``rule``, ``reason`` (one line
    each), ``conditions``, ``exceptions`` (lists of one-line texts),
    ``pinned`` (bool), ``said`` (the user's words), ``event``, ``rationale``
    (may run over several lines). The date is ``now``'s local date. A name
    already there with the same content: unchanged in that file (so a run cut
    between the two writes is completed by the same request); with other
    content: conflict, nothing written. The detail file is written first."""
    return _run(gate, ADD, request, cwd=cwd, now=now, preview=preview)


def update(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
           now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Change a rule named by ``name``: ``new_name`` (renames it in both
    files), ``rule``, ``reason``, ``pinned``, ``add_conditions``,
    ``add_exceptions``, ``remove_conditions``, ``remove_exceptions`` (the
    only way a condition or an exception goes: named explicitly), ``said``,
    ``event``, ``rationale``. A change of the rule's own fields adds today
    to the date list (the old days stay; one day once). Only the lines asked
    change. When one file lacks the item, a
    request carrying that side's required fields writes it (repair)."""
    return _run(gate, UPDATE, request, cwd=cwd, now=now, preview=preview)


def shorten(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
            now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Shorter wording for a rule (``name``; ``rule``, ``reason``, ``said``,
    ``event``, ``rationale``). Conditions and exceptions cannot be removed
    here (``rules.shorten_drops``): they stay as they are."""
    return _run(gate, SHORTEN, request, cwd=cwd, now=now, preview=preview)


def merge(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
          now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Join rules ``names`` (two or more) into one named ``name`` (default:
    the first) with ``rule`` and ``reason``. Conditions and exceptions: every
    one of the joined rules is kept; ``conditions``/``exceptions`` may reword
    the list but must still hold each old one, else the request is refused
    (``rules.merge_drops``) and nothing is written. ``pinned``: default when
    one of them was. The date lists join and the merge day is added. Detail
    fields not given join the old ones. The merged
    item takes the place of the first joined one in each file."""
    return _run(gate, MERGE, request, cwd=cwd, now=now, preview=preview)


def delete(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
           now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Remove a rule (``name``) from both files together. A name in only one
    file goes from that one; in neither: unchanged (``rules.already_absent``)."""
    return _run(gate, DELETE, request, cwd=cwd, now=now, preview=preview)


def set_pointer(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
                now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Point ``Regole.md`` at a project's rule file: ``project`` (one line,
    no ``:``), ``target`` (path of the file, as the agent opens it). One
    pointer per project: an existing one is changed in place, never a
    second added; two already there (hand copy): conflict."""
    return _run(gate, SET_POINTER, request, cwd=cwd, now=now, preview=preview)


def remove_pointer(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
                   now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Remove the pointer(s) of ``project``."""
    return _run(gate, REMOVE_POINTER, request, cwd=cwd, now=now, preview=preview)


def apply(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
          now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """One request with ``op`` (``add``, ``update``, ``shorten``, ``merge``,
    ``delete``, ``set_pointer``, ``remove_pointer``) and that operation's
    fields."""
    op = request.get("op") if isinstance(request, Mapping) else None
    return _run(gate, op if isinstance(op, str) else str(op), request, cwd=cwd, now=now, preview=preview)
