"""Session cards: ``Memoria/Sessioni.md`` (``memory.card``, layer 2).

One card per session. A card is a level 2 heading that starts with the date
and time the system stamped, then the card's hidden mark, then its sections::

    ## 9 dicembre 2026, 14:30 — Indice di ricerca (sessione 3f9a1c2e)
    <!-- scheda sessione=3f9a1c2e fuso=+01:00 -->

    ### Prossimo passo
    Provare la ricerca con le note di prova.

    ### Decisioni
    - Deciso da Ada: l'indice resta in SQLite.

* **Two heading forms.** Cards are written in the form above. Cards written
  before 2026-12-17 have ``## 2026-12-09 14:30 · Indice di ricerca · 3f9a1c2e``;
  they are read as they are (never rewritten), and a session's old card that
  is saved again comes back in the current form.

* **Owner.** A card belongs to a session through the session key's short
  prefix (``PREFIX_CHARS`` hex digits), shown at the end of the heading and
  kept in the hidden mark. The full key is never written to the vault, not
  even in the mark; this module never sees it. A card saved without a key is
  an *orphan card* (mark ``sessione=nessuna``, no prefix in the heading); it
  never takes the place of another card.
* **Time.** The heading shows the local wall time of the save; the hidden
  mark keeps the UTC offset, so the card's absolute time survives a time-zone
  change. "Future-dated" is decided on absolute time.
* **Writing** (:func:`save_card`): under the vault lock the file is read
  again; a session's card is replaced in place (only its bytes change), a new
  card goes on top (pure insertion: no other byte changes). Every write goes
  through ``fsio.Gate``. A card longer than ``card_cap`` is refused.
* **Reading**: :func:`parse`, :func:`top_card`,
  :func:`newest_card`, :func:`card_for`, :func:`open_cards`,
  :func:`future_cards`, :func:`age`, :func:`size_report`, :func:`warnings`.

Session keys and session records are ``engine.session`` (layer 3), which
validates a key and hands this module only the prefix. Which sessions are
open is known there too: readers that need open cards pass the open prefixes
(``session.open_prefixes``). The open-time rule itself is :func:`is_recent`
(one definition, used by ``session`` as well).

Words written into the file (title, section names, decision word, mark
words) are language data: ``engine.lang.card_words``.
"""

from __future__ import annotations

import datetime
import re
import secrets
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional

from engine import fsio, mdfile, paths, secretscan, settings
from engine.lang import card_words as words
from engine.settings import Notice

ROLE = "last_session"

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

INSERTED = "inserted"  # a new card on top
UPDATED = "updated"  # the session's own card, replaced in place

# Hex digits of the session key shown on a card (the key's prefix). A format
# constant, like ``session.KEY_HEX`` and ``paths.DIGEST_LENGTH``.
PREFIX_CHARS = 8  # boundaries: number-ok
PREFIX_PATTERN = "[0-9a-f]{%d}" % PREFIX_CHARS
_PREFIX = re.compile("^" + PREFIX_PATTERN + "$")

SEPARATOR = " · "  # between time, label and prefix in a heading of the former form
_HEADING_TIME_FORMAT = "%Y-%m-%d %H:%M"  # the former form's time
_MONTH_OF = {name.casefold(): number for number, name in enumerate(words.MONTHS, 1)}
_MONTH_NAMES = "|".join(re.escape(name) for name in words.MONTHS)

# Request fields (the card part of a save request).
FIELDS = ("label", "next_step", "done", "questions", "decisions", "reasons", "links")
_LIST_FIELDS = ("done", "questions", "reasons", "links")

_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2})(?:[ \t](.*))?$")  # the former form
_HEADING_NOW = re.compile(r"^## (?P<day>\d{1,2})[ \t]+(?P<month>\S+)[ \t]+(?P<year>\d{4})"
                          + re.escape(words.HEADING_TIME_SEPARATOR.rstrip()) + r"[ \t]*(?P<hour>\d{1,2}):(?P<minute>\d{2})"
                          + r"(?P<rest>(?:[ \t].*)?)$")
_SESSION_TAIL = re.compile(r"[ \t]*\(" + re.escape(words.HEADING_SESSION_WORD) + r"[ \t]+(?P<prefix>"
                           + PREFIX_PATTERN + r")\)[ \t]*$")
_LABEL_LEADS = (words.HEADING_LABEL_SEPARATOR.strip(), "–", "-")  # a hand-written card may use another dash
_MARK = re.compile(
    r"^<!--\s*" + re.escape(words.MARK_WORD)
    + r"\s+" + re.escape(words.MARK_SESSION) + r"=(?P<owner>\S+)"
    + r"(?:\s+" + re.escape(words.MARK_ID) + r"=(?P<id>" + PREFIX_PATTERN + r"))?"
    + r"\s+" + re.escape(words.MARK_OFFSET) + r"=(?P<offset>[+-]\d{2}:\d{2})\s*-->\s*$")
_CARD_ID = re.compile("^" + PREFIX_PATTERN + "$")
# The end mark, the last line of every card the engine writes: the card's
# owner again (key prefix, or "no session" and the orphan card's id).
_END = re.compile(
    r"^<!--\s*" + re.escape(words.MARK_END) + r"\s+" + re.escape(words.MARK_WORD)
    + r"\s+" + re.escape(words.MARK_SESSION) + r"=(?P<owner>\S+?)"
    + r"(?:\s+" + re.escape(words.MARK_ID) + r"=(?P<id>" + PREFIX_PATTERN + r"))?\s*-->\s*$")
# A line of request text that could pass for a card's start or end mark.
_MARK_LIKE = re.compile(r"<!--\s*(?:" + re.escape(words.MARK_END) + r"\s+)?" + re.escape(words.MARK_WORD) + r"\b",
                        re.IGNORECASE)
# A line that would read as a card heading if it stood at the start of a line.
_HEADING_LIKE = re.compile(r"^[ \t]*#{1,6}[ \t]+(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[ \t]+(?:" + _MONTH_NAMES
                           + r")[ \t]+\d{4})", re.IGNORECASE)
# Relative link targets break when the card moves to the archive.
_RELATIVE_LINK = re.compile(r"\]\(\s*<?\.{1,2}/")


# ---------------------------------------------------------------------------
# request
# ---------------------------------------------------------------------------
class CardError(Exception):
    """A card cannot be written; ``notice`` says why."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


@dataclass(frozen=True)
class Decision:
    text: str
    by: Optional[str] = None  # who decided (optional)


@dataclass(frozen=True)
class CardInput:
    """What a save says about the session. The time is not part of it: the
    system stamps it."""

    label: str = ""
    next_step: str = ""
    done: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    decisions: tuple[Decision, ...] = ()
    reasons: tuple[str, ...] = ()
    links: tuple[str, ...] = ()


def _invalid(name: str) -> CardError:
    return CardError(Notice("card.request_invalid", {"field": name}))


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise _invalid(name)
    return value


def _texts(value: Any, name: str) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, (list, tuple)):
        raise _invalid(name)
    return tuple(_text(item, f"{name}[{i}]") for i, item in enumerate(value))


def _decision(value: Any, name: str) -> Decision:
    if isinstance(value, str):
        return Decision(value)
    if not isinstance(value, Mapping):
        raise _invalid(name)
    for key in value:
        if key not in ("text", "by"):
            raise CardError(Notice("card.request_unknown_field", {"field": f"{name}.{key}"}))
    if "text" not in value:
        raise _invalid(name + ".text")
    by = value.get("by")
    if by is not None and not isinstance(by, str):
        raise _invalid(name + ".by")
    return Decision(_text(value["text"], name + ".text"), by or None)


def parse_request(data: Any) -> CardInput:
    """The card part of a save request (a JSON object). Fields, all optional:
    ``label`` (short, one line), ``next_step`` (text), ``done``,
    ``questions``, ``reasons``, ``links`` (lists of texts; a single text is a
    list of one), ``decisions`` (list of texts or ``{"text", "by"}``).
    Unknown fields (a time, for example) are refused: CardError."""
    if not isinstance(data, Mapping):
        raise _invalid("card")
    for key in data:
        if key not in FIELDS:
            raise CardError(Notice("card.request_unknown_field", {"field": str(key)}))
    decisions = data.get("decisions", ())
    if isinstance(decisions, (str, Mapping)):
        decisions = (decisions,)
    if not isinstance(decisions, (list, tuple)):
        raise _invalid("decisions")
    return CardInput(
        label=_text(data.get("label", ""), "label"),
        next_step=_text(data.get("next_step", ""), "next_step"),
        decisions=tuple(_decision(d, f"decisions[{i}]") for i, d in enumerate(decisions)),
        **{name: _texts(data.get(name, ()), name) for name in _LIST_FIELDS},
    )


# ---------------------------------------------------------------------------
# time
# ---------------------------------------------------------------------------
def aware(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """``now`` with a time zone: the current time in the local zone when
    None; a naive time is taken as local wall time."""
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc).astimezone()
    if now.tzinfo is None or now.utcoffset() is None:
        return now.astimezone()  # naive: local wall time
    return now


def _offset_text(offset: datetime.timedelta) -> str:
    minutes = int(offset.total_seconds() // 60)
    sign = "-" if minutes < 0 else "+"
    hours, mins = divmod(abs(minutes), 60)
    return f"{sign}{hours:02d}:{mins:02d}"


_OFFSET = re.compile(r"^(?P<sign>[+-])(?P<hours>\d{2}):(?P<mins>\d{2})$")


def _parse_offset(text: str) -> Optional[datetime.timedelta]:
    match = _OFFSET.match(text)
    if not match:
        return None
    sign = -1 if match["sign"] == "-" else 1
    hours, mins = int(match["hours"]), int(match["mins"])
    if hours > 23 or mins > 59:  # boundaries: number-ok (clock limits)
        return None
    return sign * datetime.timedelta(hours=hours, minutes=mins)


def open_window() -> datetime.timedelta:
    """How long a session (or an orphan card) stays open after its last
    event (24 hours)."""
    return datetime.timedelta(hours=settings.default("open_session_hours"))


def is_recent(when: datetime.datetime, now: datetime.datetime) -> bool:
    """The open rule, its one definition: ``when`` is newer than
    the open window. Session records (last event) and orphan cards (the
    card's own time) both use it. A time in the future counts as recent."""
    return aware(now) - when < open_window()


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def _clean(text: str, name: str, rel: str) -> str:
    problem = fsio.text_problem(text, rel)
    if problem is not None:
        raise CardError(problem)
    text = fsio.normalize_text(text).rstrip("\n")
    for line in text.split("\n"):
        if _HEADING_LIKE.match(line):
            raise CardError(Notice("card.heading_in_text", {"field": name}))
        if _MARK_LIKE.search(line):
            raise CardError(Notice("card.mark_in_text", {"field": name}))
    if _RELATIVE_LINK.search(text):
        raise CardError(Notice("card.link_relative", {"field": name}))
    return text


def _one_line(text: str, name: str, rel: str) -> str:
    text = _clean(text, name, rel).strip()
    if "\n" in text or len(text) > settings.default("card_label_max_chars"):
        raise CardError(Notice("card.label_invalid", {
            "field": name, "max": settings.default("card_label_max_chars")}))
    return text


def _item(text: str) -> list[str]:
    """A list item; continuation lines indented so no card line starts at
    column 0 except headings and the mark."""
    first, *rest = text.split("\n")
    return ["- " + first] + [("  " + line) if line else "" for line in rest]


def heading_time(when: datetime.datetime) -> str:
    """The date and time of a card heading: ``17 dicembre 2026, 14:30``
    (wall time; the offset is in the hidden mark)."""
    return (f"{when.day} {words.MONTHS[when.month - 1]} {when.year}"
            f"{words.HEADING_TIME_SEPARATOR}{when.hour:02d}:{when.minute:02d}")


def new_card_id() -> str:
    """A fresh id for an orphan card (same shape as a key prefix)."""
    return secrets.token_hex(PREFIX_CHARS // 2)


def render(card: CardInput, *, now: datetime.datetime, prefix: Optional[str] = None,
           card_id: Optional[str] = None) -> str:
    """The card's text (``\\n`` line ends, one final newline). CardError for
    text that cannot go into a card (NUL, a line that reads as a card
    heading, a relative link, a label of more than one line or too long, an
    empty card). The length limit is :func:`save_card`'s."""
    if prefix is not None and not _PREFIX.match(prefix):
        raise ValueError("not a session key prefix")
    if card_id is not None and (prefix is not None or not _CARD_ID.match(card_id)):
        raise ValueError("a card id is for orphan cards, in the prefix shape")
    rel = paths.ROLES[ROLE]
    when = aware(now)
    label = _one_line(card.label, "label", rel)
    heading = "## " + heading_time(when)
    if label:
        heading += words.HEADING_LABEL_SEPARATOR + label
    if prefix is not None:
        heading += f" ({words.HEADING_SESSION_WORD} {prefix})"
    owner = prefix if prefix is not None else words.MARK_NO_SESSION
    ident = f"{words.MARK_ID}={card_id} " if card_id is not None else ""
    mark = (f"<!-- {words.MARK_WORD} {words.MARK_SESSION}={owner} {ident}"
            f"{words.MARK_OFFSET}={_offset_text(when.utcoffset())} -->")
    sections: list[tuple[str, list[str]]] = []
    step = _clean(card.next_step, "next_step", rel)
    if step.strip():
        sections.append((words.SECTION_NEXT_STEP, step.split("\n")))
    lists = {name: [_clean(t, f"{name}[{i}]", rel) for i, t in enumerate(getattr(card, name))]
             for name in _LIST_FIELDS}
    decisions: list[str] = []
    for i, decision in enumerate(card.decisions):
        text = _clean(decision.text, f"decisions[{i}].text", rel)
        if not text.strip():
            continue
        lead = words.DECISION_WORD
        if decision.by is not None and decision.by.strip():
            by = _one_line(decision.by, f"decisions[{i}].by", rel)
            if ":" in by:  # the colon ends the name in the line
                raise CardError(Notice("card.label_invalid", {
                    "field": f"decisions[{i}].by", "max": settings.default("card_label_max_chars")}))
            lead += f" {words.DECISION_BY_WORD} {by}"
        decisions.append(f"{lead}: {text}")
    for title, items in ((words.SECTION_DONE, lists["done"]),
                         (words.SECTION_QUESTIONS, lists["questions"]),
                         (words.SECTION_DECISIONS, decisions),
                         (words.SECTION_REASONS, lists["reasons"]),
                         (words.SECTION_LINKS, lists["links"])):
        kept = [line for t in items if t.strip() for line in _item(t)]
        if kept:
            sections.append((title, kept))
    if not sections:
        raise CardError(Notice("card.empty", {}))
    lines = [heading, mark]
    for title, body in sections:
        lines += ["", "### " + title] + body
    lines += ["", _end_mark(prefix, card_id)]
    return "\n".join(lines) + "\n"


def _end_mark(prefix: Optional[str], card_id: Optional[str]) -> str:
    owner = prefix if prefix is not None else words.MARK_NO_SESSION
    ident = f" {words.MARK_ID}={card_id}" if prefix is None and card_id is not None else ""
    return f"<!-- {words.MARK_END} {words.MARK_WORD} {words.MARK_SESSION}={owner}{ident} -->"


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Card:
    """One card of the file. ``start``/``end`` delimit ``text`` in the
    normalised file text (``\\n`` endings, no mark). A card the engine
    wrote runs from its heading to its end mark (``ended``); text after the
    end mark belongs to no card. A card without its end mark (written by
    hand, or the mark was deleted) runs to the next card heading; blank
    lines after it are not part of it."""

    start: int
    end: int
    text: str
    local: datetime.datetime  # wall time shown in the heading (naive)
    offset: Optional[datetime.timedelta]  # from the hidden mark; None: no readable mark
    at: datetime.datetime  # absolute time (aware); local zone when there is no mark
    label: str
    prefix: Optional[str]  # None: orphan card
    card_id: Optional[str] = None  # orphan cards written by a save: their id in the mark
    ended: bool = False  # closed by its own end mark: the engine's card, which it may update

    @property
    def orphan(self) -> bool:
        return self.prefix is None

    @property
    def marked(self) -> bool:
        return self.offset is not None


@dataclass(frozen=True)
class Document:
    text: str  # normalised
    cards: tuple[Card, ...]

    @property
    def preamble_end(self) -> int:
        """Where the first card starts (end of text when there is none)."""
        return self.cards[0].start if self.cards else len(self.text)


def _heading_parts_now(rest: str, mark_prefix: Optional[str], marked: bool) -> tuple[str, Optional[str]]:
    """Label and owner of a heading in the current form (``rest``: what
    follows the time). A marked card's owner is its mark's; the bracketed
    prefix is then dropped from the label only when it is that owner."""
    rest = rest.strip()
    tail = _SESSION_TAIL.search(rest)
    body = rest[:tail.start()] if tail else rest
    shown = tail["prefix"] if tail else None

    def label_of(text: str) -> str:
        text = text.strip()
        for lead in _LABEL_LEADS:
            if text.startswith(lead):
                return text[len(lead):].strip()
        return text
    if marked:
        if shown is not None and shown != mark_prefix:
            return label_of(rest), mark_prefix
        return label_of(body), mark_prefix
    return label_of(body), shown


def _heading_start(line: str) -> Optional[tuple[datetime.datetime, str, bool]]:
    """(wall time, the rest after the time, current form?) of a card heading
    line in either form; None for any other line or an impossible time."""
    match = _HEADING_NOW.match(line)
    if match:
        month = _MONTH_OF.get(match["month"].casefold())
        if month is None:
            return None
        try:
            local = datetime.datetime(int(match["year"]), month, int(match["day"]),
                                      int(match["hour"]), int(match["minute"]))
        except ValueError:
            return None
        return local, match["rest"], True
    match = _HEADING.match(line)
    if match:
        try:
            local = datetime.datetime.strptime(match.group(1), _HEADING_TIME_FORMAT)
        except ValueError:
            return None
        return local, match.group(2) or "", False
    return None


def _heading_parts(rest: str, mark_prefix: Optional[str], marked: bool) -> tuple[str, Optional[str]]:
    """Label and owner of a heading in the former form."""
    rest = rest.strip()
    if rest.startswith(SEPARATOR.strip()):
        rest = rest[len(SEPARATOR.strip()):].strip()
    parts = rest.split(SEPARATOR) if rest else []
    if marked:
        if mark_prefix is not None and parts and parts[-1].strip() == mark_prefix:
            parts = parts[:-1]
        return SEPARATOR.join(parts).strip(), mark_prefix
    if parts and _PREFIX.match(parts[-1].strip()):
        return SEPARATOR.join(parts[:-1]).strip(), parts[-1].strip()
    return SEPARATOR.join(parts).strip(), None


def parse(text: str, *, fallback_tz: Optional[datetime.tzinfo] = None) -> Document:
    """Cards of a card file's text. A card starts at a card heading, in
    either form (``## 17 dicembre 2026, 14:30`` or ``## 2026-12-17 14:30``;
    not one inside a fenced code block), and runs to the next one.
    A card without a readable hidden mark (one written by hand) takes its
    owner from the heading and its time zone from ``fallback_tz``
    (default: this machine's)."""
    text = fsio.normalize_text(text)
    lines = text.split("\n")
    # Only real headings start a card: a heading-shaped line inside a fenced
    # code block is text (the fence rule is mdfile's, one definition).
    headings = {section.line for section in mdfile.parse(text).sections}
    starts: list[tuple[int, int, datetime.datetime, str, bool]] = []  # line no, offset, local, rest, form
    line_at: list[int] = []
    offset = 0
    for number, line in enumerate(lines):
        line_at.append(offset)
        found = _heading_start(line) if number + 1 in headings else None
        if found is not None:
            starts.append((number, offset) + found)
        offset += len(line) + 1
    cards: list[Card] = []
    for index, (number, start, local, rest, current_form) in enumerate(starts):
        last = starts[index + 1][0] if index + 1 < len(starts) else len(lines)
        end = starts[index + 1][1] if index + 1 < len(starts) else len(text)
        body = text[start:end].rstrip("\n")
        end = start + len(body) + (1 if start + len(body) < len(text) else 0)
        mark = _MARK.match(lines[number + 1]) if number + 1 < len(lines) else None
        tz_offset = _parse_offset(mark["offset"]) if mark else None
        card_id = mark["id"] if mark and tz_offset is not None else None
        mark_prefix: Optional[str] = None
        if mark and tz_offset is not None:
            owner = mark["owner"]
            mark_prefix = owner if _PREFIX.match(owner) else None
        label, prefix = (_heading_parts_now if current_form else _heading_parts)(
            rest, mark_prefix, tz_offset is not None)
        if tz_offset is not None:
            at = local.replace(tzinfo=datetime.timezone(tz_offset))
        else:
            zone = fallback_tz or datetime.datetime.now().astimezone().tzinfo
            at = local.replace(tzinfo=zone)
        ended = False
        if tz_offset is not None:  # only a card with its start mark can have its end mark
            owner = mark["owner"]
            for e in range(number + 2, last):
                closing = _END.match(lines[e])
                if closing and closing["owner"] == owner and closing["id"] == (card_id if prefix is None else None):
                    end = min(line_at[e] + len(lines[e]) + 1, len(text))
                    ended = True
                    break
        cards.append(Card(start, end, text[start:end], local, tz_offset, at, label, prefix,
                          card_id if prefix is None else None, ended))
    return Document(text, tuple(cards))


def load(gate: fsio.Gate) -> Optional[Document]:
    """The card file of the gate's vault; None when it does not exist.
    Raises ``fsio.Unreadable`` when it cannot be read as text."""
    try:
        return parse(gate.read(paths.ROLES[ROLE]).text)
    except FileNotFoundError:
        return None


def card_for(doc: Document, prefix: str) -> Optional[Card]:
    """The card of the session with this key prefix (the first, if a hand
    edit left two)."""
    return next((c for c in doc.cards if c.prefix == prefix), None)


def future_cards(doc: Document, now: Optional[datetime.datetime] = None) -> tuple[Card, ...]:
    """Cards dated after ``now`` (absolute time)."""
    moment = aware(now)
    return tuple(c for c in doc.cards if c.at > moment)


def top_card(doc: Document, now: Optional[datetime.datetime] = None) -> Optional[Card]:
    """The uppermost card that is not future-dated."""
    moment = aware(now)
    return next((c for c in doc.cards if c.at <= moment), None)


def newest_card(doc: Document, now: Optional[datetime.datetime] = None) -> Optional[Card]:
    """The card with the latest time that is not in the future (an updated
    card keeps its place in the file, so file order is not time order;
    on equal times the upper one)."""
    moment = aware(now)
    best: Optional[Card] = None
    for card in doc.cards:
        if card.at <= moment and (best is None or card.at > best.at):
            best = card
    return best


def age(card: Card, now: Optional[datetime.datetime] = None) -> datetime.timedelta:
    """How old a card is (negative for a future-dated card). For an orphan
    card this is the measure of "open"."""
    return aware(now) - card.at


def is_open(card: Card, open_prefixes: Iterable[str], now: Optional[datetime.datetime] = None) -> bool:
    """A card of an open session, or an orphan card written within the open
    window. A future-dated orphan card is not open: when it was written
    cannot be told, so it counts for the file's cap (it never moves and
    is warned about), instead of staying out of the count until its date."""
    if card.prefix is None:
        moment = aware(now)
        return card.at <= moment and is_recent(card.at, moment)
    return card.prefix in set(open_prefixes)


def open_cards(doc: Document, open_prefixes: Iterable[str],
               now: Optional[datetime.datetime] = None) -> tuple[Card, ...]:
    prefixes = frozenset(open_prefixes)
    return tuple(c for c in doc.cards if is_open(c, prefixes, now))


@dataclass(frozen=True)
class SizeReport:
    chars: int  # whole file (normalised text)
    open_chars: int  # cards of open sessions, not counted
    measured: int  # chars - open_chars
    cap: int  # last_session_cap

    @property
    def ratio(self) -> float:
        return self.measured / self.cap if self.cap else 0.0


def size_report(doc: Document, open_prefixes: Iterable[str],
                now: Optional[datetime.datetime] = None) -> SizeReport:
    """File size against its cap; open sessions' cards are not counted."""
    open_chars = sum(len(c.text) for c in open_cards(doc, open_prefixes, now))
    chars = len(doc.text)
    return SizeReport(chars, open_chars, chars - open_chars, settings.default("last_session_cap"))


def warnings(doc: Document, open_prefixes: Iterable[str],
             now: Optional[datetime.datetime] = None) -> tuple[Notice, ...]:
    """Future-dated cards and the size warning (early
    warning at ``prewarn_ratio``, archiving suggested above the cap)."""
    rel = paths.ROLES[ROLE]
    out = [Notice("card.future", {"path": rel, "when": heading_time(c.local)})
           for c in future_cards(doc, now)]
    out += [Notice("card.end_missing", {"path": rel, "owner": c.prefix or c.card_id or c.label})
            for c in doc.cards if c.marked and not c.ended]
    report = size_report(doc, open_prefixes, now)
    params = {"path": rel, "size": report.measured, "cap": report.cap}
    # with open cards the whole file is larger than what counts: say both
    suffix = ""
    if report.open_chars:
        params["total"], suffix = report.chars, "_open"
    if report.measured > report.cap:
        out.append(Notice("card.file_over_cap" + suffix, params))
    elif report.ratio >= settings.default("prewarn_ratio"):
        out.append(Notice("card.file_near_cap" + suffix, params))
    return tuple(out)


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Outcome:
    status: str  # WRITTEN, UNCHANGED, CONFLICT, ERROR
    relpath: str
    fingerprint: Optional[str] = None  # of the file after the call, when known
    notice: Optional[Notice] = None  # why, for CONFLICT and ERROR
    notices: tuple[Notice, ...] = ()  # informational
    action: Optional[str] = None  # INSERTED or UPDATED
    prefix: Optional[str] = None  # owner of the card; None: orphan card
    length: Optional[int] = None  # characters of the card
    preview: bool = False
    secrets: tuple[secretscan.Place, ...] = ()  # recognised secrets: field, line, kind, action
    card_id: Optional[str] = None  # the orphan card's id (None for a session's card)

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, UNCHANGED)

    @property
    def orphan(self) -> bool:
        return self.prefix is None


def _insert_at(text: str, at: int, card_text: str) -> str:
    """Insert a card at ``at`` (the start of the first card, or the end) as a
    pure insertion: no existing character changes."""
    before = text[:at]
    if not before:
        lead = ""
    elif before.endswith("\n\n"):
        lead = ""
    elif before.endswith("\n"):
        lead = "\n"
    else:
        lead = "\n\n"
    tail = "\n" if at < len(text) else ""  # a blank line before the next card
    return before + lead + card_text + tail + text[at:]


def apply(current: Optional[str], card_text: str, prefix: Optional[str], rel: str = "",
          card_id: Optional[str] = None) -> tuple[str, str]:
    """New file text and the action. ``current`` None: a new file (title +
    card). A session's card (or the orphan card with ``card_id``) is
    replaced in place; otherwise the card goes on top. CardError when two
    cards carry the owner (nothing is guessed)."""
    if current is None:
        return f"# {words.FILE_TITLE}\n\n" + card_text, INSERTED
    doc = parse(current)
    if prefix is not None or card_id is not None:
        if prefix is not None:
            mine = [c for c in doc.cards if c.prefix == prefix]
        else:
            mine = [c for c in doc.cards if c.prefix is None and c.card_id == card_id]
        if any(not c.ended for c in mine):  # no end mark: not a card the engine may change
            owner = prefix if prefix is not None else card_id
            raise CardError(Notice("card.end_missing", {"path": rel, "owner": owner}))
        if len(mine) > 1:
            owner = prefix if prefix is not None else card_id
            raise CardError(Notice("card.ambiguous", {"path": rel, "prefix": owner, "count": len(mine)}))
        if mine:
            old = mine[0]
            body_end = old.start + len(old.text.rstrip("\n"))
            return doc.text[:old.start] + card_text.rstrip("\n") + doc.text[body_end:], UPDATED
    return _insert_at(doc.text, doc.preamble_end, card_text), INSERTED


def _texts_of(content: CardInput) -> list[tuple[str, str]]:
    """(request field, text) of every text a card holds, in a fixed order."""
    pairs = [("label", content.label), ("next_step", content.next_step)]
    for name in _LIST_FIELDS:
        pairs += [(f"{name}[{i}]", text) for i, text in enumerate(getattr(content, name))]
    for i, decision in enumerate(content.decisions):
        pairs.append((f"decisions[{i}].text", decision.text))
        if decision.by is not None:
            pairs.append((f"decisions[{i}].by", decision.by))
    return pairs


def _with_texts(content: CardInput, texts: Iterable[str]) -> CardInput:
    """``content`` with its texts replaced, in :func:`_texts_of` order."""
    it = iter(texts)
    label, step = next(it), next(it)
    lists = {name: tuple(next(it) for _ in getattr(content, name)) for name in _LIST_FIELDS}
    decisions = []
    for decision in content.decisions:
        text = next(it)
        decisions.append(Decision(text, next(it) if decision.by is not None else None))
    return CardInput(label, step, decisions=tuple(decisions), **lists)


def save_card(gate: fsio.Gate, card: CardInput, *, prefix: Optional[str] = None,
              now: Optional[datetime.datetime] = None, open_prefixes: Iterable[str] = (),
              notices: Iterable[Notice] = (), preview: bool = False,
              cwd: Optional[str] = None, card_id: Optional[str] = None) -> Outcome:
    """Write the card of a session (``prefix``: the session key's prefix, from
    ``session``) or a new orphan card (``prefix`` None).

    Under the vault lock the file is read again and the card applied to what
    is there now (another writer's change is kept). Results: WRITTEN /
    UNCHANGED; CONFLICT when the lock is busy (``fsio.busy``) or the file
    kept changing under the lock; ERROR for a card that cannot be written
    (too long: ``card.too_long``; bad text; two cards of one session:
    ``card.ambiguous``) or a file that cannot be read. Nothing is written
    unless the result is WRITTEN. ``notices`` (for example the session's
    "unknown key") are passed through; the file's warnings (future cards,
    size) are added. ``preview`` takes no lock and writes nothing.

    Secrets: the card's texts pass ``secretscan.guard``
    (``cwd``: the caller's working folder; None counts as outside the
    vault). Filter on: masked and reported; off and from outside: refused
    (ERROR, ``secretscan.refused``, ``secrets`` say where), nothing written.

    An orphan card gets an id in its hidden mark (``card_id``, a fresh one
    when not given); saving again with that id updates the same card (a
    save run again on its input file never doubles its orphan card)."""
    rel = paths.ROLES[ROLE]
    given = tuple(notices)
    when = aware(now)
    pairs = _texts_of(card)
    problem = next((fsio.text_problem(t, rel) for _n, t in pairs if fsio.text_problem(t, rel)), None)
    if problem is not None:  # NUL or invalid text: refused before scanning
        return Outcome(ERROR, rel, notice=problem, notices=given, prefix=prefix, preview=preview)
    guarded = secretscan.guard(gate.root, pairs, cwd=cwd, path=rel, workspace=gate.workspace)
    if guarded.refused:
        return Outcome(ERROR, rel, notice=guarded.notices[-1], notices=given + guarded.notices[:-1],
                       prefix=prefix, preview=preview, secrets=guarded.places)
    given += guarded.notices
    card = _with_texts(card, guarded.texts)
    try:
        if prefix is None and card_id is None:
            card_id = new_card_id()
        card_text = render(card, now=when, prefix=prefix, card_id=card_id)
    except CardError as exc:
        return Outcome(ERROR, rel, notice=exc.notice, notices=given, prefix=prefix, preview=preview,
                       secrets=guarded.places)
    length, cap = len(card_text), settings.default("card_cap")
    base = Outcome(ERROR, rel, notices=given, prefix=prefix, length=length, preview=preview,
                   secrets=guarded.places, card_id=card_id)
    if length > cap:
        return replace(base, notice=Notice("card.too_long", {"length": length, "cap": cap}))
    owners = set(open_prefixes) | ({prefix} if prefix is not None else set())

    def attempt() -> Outcome:
        try:
            current = gate.read(rel)
        except FileNotFoundError:
            current = None
        except fsio.Unreadable as exc:
            return replace(base, notice=Notice("fsio.unreadable_" + exc.reason, {"path": rel}))
        except IsADirectoryError:
            return replace(base, notice=Notice("fsio.unreadable_os", {"path": rel}))
        try:
            new_text, action = apply(None if current is None else current.text, card_text, prefix, rel, card_id)
        except CardError as exc:
            return replace(base, notice=exc.notice)
        extra = warnings(parse(new_text), owners, when)
        if preview:
            same = current is not None and current.text == new_text
            return replace(base, status=UNCHANGED if same else WRITTEN, action=action,
                           fingerprint=fsio.fingerprint(new_text), notices=given + extra)
        if current is None:
            result = gate.create(rel, new_text)
        else:
            result = gate.write(rel, new_text, expected=current.fingerprint)
        return replace(base, status=result.status, fingerprint=result.fingerprint,
                       notice=result.notice, action=action if result.ok else None,
                       notices=given + result.notices + (extra if result.ok else ()))

    if preview:
        return attempt()
    outcome = base
    for _ in range(settings.default("card_write_attempts")):
        try:
            with gate.locked() as recovered:
                outcome = attempt()
        except fsio.Busy:
            return replace(base, status=CONFLICT, notice=Notice("fsio.busy", {"path": rel}))
        except OSError:
            return replace(base, notice=Notice("fsio.lock_failed", {"path": rel}))
        settled = tuple(r.notice for r in recovered if r.notice is not None)
        if settled:
            outcome = replace(outcome, notices=settled + outcome.notices)
        changed = outcome.notice is not None and outcome.notice.key in (
            "fsio.conflict_changed", "fsio.already_exists", "fsio.conflict_missing")
        if not (outcome.status == CONFLICT and changed):
            break  # changed under the lock by a writer that does not lock: read again
    return outcome


__all__ = [
    "CONFLICT", "ERROR", "INSERTED", "PREFIX_CHARS", "UNCHANGED", "UPDATED", "WRITTEN",
    "Card", "CardError", "CardInput", "Decision", "Document", "Outcome", "SizeReport",
    "age", "apply", "aware", "card_for", "heading_time", "future_cards", "is_open", "is_recent", "load", "newest_card",
    "open_cards", "open_window", "parse", "parse_request", "render", "save_card", "size_report",
    "top_card", "warnings",
]
