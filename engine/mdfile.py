"""Markdown reading: tolerant front matter, sections, dated records, links.

Layer 1. Pure text in, a
lossless model out: it reads no file and writes nothing. The caller gives
text that is already decoded and normalised (``str``, ``\\n`` line ends, no
byte-order mark); decoding lives in ``fsio``. Stray ``\\r`` and a leading
``U+FEFF`` are tolerated but kept as they are.

Model
-----
``parse(text)`` returns a :class:`Document` that keeps ``text`` untouched.
Every part (front matter, sections, records, links) carries offsets into
that text, so ``doc.rebuild() == text`` and :meth:`Document.pieces` tile the
text without gaps or overlaps.

Only ``\\n`` ends a line here (``str.splitlines`` would also split on form
feed, NEL and U+2028, which Markdown does not treat as line ends).

Warnings (``Notice``) carry a message-catalogue key in ``code``; the Italian
text is the catalogue's business, never this module's.

Known limits:

* indented code blocks (four spaces) are not recognised, only fences;
* a fence may be indented any amount (list items), a heading at most three;
* setext headings (underlined) are not headings here, only ATX ones;
* reference-style links (``[a][b]``) are not extracted;
* front matter: no anchors, tags, nested maps or flow maps (such a field is
  skipped with a notice); a list is a ``- item`` block or ``[a, b]`` inline.
  A block that is one JSON object (one line or many) is read as JSON
  (0.10.1); a nested value in it is skipped with a notice too.
"""

from __future__ import annotations

import bisect
import datetime as _dt
import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Mapping, Optional, Union
from urllib.parse import unquote

from engine import lang as _lang
from engine import naming
from engine.lang import fold
from engine.lang import vault_words

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

# Notice codes (message-catalogue keys; texts live in engine/lang).
W_FRONT_UNCLOSED = "mdfile.front_unclosed"
W_FRONT_UNREADABLE = "mdfile.front_unreadable"
W_FIELD_UNREADABLE = "mdfile.field_unreadable"
W_LINE_UNREADABLE = "mdfile.line_unreadable"
W_FIELD_DUPLICATE = "mdfile.field_duplicate"
W_FENCE_UNCLOSED = "mdfile.fence_unclosed"
W_DATE_UNREADABLE = "mdfile.date_unreadable"
W_FRONT_LOOKALIKE = "mdfile.front_lookalike"  # first line looks like "---" but holds an invisible character

# Front matter states.
FRONT_NONE = "none"  # the text does not start with a front matter block
FRONT_OK = "ok"  # a closed block with at least one readable field (or empty)
FRONT_UNCLOSED = "unclosed"  # opening line but no closing line: all body
FRONT_UNREADABLE = "unreadable"  # closed block, no readable field: all body

# Field names (compared folded: case and accents ignored). These field
# names are the author's choice; the first match
# in document order wins.
TITLE_FIELDS = ("title", "titolo")
ALIAS_FIELDS = ("aliases", "alias")
VISIBILITY_FIELDS = ("visibility", "visibilita")
STATUS_FIELDS = ("status", "stato")
ID_FIELDS = ("id",)  # stable identity of a note (duplicates are reported)
DATE_FIELDS = ("date", "data")  # the note's date; missing: the file's change time

FieldValue = Union[str, "tuple[str, ...]"]

# Bounds that keep hostile input linear.
_MAX_DESTINATION = 2048  # characters scanned for one link destination
_MAX_PAREN_DEPTH = 32  # nested parentheses in a bare destination (as CommonMark)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Notice:
    """A warning: catalogue key, field name (if any), 1-based line (if any)."""

    code: str
    field: Optional[str] = None
    line: Optional[int] = None


@dataclass(frozen=True)
class FrontMatter:
    """The front matter block: span ``[start, end)`` includes both delimiters."""

    start: int
    end: int
    fields: "dict[str, FieldValue]"
    lines: "dict[str, int]"  # field name -> 1-based line
    unreadable_keys: "frozenset[str]"  # folded names of fields that were skipped
    conflicting_keys: "frozenset[str]"  # folded names repeated with different values
    damaged: bool  # an unreadable line without any usable field name


@dataclass(frozen=True)
class Section:
    """An ATX heading and what follows.

    ``[start, end)`` runs to the next heading of the same or a higher level
    (sub-sections included); ``[start, own_end)`` runs to the next heading
    of any level. ``parent`` is an index into ``Document.sections`` or -1.
    """

    level: int
    title: str
    start: int
    own_end: int
    end: int
    line: int
    parent: int


@dataclass(frozen=True)
class Record:
    """A section whose heading carries a date.

    ``date`` is None when the heading looks like a date but cannot be read
    (the record is then "undated" and stays where it is).
    """

    section: int  # index into Document.sections
    level: int
    start: int
    end: int
    line: int
    date: Optional[_dt.date]
    time: Optional[_dt.time]
    parent_record: int  # index into Document.records or -1

    @property
    def undated(self) -> bool:
        return self.date is None

    def is_future(self, now: Union[_dt.date, _dt.datetime]) -> bool:
        """Is the record dated after ``now``? Undated records are not future.

        With a ``datetime`` and a record that has a time, the two are compared
        as naive local times; otherwise only the days are compared.
        """
        if self.date is None:
            return False
        if isinstance(now, _dt.datetime):
            now = now.replace(tzinfo=None)
            if self.time is not None:
                return _dt.datetime.combine(self.date, self.time) > now
            return self.date > now.date()
        return self.date > now


@dataclass(frozen=True)
class Link:
    """A link found in the body outside code.

    kind: ``wiki`` (``[[target|text#heading]]``), ``md`` (vault-relative
    ``[text](path)``) or ``url`` (http/https, bare or in ``[text](url)``).
    """

    kind: str
    target: str
    text: str
    heading: str
    embed: bool
    start: int
    end: int
    line: int


@dataclass(frozen=True)
class FieldRead:
    """Result of reading one front matter field.

    ``readable`` is False when the field (or the front matter that should
    hold it) could not be read reliably: the caller decides what that means
    (for visibility, treat as private).
    """

    present: bool
    value: Optional[FieldValue]
    readable: bool

    @property
    def is_scalar(self) -> bool:
        return isinstance(self.value, str)

    @property
    def text(self) -> Optional[str]:
        """The value if it is a single string, else None."""
        return self.value if isinstance(self.value, str) else None


@dataclass(frozen=True)
class Document:
    text: str
    front_state: str
    front: Optional[FrontMatter]
    body_start: int
    sections: "tuple[Section, ...]"
    records: "tuple[Record, ...]"
    links: "tuple[Link, ...]"
    notices: "tuple[Notice, ...]"
    title: str
    title_source: str  # "meta", "heading" or "fallback"
    aliases: "tuple[str, ...]"

    @property
    def preamble(self) -> str:
        """Body text before the first heading."""
        end = self.sections[0].start if self.sections else len(self.text)
        return self.text[self.body_start:end]

    def section_text(self, section: Section) -> str:
        return self.text[section.start:section.end]

    def section_own_text(self, section: Section) -> str:
        return self.text[section.start:section.own_end]

    def record_text(self, record: Record) -> str:
        return self.text[record.start:record.end]

    def future_records(self, now: Union[_dt.date, _dt.datetime]) -> "tuple[Record, ...]":
        return tuple(r for r in self.records if r.is_future(now))

    def links_in(self, start: int, end: int) -> "tuple[Link, ...]":
        return tuple(link for link in self.links if link.start >= start and link.end <= end)

    def pieces(self) -> "list[tuple[str, int, int]]":
        """``(kind, start, end)`` tiles of the whole text, in order.

        Kinds: ``front``, ``preamble``, ``section`` (own span). Empty pieces
        are left out, so an empty text has no pieces.
        """
        out: list[tuple[str, int, int]] = []
        if self.body_start > 0:
            out.append(("front", 0, self.body_start))
        first = self.sections[0].start if self.sections else len(self.text)
        if first > self.body_start:
            out.append(("preamble", self.body_start, first))
        for section in self.sections:
            out.append(("section", section.start, section.own_end))
        return out

    def rebuild(self) -> str:
        """The text rebuilt from its pieces (equals ``text``)."""
        return "".join(self.text[a:b] for _kind, a, b in self.pieces())


# ---------------------------------------------------------------------------
# Front matter
# ---------------------------------------------------------------------------

# Front matter lines are scanned by hand, not with regular expressions: the
# expressions that did this backtracked quadratically on long runs of blanks.
_BLANKS = " \t"
_KEY_FIRST_REFUSED = frozenset(":#[]{}\"',&*!|>%@`-")


def _key_line(line: str) -> "Optional[tuple[str, Optional[str]]]":
    """``key: value`` line -> (key, value); value None when nothing follows
    the colon, "" when only blanks do. None when the line is not a field.
    The key starts with a character that is not blank or YAML punctuation
    and runs to the first colon (trailing blanks dropped); after the colon
    come blanks and the value, or nothing."""
    if not line or line[0].isspace() or line[0] in _KEY_FIRST_REFUSED:
        return None
    colon = line.find(":")
    if colon < 0:
        return None
    key, rest = line[:colon].rstrip(_BLANKS), line[colon + 1:]
    if not rest:
        return key, None
    if rest[0] not in _BLANKS:
        return None
    return key, rest.strip(_BLANKS)


def _list_item(line: str) -> "Optional[tuple[Optional[str]]]":
    """``- item`` line -> (item,); item None for a bare dash. None when the
    line is not a list item."""
    body = line.lstrip(_BLANKS)
    if body[:1] != "-":
        return None
    rest = body[1:]
    if not rest:
        return (None,)
    if rest[0] not in _BLANKS:
        return None
    return (rest.strip(_BLANKS),)


def _cut_comment(text: str) -> str:
    """Drop a trailing ``#`` comment: from the first blank run that is
    followed by ``#`` to the end."""
    at = text.find("#")
    while at != -1:
        if at > 0 and text[at - 1] in _BLANKS:
            start = at - 1
            while start > 0 and text[start - 1] in _BLANKS:
                start -= 1
            return text[:start]
        at = text.find("#", at + 1)
    return text
_ONLY_COMMENT = re.compile(r"[ \t]*(?:#.*)?")
_BLOCK_SCALAR = re.compile(r"([|>])[+-]?\d?[ \t]*(?:#.*)?")
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "0": "\0", "r": "\r"}


def _read_quoted(text: str, i: int) -> "Optional[tuple[str, int]]":
    """Quoted string starting at ``text[i]``; (value, index after) or None."""
    quote = text[i]
    out: list[str] = []
    j = i + 1
    n = len(text)
    while j < n:
        ch = text[j]
        if quote == '"' and ch == "\\" and j + 1 < n:
            nxt = text[j + 1]
            out.append(_ESCAPES.get(nxt, "\\" + nxt))
            j += 2
            continue
        if ch == quote:
            if quote == "'" and j + 1 < n and text[j + 1] == "'":
                out.append("'")
                j += 2
                continue
            return "".join(out), j + 1
        out.append(ch)
        j += 1
    return None


def _scalar(raw: str) -> Optional[str]:
    """A scalar value: quoted, or plain without a trailing comment. None if broken."""
    raw = raw.strip()
    if raw[:1] in ('"', "'"):
        got = _read_quoted(raw, 0)
        if got is None or not _ONLY_COMMENT.fullmatch(raw[got[1]:]):
            return None
        return got[0]
    return _cut_comment(raw).strip()


def _inline_list(raw: str) -> "Optional[tuple[str, ...]]":
    """``[a, "b, c", 'd']`` -> items; None if not a well-formed single-line list."""
    n = len(raw)
    i = 1
    items: list[str] = []
    while True:
        while i < n and raw[i] in " \t":
            i += 1
        if i >= n:
            return None
        if raw[i] == "]":  # empty list or trailing comma
            i += 1
            break
        if raw[i] in ('"', "'"):
            got = _read_quoted(raw, i)
            if got is None:
                return None
            item, i = got
            while i < n and raw[i] in " \t":
                i += 1
        else:
            depth = 0
            start = i
            while i < n:
                ch = raw[i]
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    if depth == 0:
                        break
                    depth -= 1
                elif ch == "," and depth == 0:
                    break
                i += 1
            if i >= n:
                return None
            item = raw[start:i].strip()
        if item != "":
            items.append(item)
        if i >= n:
            return None
        if raw[i] == ",":
            i += 1
            continue
        if raw[i] == "]":
            i += 1
            break
        return None
    if not _ONLY_COMMENT.fullmatch(raw[i:]):
        return None
    return tuple(items)


def _is_blank(line: str) -> bool:
    return line.strip(" \t\r") == ""


def _parse_front(lines: "list[str]", first: int, last: int, start: int, end: int,
                 notices: "list[Notice]") -> "tuple[FrontMatter, int]":
    """Parse ``lines[first:last]`` (between the delimiters).

    Returns the front matter and the number of readable fields.
    """
    fields: dict[str, FieldValue] = {}
    where: dict[str, int] = {}
    names: dict[str, str] = {}
    unreadable: set[str] = set()
    conflicting: set[str] = set()
    damaged = False

    def bad_field(key: str, line_no: int) -> None:
        unreadable.add(fold(key))
        notices.append(Notice(W_FIELD_UNREADABLE, key, line_no))

    i = first
    while i < last:
        line = lines[i].rstrip("\r")
        line_no = i + 1
        if _is_blank(line) or line.lstrip().startswith("#"):
            i += 1
            continue
        match = None if line[0] in " \t-" else _key_line(line)
        if match is None:
            notices.append(Notice(W_LINE_UNREADABLE, None, line_no))
            if line[0] in " \t-" or ":" not in line:
                damaged = True
            else:
                candidate = line.split(":", 1)[0].strip()
                if candidate:
                    unreadable.add(fold(candidate))
                else:
                    damaged = True
            i += 1
            continue
        key = match[0].strip()
        rest = match[1] or ""
        i += 1
        value: Optional[FieldValue] = None
        if rest == "" or rest.startswith("#"):
            # Empty value: a "- item" block may follow; indented non-list
            # lines mean a nested map, which is not supported.
            items: list[str] = []
            nested = False
            broken = False
            consumed = i - 1
            j = i
            while j < last:
                nxt = lines[j].rstrip("\r")
                if _is_blank(nxt):
                    j += 1
                    continue
                item = _list_item(nxt)
                if item is not None:
                    got = _scalar(item[0] or "")
                    if got is None:
                        broken = True
                    elif got != "":
                        items.append(got)
                    consumed = j
                elif nxt[0] in " \t":
                    nested = True
                    consumed = j
                elif nxt.startswith("#"):
                    pass
                else:
                    break
                j += 1
            i = consumed + 1
            if nested or broken:
                bad_field(key, line_no)
                continue
            value = tuple(items) if items else ""
        elif rest[0] == "[":
            value = _inline_list(rest)
        elif rest[0] == "{":
            value = None
        elif _BLOCK_SCALAR.fullmatch(rest):
            folded = rest[0] == ">"
            block: list[str] = []
            while i < last and (_is_blank(lines[i]) or lines[i][0] in " \t"):
                block.append(lines[i].rstrip("\r"))
                i += 1
            content = [b for b in block if b.strip()]
            indent = min((len(b) - len(b.lstrip(" \t")) for b in content), default=0)
            body = [b[indent:] if b.strip() else "" for b in block]
            while body and body[-1] == "":
                body.pop()
            value = (" ".join(b for b in body if b) if folded else "\n".join(body))
        else:
            value = _scalar(rest)
            if value is not None and rest[0] not in ('"', "'"):
                while i < last and lines[i][:1] in (" ", "\t") and not _is_blank(lines[i]):
                    value += " " + lines[i].strip()
                    i += 1
                value = _cut_comment(value)
        if value is None:
            bad_field(key, line_no)
            continue
        _keep_field(fields, where, names, conflicting, notices, key, value, line_no)
    front = FrontMatter(start, end, fields, where, frozenset(unreadable), frozenset(conflicting), damaged)
    return front, len(fields)


def _keep_field(fields: "dict[str, FieldValue]", where: "dict[str, int]", names: "dict[str, str]",
                conflicting: "set[str]", notices: "list[Notice]", key: str, value: FieldValue,
                line_no: int) -> None:
    """Keep a read field; a repeat (the same name, or the same name spelled
    differently: case, accents) keeps the first value and is reported, and
    two different values make the field unreliable. ``names``: folded name
    -> kept name (one lookup per field, linear)."""
    folded_key = fold(key)
    twin = names.get(folded_key)
    if twin is not None:
        notices.append(Notice(W_FIELD_DUPLICATE, key, line_no))
        if fields[twin] != value:
            conflicting.add(folded_key)
        return
    fields[key] = value
    where[key] = line_no
    names[folded_key] = key


# Front matter written as one JSON object (0.10.1): JSON is valid YAML (a
# flow mapping) and Obsidian reads it as properties. Values become what the
# YAML reader gives for the same value: text, a list of texts; a nested
# object or list is an unreadable field. Broken JSON, or JSON that is not an
# object, is left to the YAML reader (the broken front matter path).
class _Pairs(list):
    """A JSON object as its (key, value) pairs in file order (repeats kept)."""


def _json_text(value: object) -> Optional[str]:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, (bool, int, float)):
        return json.dumps(value)
    return None


def _json_value(value: object) -> Optional[FieldValue]:
    if isinstance(value, list) and not isinstance(value, _Pairs):
        items = [_json_text(item) for item in value]
        if any(item is None for item in items):
            return None
        return tuple(item for item in items if item)
    return _json_text(value)


def _parse_json_front(lines: "list[str]", first: int, last: int, start: int, end: int,
                      notices: "list[Notice]") -> "Optional[tuple[FrontMatter, int]]":
    """``lines[first:last]`` read as one JSON object, or None when they are
    not one (then the YAML reader decides)."""
    block = "\n".join(line.rstrip("\r") for line in lines[first:last])
    if not (block.strip().startswith("{") and block.strip().endswith("}")):
        return None
    try:
        pairs = json.loads(block, object_pairs_hook=_Pairs)
    except (ValueError, RecursionError):
        return None
    if not isinstance(pairs, _Pairs):
        return None
    fields: dict[str, FieldValue] = {}
    where: dict[str, int] = {}
    names: dict[str, str] = {}
    unreadable: set[str] = set()
    conflicting: set[str] = set()
    # A key's line: where it is next written as a JSON string, searched
    # forward from the previous key (linear); after one key written another
    # way (escapes), the rest get that key's line.
    pos, line_no = 0, first + 1
    for key, raw in pairs:
        if pos >= 0:
            quoted = json.dumps(key, ensure_ascii=False)
            found = block.find(quoted, pos)
            if found >= 0:
                line_no += block.count("\n", pos, found)
                found += len(quoted)
            pos = found
        value = _json_value(raw)
        if value is None:
            unreadable.add(fold(key))
            notices.append(Notice(W_FIELD_UNREADABLE, key, line_no))
            continue
        _keep_field(fields, where, names, conflicting, notices, key, value, line_no)
    front = FrontMatter(start, end, fields, where, frozenset(unreadable), frozenset(conflicting), False)
    return front, len(fields)


# ---------------------------------------------------------------------------
# Dates in headings (formats listed in the module report)
# ---------------------------------------------------------------------------

_MONTH_NAMES = (
    ("gennaio", "gen"), ("febbraio", "feb"), ("marzo", "mar"), ("aprile", "apr"),
    ("maggio", "mag"), ("giugno", "giu"), ("luglio", "lug"), ("agosto", "ago"),
    ("settembre", "set", "sett"), ("ottobre", "ott"), ("novembre", "nov"), ("dicembre", "dic"),
)
_MONTHS = {name: number for number, names in enumerate(_MONTH_NAMES, 1) for name in names}
_DATE_ISO = re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?!\d)")
_DATE_SLASH = re.compile(r"(?<![\d/])(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<y>\d{4})(?![\d/])")
_DATE_WORDS = re.compile(r"(?<!\d)(?P<d>\d{1,2})[º°]?[ \t]+(?P<m>[a-z]+)\.?[ \t]+(?P<y>\d{4})(?!\d)")
_TIME_AFTER = re.compile(r"(?:t|[\s,·–—-]+(?:(?:alle|ore|h)\b\.?[ \t]*)?)(?P<h>\d{1,2}):(?P<min>\d{2})(?!\d)")


def _make_date(year: int, month: int, day: int) -> Optional[_dt.date]:
    try:
        return _dt.date(year, month, day)
    except ValueError:
        return None


def _heading_date(title: str) -> "tuple[bool, Optional[_dt.date], Optional[_dt.time]]":
    """``(looks_like_a_date, date, time)`` for a heading title.

    ``looks_like_a_date`` is False for headings without any date shape. When
    one or more date shapes are present the first readable one wins; if none
    is readable, ``date`` is None.
    """
    folded = fold(title)
    candidates: list[tuple[int, int, Optional[_dt.date]]] = []
    for m in _DATE_ISO.finditer(folded):
        candidates.append((m.start(), m.end(), _make_date(int(m["y"]), int(m["m"]), int(m["d"]))))
    for m in _DATE_SLASH.finditer(folded):
        candidates.append((m.start(), m.end(), _make_date(int(m["y"]), int(m["m"]), int(m["d"]))))
    for m in _DATE_WORDS.finditer(folded):
        month = _MONTHS.get(m["m"])
        if month is not None:
            candidates.append((m.start(), m.end(), _make_date(int(m["y"]), month, int(m["d"]))))
    if not candidates:
        return False, None, None
    candidates.sort(key=lambda c: c[0])
    for _start, end, date in candidates:
        if date is not None:
            when = None
            tm = _TIME_AFTER.match(folded, end)
            if tm is not None:
                try:
                    when = _dt.time(int(tm["h"]), int(tm["min"]))
                except ValueError:
                    when = None  # unreadable time: the date still counts
            return True, date, when
    return True, None, None


# ---------------------------------------------------------------------------
# Body scan: fences, headings, code masking, links
# ---------------------------------------------------------------------------

_FENCE_OPEN = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)")
_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*))?")
_BLANK_NON_NEWLINE = re.compile(r"[^\n]")
_BLANK_LINE_BREAK = re.compile(r"\n[ \t\r]*\n")
_BACKTICK_RUN = re.compile(r"`+")

_WIKI = re.compile(r"(!?)\[\[([^\[\]\n]+?)\]\]")
_MD_HEAD = re.compile(r"(!?)\[([^\[\]\n]*)\]\(")
_URL = re.compile(r"https?://[^\s<>\[\]\"']+", re.IGNORECASE)
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]+:")


def _strip_heading_closer(title: str) -> str:
    """Drop an ATX closing sequence: the final run of ``#`` (with trailing
    blanks) when it is the whole title or follows a blank; the blanks before
    it go too. Scanned by hand (a regular expression was quadratic)."""
    end = len(title)
    while end and title[end - 1] in " \t":
        end -= 1
    start = end
    while start and title[start - 1] == "#":
        start -= 1
    if start == end:
        return title
    if start and title[start - 1] not in " \t":
        return title
    while start and title[start - 1] in " \t":
        start -= 1
    return title[:start]
_URL_TRAIL = ".,;:!?*_~'\""


def _blank(chunk: str) -> str:
    return _BLANK_NON_NEWLINE.sub(" ", chunk)


def _escaped(text: str, pos: int) -> bool:
    """Is ``text[pos]`` preceded by an odd number of backslashes?"""
    count = 0
    pos -= 1
    while pos >= 0 and text[pos] == "\\":
        count += 1
        pos -= 1
    return count % 2 == 1


def _mask_spans(text: str, spans: "list[tuple[int, int]]") -> str:
    """Same-length copy of ``text`` with the spans replaced by spaces."""
    if not spans:
        return text
    parts: list[str] = []
    pos = 0
    for a, b in spans:
        parts.append(text[pos:a])
        parts.append(_blank(text[a:b]))
        pos = b
    parts.append(text[pos:])
    return "".join(parts)


def _inline_code_spans(text: str) -> "list[tuple[int, int]]":
    """Spans of inline code (backtick runs of equal length), paragraph by paragraph."""
    spans: list[tuple[int, int]] = []
    start = 0
    bounds = [(m.start() + 1, m.end() - 1) for m in _BLANK_LINE_BREAK.finditer(text)]
    bounds.append((len(text), len(text)))
    for gap_start, gap_end in bounds:
        end = gap_start
        if text.find("`", start, end) != -1:
            runs = [(m.start(), m.end()) for m in _BACKTICK_RUN.finditer(text, start, end)]
            by_len: dict[int, deque] = {}
            for index, (a, b) in enumerate(runs):
                by_len.setdefault(b - a, deque()).append(index)
            index = 0
            while index < len(runs):
                a, b = runs[index]
                queue = by_len[b - a]
                while queue and queue[0] <= index:
                    queue.popleft()
                if queue:
                    mate = queue.popleft()
                    spans.append((a, runs[mate][1]))
                    index = mate + 1
                else:
                    index += 1
        start = max(start, gap_end)
    return spans


def _parse_destination(text: str, pos: int) -> "Optional[tuple[str, int]]":
    """Link destination after ``(`` at ``text[pos-1]``; (raw, index after ``)``)."""
    n = min(len(text), pos + _MAX_DESTINATION)
    i = pos
    while i < n and text[i] in " \t":
        i += 1
    if i >= n:
        return None
    if text[i] == "<":
        close = text.find(">", i + 1, n)
        if close == -1 or "\n" in text[i:close]:
            return None
        dest = text[i + 1:close]
        i = close + 1
    else:
        depth = 0
        start = i
        while i < n:
            ch = text[i]
            if ch in " \t\n":
                break
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "(":
                depth += 1
                if depth > _MAX_PAREN_DEPTH:
                    return None
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            i += 1
        dest = text[start:i]
        if depth != 0:
            return None
    while i < n and text[i] in " \t":
        i += 1
    if i < n and text[i] in "\"'(":  # optional title
        closer = ")" if text[i] == "(" else text[i]
        close = text.find(closer, i + 1, n)
        if close == -1:
            return None
        i = close + 1
        while i < n and text[i] in " \t":
            i += 1
    if i >= n or text[i] != ")":
        return None
    return dest, i + 1


def _extract_links(masked: str, start_at: int, line_of) -> "list[Link]":
    found: list[Link] = []
    taken: list[tuple[int, int]] = []

    for m in _WIKI.finditer(masked, start_at):
        if _escaped(masked, m.start() + len(m[1])):
            continue
        inner = m[2].replace("\\|", "|")
        target_part, _, alias = inner.partition("|")
        target, _, heading = target_part.partition("#")
        target, heading, alias = target.strip(), heading.strip(), alias.strip()
        if not target and not heading:
            continue
        found.append(Link("wiki", target, alias, heading, bool(m[1]), m.start(), m.end(), line_of(m.start())))
        taken.append((m.start(), m.end()))

    for m in _MD_HEAD.finditer(masked, start_at):
        if _escaped(masked, m.start() + len(m[1])):
            continue
        got = _parse_destination(masked, m.end())
        if got is None:
            continue
        raw, end = got
        raw = raw.strip()
        if not raw:
            continue
        text = m[2].strip()
        embed = bool(m[1])
        if _SCHEME.match(raw):
            scheme = raw.split(":", 1)[0].lower()
            if scheme in ("http", "https"):
                found.append(Link("url", raw, text, "", embed, m.start(), end, line_of(m.start())))
                taken.append((m.start(), end))
            continue
        if raw.startswith("//"):
            continue
        path, _, heading = unquote(raw).partition("#")
        if not path and not heading:
            continue
        found.append(Link("md", path, text, heading.strip(), embed, m.start(), end, line_of(m.start())))
        taken.append((m.start(), end))

    taken.sort()
    starts = [a for a, _b in taken]
    for m in _URL.finditer(masked, start_at):
        index = bisect.bisect_right(starts, m.start()) - 1
        if index >= 0 and taken[index][1] > m.start():
            continue  # inside a link already taken
        url = m.group(0)
        while url:
            last = url[-1]
            if last in _URL_TRAIL or (last in ")}" and url.count(last) > url.count("(" if last == ")" else "{")):
                url = url[:-1]
            else:
                break
        if re.fullmatch(r"https?://", url, re.IGNORECASE) or len(url) <= len("http://"):
            continue
        end = m.start() + len(url)
        found.append(Link("url", url, "", "", False, m.start(), end, line_of(m.start())))

    found.sort(key=lambda link: (link.start, link.end))
    return found


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------


# Characters that do not show but are not white space for str.strip().
_INVISIBLE = "\u200b\u200c\u200d\u2060\ufeff\u00ad"


def is_front_opening(line: str) -> bool:
    """The one rule for where front matter starts (product owner decision,
    2026-12-09): the note's first line, its byte-order mark dropped and its
    white space stripped (``str.strip``), is ``---``."""
    return line.lstrip("\ufeff").strip() == "---"


def _looks_like_opening(line: str) -> bool:
    return not is_front_opening(line) and "".join(ch for ch in line if ch not in _INVISIBLE).strip() == "---"


def _find_front(lines: "list[str]") -> "tuple[str, Optional[int]]":
    """Locate the front matter: ('none'|'open', index of the closing line)."""
    if not lines or not is_front_opening(lines[0]):
        return FRONT_NONE, None
    for index in range(1, len(lines)):
        if lines[index].strip() in ("---", "..."):
            return FRONT_OK, index
    return FRONT_UNCLOSED, None


def parse(text: str, *, fallback_title: str = "") -> Document:
    """Parse normalised Markdown text into a lossless :class:`Document`.

    ``fallback_title`` (the file name, given by the caller) is used when the
    note has neither a title field nor a level-1 heading.
    """
    lines = text.split("\n")
    starts: list[int] = []
    pos = 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1

    def line_of(offset: int) -> int:
        return bisect.bisect_right(starts, offset)

    notices: list[Notice] = []

    # --- front matter ------------------------------------------------------
    front: Optional[FrontMatter] = None
    state, close_index = _find_front(lines)
    body_start = 0
    first_body_line = 0
    if state == FRONT_NONE and lines and _looks_like_opening(lines[0]):
        notices.append(Notice(W_FRONT_LOOKALIKE, None, 1))  # not front matter; reported, not hidden
    if state == FRONT_UNCLOSED:
        notices.append(Notice(W_FRONT_UNCLOSED, None, 1))
    elif state == FRONT_OK:
        assert close_index is not None
        end = min(len(text), starts[close_index] + len(lines[close_index]) + 1)
        sub_notices: list[Notice] = []
        read = _parse_json_front(lines, 1, close_index, 0, end, sub_notices)
        if read is None:
            read = _parse_front(lines, 1, close_index, 0, end, sub_notices)
        candidate, readable = read
        if readable == 0 and sub_notices:
            state = FRONT_UNREADABLE
            notices.append(Notice(W_FRONT_UNREADABLE, None, 1))
        else:
            front = candidate
            notices.extend(sub_notices)
            body_start = end
            first_body_line = close_index + 1

    # --- headings and fences -------------------------------------------------
    headings: list[tuple[int, str, int, int]] = []  # level, title, start, line number
    fence_spans: list[tuple[int, int]] = []
    fence_char = ""
    fence_len = 0
    fence_start = 0
    fence_line = 0
    for index in range(first_body_line, len(lines)):
        line = lines[index]
        if line.endswith("\r"):
            line = line[:-1]
        if fence_char:
            stripped = line.strip(" \t")
            if stripped and stripped[0] == fence_char and not stripped.strip(fence_char) \
                    and len(stripped) >= fence_len:
                fence_spans.append((fence_start, starts[index] + len(lines[index])))
                fence_char = ""
            continue
        first = line.lstrip(" \t")[:1]
        if first in ("`", "~"):
            m = _FENCE_OPEN.fullmatch(line)
            if m is not None and not (m[1][0] == "`" and "`" in m[2]):
                fence_char, fence_len = m[1][0], len(m[1])
                fence_start, fence_line = starts[index], index + 1
            continue
        if first == "#":
            m = _HEADING.fullmatch(line)
            if m is not None:
                title = _strip_heading_closer((m[2] or "").strip(" \t")).strip(" \t")
                headings.append((len(m[1]), title, starts[index], index + 1))
    if fence_char:
        fence_spans.append((fence_start, len(text)))
        notices.append(Notice(W_FENCE_UNCLOSED, None, fence_line))

    # --- sections ----------------------------------------------------------------
    sections: list[Section] = []
    open_stack: list[int] = []  # indices of sections still open
    own_ends = [len(text)] * len(headings)
    ends = [len(text)] * len(headings)
    parents = [-1] * len(headings)
    for index, (level, _title, start, _line_no) in enumerate(headings):
        if index:
            own_ends[index - 1] = start
        while open_stack and headings[open_stack[-1]][0] >= level:
            ends[open_stack.pop()] = start
        parents[index] = open_stack[-1] if open_stack else -1
        open_stack.append(index)
    for index, (level, title, start, line_no) in enumerate(headings):
        sections.append(Section(level, title, start, own_ends[index], ends[index], line_no, parents[index]))

    # --- records -----------------------------------------------------------------
    records: list[Record] = []
    record_of: dict[int, int] = {}
    for index, section in enumerate(sections):
        looks, date, when = _heading_date(section.title)
        if not looks:
            continue
        ancestor = section.parent
        while ancestor != -1 and ancestor not in record_of:
            ancestor = sections[ancestor].parent
        parent_record = record_of[ancestor] if ancestor != -1 else -1
        record_of[index] = len(records)
        records.append(Record(index, section.level, section.start, section.end, section.line,
                              date, when, parent_record))
        if date is None:
            notices.append(Notice(W_DATE_UNREADABLE, None, section.line))

    # --- links -------------------------------------------------------------------
    masked = text
    if body_start:
        masked = _blank(text[:body_start]) + text[body_start:]
    masked = _mask_spans(masked, fence_spans)
    masked = _mask_spans(masked, _inline_code_spans(masked))
    links = _extract_links(masked, body_start, line_of)

    # --- title and aliases -------------------------------------------------------
    title = ""
    title_source = "fallback"
    aliases: tuple[str, ...] = ()
    if front is not None:
        for key, value in front.fields.items():
            names = fold(key)
            if names in TITLE_FIELDS and not title and isinstance(value, str) and value.strip():
                title, title_source = value.strip(), "meta"
            elif names in ALIAS_FIELDS and not aliases:
                items = (value,) if isinstance(value, str) else value
                aliases = tuple(item for item in items if item.strip())
    if not title:
        for section in sections:
            if section.level == 1:
                title, title_source = section.title, "heading"
                break
    if not title:
        title, title_source = fallback_title, "fallback"

    return Document(text, state, front, body_start, tuple(sections), tuple(records), tuple(links),
                    tuple(notices), title, title_source, aliases)


# ---------------------------------------------------------------------------
# Field readers (meaning and filters belong to the layers above)
# ---------------------------------------------------------------------------


def read_field(doc: Document, names: "tuple[str, ...]") -> FieldRead:
    """Read the first front matter field called one of ``names`` (folded match).

    ``readable`` is False when the front matter that should hold the field is
    broken (unclosed or without a readable field), the field itself was
    skipped as unreadable, it is repeated with different values, or the block
    has a damaged line that could have been this field.
    """
    wanted = {fold(name) for name in names}
    if doc.front_state in (FRONT_UNCLOSED, FRONT_UNREADABLE):
        return FieldRead(False, None, False)
    front = doc.front
    if front is None:
        return FieldRead(False, None, True)
    for key, value in front.fields.items():
        if fold(key) in wanted:
            return FieldRead(True, value, not (front.conflicting_keys & wanted))
    if front.unreadable_keys & wanted:
        return FieldRead(True, None, False)
    return FieldRead(False, None, not front.damaged)


def read_visibility(doc: Document) -> FieldRead:
    """Raw visibility field. The value set and its meaning are decided by the callers."""
    return read_field(doc, VISIBILITY_FIELDS)


def read_status(doc: Document) -> FieldRead:
    """Raw status field (live, archived, retired...). Meaning is decided by the callers."""
    return read_field(doc, STATUS_FIELDS)


# ---------------------------------------------------------------------------
# Fenced code by line, and the managed instruction block
# ---------------------------------------------------------------------------
def code_lines(lines: "list[str]") -> "tuple[list[bool], bool]":
    """(per line: inside a fenced code block, fence lines included; the text
    ends inside an unclosed fence). The fence rule of :func:`parse`: a fence
    closes with the same character, at least as long, nothing else on the
    line; a backtick fence's info string has no backtick."""
    inside: list[bool] = []
    fence_char, fence_len = "", 0
    for raw in lines:
        line = raw[:-1] if raw.endswith("\r") else raw
        if fence_char:
            inside.append(True)
            stripped = line.strip(" \t")
            if stripped and stripped[0] == fence_char and not stripped.strip(fence_char) \
                    and len(stripped) >= fence_len:
                fence_char = ""
            continue
        m = _FENCE_OPEN.fullmatch(line) if line.lstrip(" \t")[:1] in ("`", "~") else None
        if m is not None and not (m[1][0] == "`" and "`" in m[2]):
            fence_char, fence_len = m[1][0], len(m[1])
            inside.append(True)
            continue
        inside.append(False)
    return inside, bool(fence_char)


# The managed block's marks: HTML comments carrying the block
# tag; the start mark carries the format version and the content's
# fingerprint. ``engine.setup.block`` writes and finds them.
MANAGED_START = re.compile(r"^<!-- " + re.escape(naming.BLOCK_TAG)
                           + r":inizio blocco(?: formato=(\d+))?(?: impronta=([0-9a-f]+))? -->[ \t]*$")
MANAGED_END = re.compile(r"^<!-- " + re.escape(naming.BLOCK_TAG) + r":fine blocco -->[ \t]*$")


# ---------------------------------------------------------------------------
# What a note is: visibility, state, conflict copy, person note. One
# definition for the index and the opening (moved here from ``index``: the opening may not load the index).
# ---------------------------------------------------------------------------


def canonical_value(value: str, table: Mapping[str, tuple[str, ...]]) -> Optional[str]:
    folded = " ".join(fold(value).split())
    for canonical, words in table.items():
        if folded in (fold(word) for word in words):
            return canonical
    return None


def _names_visibility(text: str) -> bool:
    """Does any line of ``text`` look like a visibility field (``key:``)?"""
    names = {fold(name) for name in VISIBILITY_FIELDS}
    for line in text.split("\n"):
        key, colon, _rest = line.partition(":")
        if colon and "".join(ch for ch in fold(key) if ch.isalnum()) in names:
            return True
    return False


def classify_visibility(doc: Document) -> tuple[str, bool]:
    """(visibility, suspect). Field absent: internal. Field unreadable,
    not a single value, or an unknown value: private and suspect ("when in
    doubt, close").

    A front matter that cannot be read (unclosed, no readable field, a
    damaged line) makes the field unreadable only when a line of the note
    looks like a visibility field: a note that opens with a ``---`` rule or
    carries nested metadata but says nothing about visibility is not hidden
    (tuning; the old rule hid such notes from every search)."""
    read = read_visibility(doc)
    if not read.readable:
        if not read.present and not _names_visibility(doc.text):
            return vault_words.VISIBILITY_INTERNAL, False
        return vault_words.VISIBILITY_PRIVATE, True
    names = {fold(name) for name in VISIBILITY_FIELDS}
    if doc.front is not None:
        given = [value for key, value in doc.front.fields.items() if fold(key) in names]
        if len(given) > 1:  # under two names (visibility + visibilita): they must agree
            meanings = {canonical_value(v, vault_words.VISIBILITY_WORDS) if isinstance(v, str) else None
                        for v in given}
            if len(meanings) > 1 or None in meanings:
                return vault_words.VISIBILITY_PRIVATE, True
    if not read.present:
        # Front matter is only a block whose first line is "---" (product
        # owner, 2026-12-09): a field elsewhere (after a blank line, in the
        # body) is text and does not close the note.
        return vault_words.VISIBILITY_INTERNAL, False
    value = read.text
    canonical = canonical_value(value, vault_words.VISIBILITY_WORDS) if value is not None else None
    if canonical is None:
        return vault_words.VISIBILITY_PRIVATE, True
    return canonical, False


def _words(text: str) -> tuple[str, ...]:
    return tuple(_lang.MESSAGE_LANGUAGE.tokenize(text))


def in_archive_folder(relpath: str) -> bool:
    """Does a folder on ``relpath`` (the file name excluded) name an archive?"""
    archive = {fold(word) for word in vault_words.ARCHIVE_FOLDER_WORDS}
    return any(archive.intersection(_words(part)) for part in relpath.split("/")[:-1])


def classify_state(doc: Document, relpath: str, visibility: str) -> tuple[str, bool]:
    """(state, conflict). Status is read from the folder and the metadata. Retired by metadata
    wins; archived when the folder,
    the status or the visibility says so. Conflict: an archive folder holds a
    note whose status explicitly says it is live."""
    folder = in_archive_folder(relpath)
    read = read_status(doc)
    meta = canonical_value(read.text, vault_words.STATUS_WORDS) if read.readable and read.text else None
    if meta == vault_words.STATUS_RETIRED:
        state = vault_words.STATUS_RETIRED
    elif folder or meta == vault_words.STATUS_ARCHIVED or visibility == vault_words.VISIBILITY_ARCHIVE:
        state = vault_words.STATUS_ARCHIVED
    else:
        state = vault_words.STATUS_LIVE
    return state, folder and meta == vault_words.STATUS_LIVE


def is_conflict_copy(name: str) -> bool:
    """A sync service's conflict copy (by its file name)."""
    folded = fold(name)
    return any(fragment in folded for fragment in vault_words.CONFLICT_COPY_FRAGMENTS)


def is_person_note(doc: Document) -> bool:
    """Does the note carry the person mark, a front matter field such as
    ``tipo: persona`` (the form is the author's choice)? The
    template ``Modelli/Persona.md`` carries it as a YAML comment
    (``# tipo: persona``): closed, so the template itself is no person note."""
    read = read_field(doc, vault_words.PERSON_FIELDS)
    if not read.readable or not isinstance(read.text, str):
        return False
    return fold(read.text.strip()) in {fold(value) for value in vault_words.PERSON_VALUES}


# ---------------------------------------------------------------------------
# Change marks
# ---------------------------------------------------------------------------
#
# The one format, recognised here and nowhere else:
#
#     **<label> <YYYY-MM-DD>**: <new text, with its link>
#
# Labels (folded: case and accents ignored) are in ``engine.lang.vault_words``:
# ``cambiato`` (decision), ``non più valido`` (fact), ``aggiornato``
# (research update), ``fonti in conflitto`` (sources disagree; the date may be
# left out). The colon may also sit inside the bold (``**cambiato
# 2026-12-09:**``). Placement:
#
# * at the end of the old line: the mark applies to that line;
# * alone on the next line (after indentation, ``>``, a list bullet or a task
#   box): the mark applies to the nearest non-blank line above it.
#
# Marks inside fenced code are not marks. One mark per line (the first).

_MARK_SPAN = re.compile(r"\*\*([^*\n]{1,80}?)\*\*")
_MARK_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_LINE_LEAD = re.compile(r"[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?")


def heading_text(line: str) -> Optional[str]:
    """The title of an ATX heading line, or None when ``line`` is not one."""
    match = _HEADING.fullmatch(line[:-1] if line.endswith("\r") else line)
    if match is None:
        return None
    return _strip_heading_closer((match[2] or "").strip(" \t")).strip(" \t")


def line_lead(line: str) -> str:
    """Indentation, quote markers, list bullet and task box at the start of
    ``line`` (what a mark alone on its line may follow)."""
    match = _LINE_LEAD.match(line)
    return line[: match.end()] if match else ""


def _mark_labels() -> "list[tuple[str, str]]":
    pairs = [(fold(label), kind) for kind, labels in vault_words.CHANGE_MARK_LABELS.items()
             for label in labels]
    return sorted(pairs, key=lambda pair: -len(pair[0]))  # longest first


_LABELS = _mark_labels()


@dataclass(frozen=True)
class ChangeMark:
    """A change mark in a text.

    ``line`` is the 1-based line of the statement the mark applies to (None
    when a mark alone on its line has no statement above it); ``mark_line``
    the line the mark is written on. ``statement`` is the old statement (the
    line's text before the mark, or the whole line above, without list
    bullet). ``new_text`` is what follows the mark. ``[mark_start, mark_end)``
    spans the mark to the end of its line.
    """

    kind: str
    date: Optional[_dt.date]
    date_text: str
    line: Optional[int]
    mark_line: int
    own_line: bool
    statement: str
    new_text: str
    mark_start: int
    mark_end: int


def _read_mark(inner: str) -> "Optional[tuple[str, Optional[_dt.date], str]]":
    """(kind, date, date text) when the bold text is a mark, else None."""
    folded = " ".join(fold(inner).split())
    if folded.endswith(":"):
        folded = folded[:-1].rstrip()
    for label, kind in _LABELS:
        if folded == label:
            return (kind, None, "") if kind == vault_words.MARK_CONFLICT else None
        if folded.startswith(label + " "):
            rest = folded[len(label) + 1:]
            match = _MARK_DATE.fullmatch(rest)
            if match is None:
                return None
            year, month, day = (int(part) for part in match.groups())
            return kind, _make_date(year, month, day), rest
    return None


def mark_kind(label: str) -> Optional[str]:
    """The kind of a change mark label in any accepted spelling, or None."""
    folded = " ".join(fold(label).split())
    return next((kind for known, kind in _LABELS if known == folded), None)


def change_marks(text: str) -> "tuple[ChangeMark, ...]":
    """Every change mark in ``text`` (normalised text, ``\\n`` line ends)."""
    marks: list[ChangeMark] = []
    lines = text.split("\n")
    offset = 0
    fence_char, fence_len = "", 0
    last_statement: Optional[tuple[int, str]] = None  # (line number, text) of last non-blank line
    for number, raw in enumerate(lines, 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        start_of_line = offset
        offset += len(raw) + 1
        stripped = line.strip(" \t")
        if fence_char:
            if stripped and stripped[0] == fence_char and not stripped.strip(fence_char) \
                    and len(stripped) >= fence_len:
                fence_char = ""
            continue
        fence = _FENCE_OPEN.fullmatch(line) if stripped[:1] in ("`", "~") else None
        if fence is not None and not (fence[1][0] == "`" and "`" in fence[2]):
            fence_char, fence_len = fence[1][0], len(fence[1])
            continue
        if not stripped:
            continue
        found = None
        for span in _MARK_SPAN.finditer(line):
            read = _read_mark(span[1])
            if read is not None:
                found = (span, read)
                break
        lead = _LINE_LEAD.match(line)
        content_start = lead.end() if lead else 0
        if found is None:
            last_statement = (number, line[content_start:].strip(" \t"))
            continue
        span, (kind, date, date_text) = found
        after = line[span.end():].lstrip(" \t")
        if after.startswith(":"):
            after = after[1:]
        new_text = after.strip(" \t")
        before = line[content_start:span.start()].strip(" \t")
        if before:
            statement_line: Optional[int] = number
            statement = before
            own_line = False
        else:
            statement_line = last_statement[0] if last_statement else None
            statement = last_statement[1] if last_statement else ""
            own_line = True
        marks.append(ChangeMark(kind, date, date_text, statement_line, number, own_line, statement,
                                new_text, start_of_line + span.start(), start_of_line + len(line)))
        if not own_line:
            last_statement = (number, before)
    return tuple(marks)


@dataclass(frozen=True)
class MarkSpan:
    """What a change mark replaces when the text is delivered: ``[start,
    end)`` runs from the statement line's start to the end of the mark's
    line (for a mark under a heading only the mark's line: the heading
    stays). ``lead`` is the statement line's indentation and bullet;
    ``heading`` the heading's title when the statement is a heading."""

    mark: ChangeMark
    start: int
    end: int
    lead: str
    heading: Optional[str]


def mark_spans(text: str) -> "tuple[MarkSpan, ...]":
    """The spans of every change mark of ``text`` that has a statement.
    Computed on a whole note, so fences and long lines are seen as they are."""
    starts = [0]
    for raw in text.split("\n")[:-1]:
        starts.append(starts[-1] + len(raw) + 1)
    lines = text.split("\n")

    def line_end(number: int) -> int:
        return starts[number - 1] + len(lines[number - 1])

    out = []
    for mark in change_marks(text):
        if mark.line is None:
            continue
        statement = lines[mark.line - 1]
        heading = heading_text(statement)
        if heading is not None:
            out.append(MarkSpan(mark, starts[mark.mark_line - 1], line_end(mark.mark_line), "", heading))
        else:
            last = mark.mark_line if mark.own_line else mark.line
            out.append(MarkSpan(mark, starts[mark.line - 1], line_end(last), line_lead(statement), None))
    return tuple(out)
