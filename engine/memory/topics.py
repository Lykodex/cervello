"""Open topics: ``Memoria/Argomenti-Aperti.md`` (``memory.topics``, layer 2).

Uses ``fsio``, ``mdfile``, ``secretscan`` (layer 1) and layer 0. The
commands (``topic``, ``save``) read the request, call
:func:`apply` (or :func:`add`, :func:`update`, :func:`close`) and print the
:class:`Result`. The message context reads with :func:`read`, :func:`short_view`,
:func:`stale` and :func:`size_level`; the archive with :func:`parse`.

File (words in ``engine.lang.topic_words``)::

    # Argomenti aperti

    ## In corso

    ### Migrazione del database
    <!-- argomento id=7f3a2c9e -->
    - Stato: prove in locale
    - Responsabile: Ada
    - Prossimo passo: provare PostgreSQL
    - Verificato: 2026-12-09
    - Domanda aperta: SQLite o PostgreSQL?
      - 2026-12-01: SQLite basta
      - 2026-12-05: serve PostgreSQL

    Free body: the current state, replaced as a whole by an update.

    ## In attesa

    ## Chiusi

    ### 2026-12-09 · Migrazione del database
    <!-- argomento id=7f3a2c9e -->
    Passati a PostgreSQL.

* The id in the hidden mark is the topic's fixed identity: renaming keeps it.
  A hand-written topic without a mark
  is found by its title and gets an id the first time the system rewrites it.
* An update rewrites only that topic's block; every other byte of the file
  stays as it was. The body given replaces the previous body (one body).
* Closing moves the topic to the closed section as a dated heading with a
  one-line summary: a dated record, so the archive can move
  closed topics. Open topics have undated headings and are never records.
* Size: the write goes through; from ``prewarn_ratio`` of ``open_topics_cap``
  a notice warns, above the cap it proposes archiving (hygiene
  warning, "at write time").

**Lines carried from archived cards.** When session cards go to the archive,
``memory.archive`` copies their next step and open questions into a section
of their own at the end of the file (:func:`add_carried`)::

    ## Dalle schede archiviate

    ### Prossimo passo · 2026-12-03 14:30 · Indice di ricerca · 3f9a1c2e
    Provare la ricerca con le note di prova.

    ### Domanda aperta · 2026-12-03 14:30 · Indice di ricerca · 3f9a1c2e
    - Serve anche l'inglese?

Each line is a level 3 heading (kind and the card heading it came from) and
the card's text, verbatim. The section is not a topic section: :func:`parse`
does not see it, so it counts nowhere as open work. :func:`carried` reads it;
the operations ``promote`` (the line becomes an open topic, in one write) and
``drop`` (a finished line goes) change it.
"""

from __future__ import annotations

import datetime
import re
import secrets as _random
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Optional

from engine import fsio, lang, mdfile, paths, secretscan, settings
from engine.lang import topic_words as W
from engine.settings import Notice

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

ROLE = "open_topics"

# Topic states: the section a topic sits in.
ACTIVE = "active"
WAITING = "waiting"
CLOSED = "closed"
OPEN_STATES = (ACTIVE, WAITING)

# Operations of :func:`apply`.
ADD = "add"
UPDATE = "update"
CLOSE = "close"
PROMOTE = "promote"  # a carried line becomes an open topic
DROP = "drop"  # a carried line goes

# Kinds of carried lines.
KIND_NEXT_STEP = "next_step"
KIND_QUESTION = "question"

# Required fields of an open topic, as request names.
REQUIRED = ("title", "status", "owner", "next_step", "verified")

# Hygiene levels of :func:`size_level`.
SIZE_OK = "ok"
SIZE_NEAR = "near"
SIZE_OVER = "over"

_SECTION_NAMES = {ACTIVE: W.SECTION_ACTIVE, WAITING: W.SECTION_WAITING, CLOSED: W.SECTION_CLOSED}
_FIELD_LABELS = {
    "status": W.FIELD_STATUS,
    "owner": W.FIELD_OWNER,
    "next_step": W.FIELD_NEXT_STEP,
    "verified": W.FIELD_VERIFIED,
    "question": W.FIELD_QUESTION,
}
_LABEL_FIELDS = {lang.fold(label): name for name, label in _FIELD_LABELS.items()}
_SECTION_STATES = {lang.fold(name): state for state, name in _SECTION_NAMES.items()}
_CARRIED_LABELS = {KIND_NEXT_STEP: W.CARRIED_NEXT_STEP, KIND_QUESTION: W.CARRIED_QUESTION}
_CARRIED_KINDS = {lang.fold(label): kind for kind, label in _CARRIED_LABELS.items()}

_MARK = re.compile(r"<!--\s*(?P<word>\S+)\s+(?P<attrs>[^>]*?)\s*-->")
_FIELD_LINE = re.compile(r"[-*+][ \t]+(?P<label>[^:\n]+?)[ \t]*:[ \t]*(?P<value>.*)")
_VIEW_LINE = re.compile(r"[ \t]+[-*+][ \t]+(?P<date>\d{4}-\d{1,2}-\d{1,2})[ \t]*:[ \t]*(?P<text>.*)")
_CLOSED_TITLE = re.compile(r"(?P<date>\d{4}-\d{1,2}-\d{1,2})[ \t]*[·:\-–—][ \t]*(?P<title>.*)")
_ISO_DATE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")
_LOW_HEADING = re.compile(r" {0,3}#{1,3}(?:[ \t]|$)")
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})")
_LIST_MARKER = re.compile(r"[-*+][ \t]+")


# ---------------------------------------------------------------------------
# model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class View:
    """One position of an open question, with its date."""

    date: datetime.date
    text: str


@dataclass(frozen=True)
class Question:
    """"Open question: A or B" with the dated positions."""

    text: str
    views: tuple[View, ...]


@dataclass(frozen=True)
class Topic:
    """One topic. ``start``/``end``: its block in the file text (heading to
    the next heading of the same or a higher level). Open topics carry the
    fields; a closed one carries ``closed_on`` and ``summary``."""

    id: Optional[str]
    title: str
    state: str  # ACTIVE, WAITING or CLOSED
    status: Optional[str] = None
    owner: Optional[str] = None
    next_step: Optional[str] = None
    verified: Optional[datetime.date] = None
    question: Optional[Question] = None
    body: str = ""
    closed_on: Optional[datetime.date] = None
    summary: str = ""
    start: int = 0
    end: int = 0
    line: int = 0

    @property
    def missing(self) -> tuple[str, ...]:
        """Required fields an open topic lacks (request names)."""
        if self.state == CLOSED:
            return ()
        return tuple(name for name in REQUIRED if not getattr(self, name))


@dataclass(frozen=True)
class TopicsFile:
    """A parsed topics file. ``sections``: state -> (start, end) of the first
    section of that state (heading included), when present."""

    text: str
    topics: tuple[Topic, ...]
    sections: Mapping[str, tuple[int, int]]
    exists: bool = True

    @property
    def open_topics(self) -> tuple[Topic, ...]:
        return tuple(t for t in self.topics if t.state in OPEN_STATES)

    @property
    def closed_topics(self) -> tuple[Topic, ...]:
        return tuple(t for t in self.topics if t.state == CLOSED)

    def by_id(self, topic_id: str, states: tuple[str, ...] = (ACTIVE, WAITING, CLOSED)) -> Optional[Topic]:
        return next((t for t in self.topics if t.id == topic_id and t.state in states), None)

    def by_title(self, title: str, states: tuple[str, ...] = OPEN_STATES) -> tuple[Topic, ...]:
        key = lang.fold(title.strip())
        return tuple(t for t in self.topics if t.state in states and lang.fold(t.title) == key)


@dataclass(frozen=True)
class Brief:
    """A topic in the opening's short view (title and next step
    stay when room runs out; ``stale`` = the "verify" mark)."""

    id: Optional[str]
    title: str
    state: str
    next_step: Optional[str]
    stale: bool


@dataclass(frozen=True)
class Carried:
    """A line copied from an archived session card (the carried section).

    ``kind``: KIND_NEXT_STEP, KIND_QUESTION, or None for a heading written by
    hand; ``source``: the heading of the card it came from; ``text``: the
    copied text as it stands (no final newline). ``start``/``end``: its block
    in the file text."""

    kind: Optional[str]
    source: str
    text: str
    start: int = 0
    end: int = 0

    @property
    def key(self) -> str:
        return carried_key(self.text)


@dataclass(frozen=True)
class Result:
    """Outcome of a topic operation.

    ``status``: written, unchanged, conflict or error (with ``preview``:
    what the call would do). ``paths``: in-vault paths written (or that would
    be). ``notice``: why, for conflict and error. ``notices``: informational.
    ``data``: ``id`` and ``state`` of the topic.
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
def _date(text: str) -> Optional[datetime.date]:
    if not _ISO_DATE.fullmatch(text.strip()):
        return None
    year, month, day = (int(p) for p in text.strip().split("-"))
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def _mark_id(line: str) -> Optional[str]:
    """The id of a topic mark line, or None when the line is not one."""
    match = _MARK.fullmatch(line.strip())
    if match is None or lang.fold(match["word"]) != lang.fold(W.MARK_WORD):
        return None
    for attr in match["attrs"].split():
        name, _, value = attr.partition("=")
        if lang.fold(name) == lang.fold(W.MARK_ID) and value:
            return value
    return None


def _parse_block(text: str, state: str, title: str, start: int, end: int, line: int) -> Topic:
    lines = text[start:end].split("\n")[1:]  # without the heading line
    values: dict[str, Any] = {}
    topic_id: Optional[str] = None
    views: list[View] = []
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    while i < len(lines):
        raw = lines[i]
        mark = _mark_id(raw)
        if mark is not None:
            topic_id = topic_id or mark
        elif "question" in values and _VIEW_LINE.fullmatch(raw):
            got = _VIEW_LINE.fullmatch(raw)
            when = _date(got["date"])
            if when is None:
                break
            views.append(View(when, got["text"].strip()))
        else:
            got = _FIELD_LINE.fullmatch(raw)
            name = _LABEL_FIELDS.get(lang.fold(got["label"])) if got else None
            if name is None or state == CLOSED:
                break
            values.setdefault(name, got["value"].strip())
        i += 1
    body = "\n".join(lines[i:]).strip("\n")
    body = body if body.strip() else ""
    if state == CLOSED:
        match = _CLOSED_TITLE.fullmatch(title)
        closed_on = _date(match["date"]) if match else None
        shown = match["title"].strip() if match and closed_on else title
        return Topic(topic_id, shown, CLOSED, closed_on=closed_on, summary=body,
                     start=start, end=end, line=line)
    question = None
    if values.get("question"):
        question = Question(values["question"], tuple(views))
    return Topic(topic_id, title, state,
                 status=values.get("status") or None, owner=values.get("owner") or None,
                 next_step=values.get("next_step") or None,
                 verified=_date(values.get("verified") or ""), question=question, body=body,
                 start=start, end=end, line=line)


def parse(text: str) -> TopicsFile:
    """Parse the topics file (normalised text: ``\\n``, no mark). Level 2
    headings named like the three sections (compared folded) hold the
    topics; each level 3 heading below one of them is a topic. Other
    sections and text are kept as they are and ignored."""
    doc = mdfile.parse(text)
    sections: dict[str, tuple[int, int]] = {}
    state_of: dict[int, str] = {}
    for index, section in enumerate(doc.sections):
        if section.level == 2:  # boundaries: number-ok (Markdown heading level)
            state = _SECTION_STATES.get(lang.fold(section.title))
            if state is not None:
                state_of[index] = state
                sections.setdefault(state, (section.start, section.end))
    topics = []
    for section in doc.sections:
        if section.level == 3 and section.parent in state_of:  # boundaries: number-ok
            topics.append(_parse_block(text, state_of[section.parent], section.title,
                                       section.start, section.end, section.line))
    return TopicsFile(text, tuple(topics), sections)


def _relpath() -> str:
    return paths.ROLES[ROLE]


def read(gate: fsio.Gate) -> TopicsFile:
    """The topics file of the vault (no lock). Missing: an empty file with
    ``exists`` False. Unreadable: :class:`fsio.Unreadable`."""
    try:
        current = gate.read(_relpath())
    except FileNotFoundError:
        return TopicsFile("", (), {}, exists=False)
    return parse(current.text)


def stale(topics: TopicsFile, today: datetime.date) -> tuple[Topic, ...]:
    """Open topics whose last check is older than ``stale_topic_days`` (or
    missing, or unreadable): they get the "verify" mark at the opening."""
    limit = settings.default("stale_topic_days")
    return tuple(t for t in topics.open_topics if t.verified is None or (today - t.verified).days > limit)


def short_view(topics: TopicsFile, today: datetime.date) -> tuple[Brief, ...]:
    """Every open topic's title and next step, running ones first, then
    waiting ones, in file order (what stays when the opening
    runs short of room; the past detail drops)."""
    old = {id(t) for t in stale(topics, today)}
    ordered = [t for t in topics.open_topics if t.state == ACTIVE] + \
              [t for t in topics.open_topics if t.state == WAITING]
    return tuple(Brief(t.id, t.title, t.state, t.next_step, id(t) in old) for t in ordered)


def size_level(chars: int) -> str:
    """Hygiene level of a topics file of ``chars`` characters."""
    cap = settings.default("open_topics_cap")
    if chars > cap:
        return SIZE_OVER
    if chars >= cap * settings.default("prewarn_ratio"):
        return SIZE_NEAR
    return SIZE_OK


def _size_notices(text: str) -> tuple[Notice, ...]:
    level = size_level(len(text))
    if level == SIZE_OK:
        return ()
    key = "topics.over_cap" if level == SIZE_OVER else "topics.near_cap"
    return (Notice(key, {"path": _relpath(), "size": len(text), "cap": settings.default("open_topics_cap")}),)


def carried_key(text: str) -> str:
    """Repeat key of a carried line: its words, folded, without the list
    marker in front. Two lines with the same key are the same line."""
    stripped = text.strip()
    marker = _LIST_MARKER.match(stripped)
    if marker is not None:
        stripped = stripped[marker.end():]
    return lang.fold(" ".join(stripped.split()))


def _carried_section(doc: mdfile.Document) -> Optional[int]:
    """Index of the carried section (the first level 2 heading so named)."""
    wanted = lang.fold(W.SECTION_CARRIED)
    return next((i for i, s in enumerate(doc.sections)
                 if s.level == 2 and lang.fold(s.title) == wanted), None)  # boundaries: number-ok


def carried(text: str) -> tuple[Carried, ...]:
    """The lines of the carried section, in file order (empty without one)."""
    doc = mdfile.parse(text)
    index = _carried_section(doc)
    if index is None:
        return ()
    out = []
    for section in doc.sections:
        if section.level != 3 or section.parent != index:  # boundaries: number-ok
            continue
        label, sep, source = section.title.partition(W.CLOSED_SEPARATOR)
        kind = _CARRIED_KINDS.get(lang.fold(label.strip())) if sep else None
        body = "\n".join(text[section.start:section.end].split("\n")[1:]).strip("\n")
        out.append(Carried(kind, source.strip() if kind else section.title, body.rstrip(),
                           section.start, section.end))
    return tuple(out)


def _render_carried(line: Carried) -> str:
    label = _CARRIED_LABELS.get(line.kind or "", W.CARRIED_NEXT_STEP)
    return f"### {label}{W.CLOSED_SEPARATOR}{line.source}\n{line.text.rstrip()}\n"


def add_carried(text: str, lines: Any) -> str:
    """``text`` with ``lines`` (:class:`Carried`, in order) added at the end of
    the carried section; the section is made at the end of the file when
    missing, the file from the template when empty. Nothing else changes."""
    blocks = [_render_carried(line) for line in lines]
    if not blocks:
        return text
    if not text.strip():
        text = _template()
    if _carried_section(mdfile.parse(text)) is None:
        text = _insert(text, len(text), f"## {W.SECTION_CARRIED}\n")
    for block in blocks:
        doc = mdfile.parse(text)
        text = _insert(text, doc.sections[_carried_section(doc)].end, block)
    return text


def _drop_carried(text: str, line: Carried) -> str:
    """``text`` without ``line``'s block; a section left empty goes too."""
    new = text[:line.start] + text[line.end:]
    doc = mdfile.parse(new)
    index = _carried_section(doc)
    if index is not None:
        section = doc.sections[index]
        rest = new[section.start:section.end].split("\n", 1)[1:]
        if not any(s.parent == index for s in doc.sections) and not "".join(rest).strip():
            new = new[:section.start] + new[section.end:]
    return new.rstrip("\n") + "\n" if new.endswith("\n\n") else new


# ---------------------------------------------------------------------------
# writing: rendering and splicing
# ---------------------------------------------------------------------------
def _template() -> str:
    parts = [f"# {W.FILE_TITLE}\n"] + [f"\n## {_SECTION_NAMES[s]}\n" for s in (ACTIVE, WAITING, CLOSED)]
    return "".join(parts)


def _mark(topic_id: str) -> str:
    return f"<!-- {W.MARK_WORD} {W.MARK_ID}={topic_id} -->"


def render(topic: Topic) -> str:
    """The block of a topic as the system writes it (ends with ``\\n``)."""
    if topic.state == CLOSED:
        heading = f"### {topic.closed_on.isoformat() if topic.closed_on else ''}{W.CLOSED_SEPARATOR}{topic.title}"
        return f"{heading}\n{_mark(topic.id or '')}\n{topic.summary}\n"
    lines = [f"### {topic.title}", _mark(topic.id or "")]
    for name in ("status", "owner", "next_step"):
        value = getattr(topic, name)
        if value:
            lines.append(f"- {_FIELD_LABELS[name]}: {value}")
    if topic.verified:
        lines.append(f"- {W.FIELD_VERIFIED}: {topic.verified.isoformat()}")
    if topic.question is not None:
        lines.append(f"- {W.FIELD_QUESTION}: {topic.question.text}")
        lines += [f"  - {v.date.isoformat()}: {v.text}" for v in topic.question.views]
    out = "\n".join(lines) + "\n"
    if topic.body:
        out += "\n" + topic.body + "\n"
    return out


def _ensure_sections(text: str) -> str:
    """``text`` with the three sections present (missing ones are added in
    their order: before the next present one, or at the end; the carried
    section stays last)."""
    if not text.strip():
        return _template()
    order = (ACTIVE, WAITING, CLOSED)
    for index, state in enumerate(order):
        sections = parse(text).sections
        if state in sections:
            continue
        later = [sections[s][0] for s in order[index + 1:] if s in sections]
        doc = mdfile.parse(text)
        carried_at = _carried_section(doc)
        if carried_at is not None:
            later.append(doc.sections[carried_at].start)
        block = f"## {_SECTION_NAMES[state]}\n"
        text = _insert(text, min(later) if later else len(text), block)
    return text


def _insert(text: str, pos: int, block: str) -> str:
    """Insert ``block`` at ``pos`` with one blank line before it and, when
    text follows, one after it."""
    before, after = text[:pos], text[pos:]
    if before and not before.endswith("\n"):
        before += "\n"
    if before and not before.endswith("\n\n"):
        before += "\n"
    if after:
        block += "\n"
    return before + block + after


def _replace(text: str, topic: Topic, block: str) -> str:
    tail = "\n" if topic.end < len(text) else ""
    return text[:topic.start] + block + tail + text[topic.end:]


def _remove(text: str, topic: Topic) -> str:
    return text[:topic.start] + text[topic.end:]


def _insert_topic(text: str, state: str, block: str) -> str:
    text = _ensure_sections(text)
    _start, end = parse(text).sections[state]
    return _insert(text, end, block)


# ---------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------
def _invalid(name: str) -> _Stop:
    return _Stop(ERROR, Notice("topics.request_invalid", {"field": name}))


def _check_fields(data: Any, allowed: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise _invalid("request")
    for name in data:
        if name not in allowed:
            raise _Stop(ERROR, Notice("topics.request_unknown_field", {"field": str(name)}))
    return data


def _line(data: Mapping[str, Any], name: str, *, required: bool) -> Optional[str]:
    """A one-line text field; None when absent and optional."""
    if name not in data or data[name] is None:
        if required:
            raise _invalid(name)
        return None
    value = data[name]
    if not isinstance(value, str) or not value.strip():
        raise _invalid(name)
    problem = fsio.text_problem(value, _relpath())
    if problem is not None:
        raise _Stop(ERROR, problem)
    if "\n" in value or "\r" in value:
        raise _Stop(ERROR, Notice("topics.one_line", {"field": name}))
    return value.strip()


def _body(data: Mapping[str, Any]) -> Optional[str]:
    if "body" not in data or data["body"] is None:
        return None
    value = data["body"]
    if not isinstance(value, str):
        raise _invalid("body")
    problem = fsio.text_problem(value, _relpath())
    if problem is not None:
        raise _Stop(ERROR, problem)
    value = fsio.normalize_text(value)
    fenced = False
    for raw in value.split("\n"):  # a heading of level 1-3 would cut the file's structure
        if _FENCE.match(raw):
            fenced = not fenced
        elif not fenced and _LOW_HEADING.match(raw):
            raise _Stop(ERROR, Notice("topics.request_invalid", {"field": "body"}))
    return value.strip("\n") if value.strip() else ""


def _state(data: Mapping[str, Any], default: Optional[str]) -> Optional[str]:
    value = data.get("state", default)
    if value is None:
        return None
    if value not in OPEN_STATES:
        raise _invalid("state")
    return value


def _question(data: Mapping[str, Any]) -> Any:
    """A Question, None to remove it, or ... when not in the request."""
    if "question" not in data:
        return ...
    value = data["question"]
    if value is None:
        return None
    _check_fields(value, ("text", "views"))
    text = _line(value, "text", required=True)
    views = value.get("views")
    if not isinstance(views, list) or len(views) < 2:  # "A or B": two positions at least
        raise _Stop(ERROR, Notice("topics.question_views", {}))
    out = []
    for index, item in enumerate(views):
        where = f"question.views[{index}]"
        if not isinstance(item, Mapping) or set(item) - {"date", "view"}:
            raise _invalid(where)
        when = item.get("date")
        if not isinstance(when, str) or _date(when) is None:
            raise _Stop(ERROR, Notice("topics.date_invalid", {"field": where + ".date"}))
        text_of = _line(item, "view", required=True)
        out.append(View(_date(when), text_of))
    return Question(text, tuple(out))


def _texts(topic: Topic) -> list[tuple[str, str]]:
    """(field, text) pairs a topic writes, for the secret rule."""
    out = [(name, getattr(topic, name)) for name in ("title", "status", "owner", "next_step", "body", "summary")
           if getattr(topic, name)]
    if topic.question is not None:
        out.append(("question.text", topic.question.text))
        out += [(f"question.views[{i}].view", v.text) for i, v in enumerate(topic.question.views)]
    return out


def _guard(gate: fsio.Gate, topic: Topic, cwd: Optional[str]) -> tuple[Topic, secretscan.Guarded]:
    pairs = _texts(topic)
    guarded = secretscan.guard(gate.root, pairs, cwd=cwd, path=_relpath(), workspace=gate.workspace)
    if guarded.refused:
        raise _Stop(ERROR, guarded.notices[-1], secrets=guarded.places, notices=guarded.notices[:-1])
    masked = dict(zip((name for name, _ in pairs), guarded.texts))
    question = topic.question
    if question is not None:
        question = Question(masked["question.text"],
                            tuple(View(v.date, masked[f"question.views[{i}].view"])
                                  for i, v in enumerate(question.views)))
    plain = {name: masked[name] for name in ("title", "status", "owner", "next_step", "body", "summary")
             if name in masked}
    return replace(topic, question=question, **plain), guarded


def _find_open(topics: TopicsFile, data: Mapping[str, Any]) -> tuple[Topic, str]:
    """The open topic a request names by ``id`` (or, without one, by
    ``title``), and the name shown in notices."""
    if data.get("id") is not None:
        wanted = data["id"]
        if not isinstance(wanted, str) or not wanted.strip():
            raise _invalid("id")
        found = topics.by_id(wanted.strip(), OPEN_STATES)
        shown = wanted.strip()
        closed = topics.by_id(shown, (CLOSED,))
    else:
        shown = _line(data, "title", required=True) or ""
        matches = topics.by_title(shown)
        if len(matches) > 1:
            raise _Stop(ERROR, Notice("topics.ambiguous", {"topic": shown, "path": _relpath()}))
        found = matches[0] if matches else None
        closed_matches = topics.by_title(shown, (CLOSED,))
        closed = closed_matches[0] if closed_matches else None
    if found is None:
        if closed is not None:
            raise _Stop(UNCHANGED, Notice("topics.already_closed", {"topic": shown, "path": _relpath()}),
                        id=closed.id, state=CLOSED)
        raise _Stop(ERROR, Notice("topics.not_found", {"topic": shown, "path": _relpath()}))
    return found, shown


def _new_id(topics: TopicsFile) -> str:
    taken = {t.id for t in topics.topics}
    while True:
        candidate = _random.token_hex(settings.default("record_code_chars") // 2)
        if candidate not in taken:
            return candidate


def _now(now: Optional[datetime.datetime]) -> datetime.datetime:
    return now if now is not None else datetime.datetime.now().astimezone()


# ---------------------------------------------------------------------------
# operations
# ---------------------------------------------------------------------------
def _same_content(a: Topic, b: Topic) -> bool:
    keys = ("title", "state", "status", "owner", "next_step", "question", "body")
    return all(getattr(a, k) == getattr(b, k) for k in keys)


def _plan_add(gate, data, cwd, today, topics: TopicsFile):
    _check_fields(data, ("op", "title", "status", "owner", "next_step", "state", "body", "question"))
    question = _question(data)
    wanted = Topic(None, _line(data, "title", required=True), _state(data, ACTIVE),
                   status=_line(data, "status", required=True), owner=_line(data, "owner", required=True),
                   next_step=_line(data, "next_step", required=True), verified=today,
                   question=None if question is ... else question, body=_body(data) or "")
    wanted, guarded = _guard(gate, wanted, cwd)
    same = topics.by_title(wanted.title)
    if same:
        if len(same) == 1 and _same_content(same[0], wanted):
            return topics.text, same[0], guarded, ()
        raise _Stop(CONFLICT, Notice("topics.title_exists", {"topic": wanted.title, "path": _relpath()}),
                    secrets=guarded.places, notices=guarded.notices)
    topic = replace(wanted, id=_new_id(topics))
    return _insert_topic(topics.text, topic.state, render(topic)), topic, guarded, ()


def _plan_update(gate, data, cwd, today, topics: TopicsFile):
    _check_fields(data, ("op", "id", "title", "status", "owner", "next_step", "state", "body", "question"))
    old, _shown = _find_open(topics, data)
    changes: dict[str, Any] = {}
    if data.get("id") is not None and data.get("title") is not None:
        changes["title"] = _line(data, "title", required=True)
    for name in ("status", "owner", "next_step"):
        value = _line(data, name, required=False)
        if value is not None:
            changes[name] = value
    body = _body(data)
    if body is not None:
        changes["body"] = body
    question = _question(data)
    if question is not ...:
        changes["question"] = question
    state = _state(data, None) or old.state
    new = replace(old, id=old.id or _new_id(topics), state=state, verified=today, **changes)
    new, guarded = _guard(gate, new, cwd)
    block = render(new)
    if state == old.state:
        text = _replace(topics.text, old, block)
    else:
        text = _insert_topic(_remove(topics.text, old), state, block)
    extra = ()
    if new.missing:
        extra = (Notice("topics.fields_missing",
                        {"topic": new.title, "path": _relpath(),
                         "fields": ", ".join(_FIELD_LABELS.get(name, W.FIELD_TITLE) for name in new.missing)}),)
    return text, new, guarded, extra


def _plan_close(gate, data, cwd, today, topics: TopicsFile):
    _check_fields(data, ("op", "id", "title", "summary"))
    summary = _line(data, "summary", required=True)
    old, _shown = _find_open(topics, data)
    closed = Topic(old.id or _new_id(topics), old.title, CLOSED, closed_on=today, summary=summary or "")
    closed, guarded = _guard(gate, closed, cwd)
    text = _insert_topic(_remove(topics.text, old), CLOSED, render(closed))
    return text, closed, guarded, ()


_NOTHING_GUARDED = secretscan.Guarded((), (), False, ())


def _item_ref(data: Mapping[str, Any]) -> tuple[str, str]:
    """(repeat key, name shown in notices) of the carried line a request
    names in ``item`` (its text as in the file; the list marker may go)."""
    value = data.get("item")
    if not isinstance(value, str) or not value.strip():
        raise _invalid("item")
    problem = fsio.text_problem(value, _relpath())
    if problem is not None:
        raise _Stop(ERROR, problem)
    first = value.strip().split("\n", 1)[0].strip()
    room = settings.default("card_label_max_chars")  # shown like a card label: one short line
    shown = first if len(first) <= room else first[:room].rstrip() + "…"
    return carried_key(value), shown


def _find_carried(topics: TopicsFile, data: Mapping[str, Any]) -> tuple[Optional[Carried], str]:
    key, shown = _item_ref(data)
    matches = [line for line in carried(topics.text) if line.key == key]
    if len(matches) > 1:
        raise _Stop(ERROR, Notice("topics.carried_ambiguous", {"item": shown, "path": _relpath()}))
    return (matches[0] if matches else None), shown


def _plan_promote(gate, data, cwd, today, topics: TopicsFile):
    """An ``add`` and the carried line's removal, in one write. Asked again
    once done (the line gone, the same topic there): unchanged."""
    _check_fields(data, ("op", "item", "title", "status", "owner", "next_step", "state", "body", "question"))
    line, shown = _find_carried(topics, data)
    asked = {name: value for name, value in data.items() if name != "item"}
    if line is None:
        text, topic, guarded, extra = _plan_add(gate, asked, cwd, today, topics)
        if text == topics.text:  # a repeated request: the topic is there already
            return text, topic, guarded, extra
        raise _Stop(ERROR, Notice("topics.carried_not_found", {"item": shown, "path": _relpath()}))
    return _plan_add(gate, asked, cwd, today, parse(_drop_carried(topics.text, line)))


def _plan_drop(gate, data, cwd, today, topics: TopicsFile):
    _check_fields(data, ("op", "item"))
    line, shown = _find_carried(topics, data)
    if line is None:  # informational: a repeated request finds it gone
        raise _Stop(UNCHANGED, Notice("topics.carried_absent", {"item": shown, "path": _relpath()}))
    return _drop_carried(topics.text, line), None, _NOTHING_GUARDED, ()


_PLANS = {ADD: _plan_add, UPDATE: _plan_update, CLOSE: _plan_close, PROMOTE: _plan_promote, DROP: _plan_drop}


def _run(gate: fsio.Gate, op: str, data: Any, *, cwd: Optional[str], now: Optional[datetime.datetime],
         preview: bool) -> Result:
    rel = _relpath()
    today = _now(now).date()

    def plan(current: Optional[fsio.TextFile]) -> Result:
        topics = parse(current.text) if current is not None else TopicsFile("", (), {}, exists=False)
        text, topic, guarded, extra = _PLANS[op](gate, data, cwd, today, topics)
        info = {"id": topic.id, "state": topic.state} if topic is not None else {}
        notices = guarded.notices + extra
        base = Result(UNCHANGED, (), None, notices, guarded.places, preview, info)
        if current is not None and fsio.normalize_text(text) == current.text:
            return base
        notices += _size_notices(text)
        if preview:
            return replace(base, status=WRITTEN, paths=(rel,), notices=notices)
        written = gate.write(rel, text, expected=current.fingerprint if current else None,
                             create_only=current is None)
        if not written.ok:
            return replace(base, status=written.status, notice=written.notice,
                           notices=notices + written.notices)
        return replace(base, status=written.status, paths=(rel,) if written.status == WRITTEN else (),
                       notices=notices + written.notices)

    def current_file() -> Optional[fsio.TextFile]:
        try:
            return gate.read(rel)
        except FileNotFoundError:
            return None

    try:
        if op not in _PLANS:
            raise _Stop(ERROR, Notice("topics.op_invalid", {"op": str(op)}))
        if preview:  # nothing is written and no lock is taken
            return plan(current_file())
        extra: tuple[Notice, ...] = ()
        for _attempt in range(settings.default("card_write_attempts")):
            with gate.locked() as recovered:
                result = plan(current_file())
            extra += tuple(r.notice for r in recovered if r.notice is not None)
            # changed under the lock by a writer that does not lock (Obsidian):
            # read again and apply to what is there now, as for the card file
            if not (result.status == CONFLICT and result.notice is not None and result.notice.key in (
                    "fsio.conflict_changed", "fsio.already_exists", "fsio.conflict_missing")):
                break
        return replace(result, notices=extra + result.notices) if extra else result
    except _Stop as stop:
        notices = tuple(stop.data.pop("notices", ()))
        places = tuple(stop.data.pop("secrets", ()))
        if stop.status == UNCHANGED:  # informational, not a reason
            return Result(UNCHANGED, (), None, notices + (stop.notice,), places, preview, stop.data)
        return Result(stop.status, (), stop.notice, notices, places, preview, stop.data)
    except fsio.Unreadable as exc:
        return Result(ERROR, (), Notice(exc.notice.key, {"path": rel}), preview=preview)
    except fsio.Busy:
        return Result(CONFLICT, (), Notice("fsio.busy", {"path": rel}), preview=preview)
    except OSError:
        return Result(ERROR, (), Notice("fsio.lock_failed", {"path": rel}), preview=preview)


def add(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
        now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Add an open topic.

    Request: ``title``, ``status``, ``owner``, ``next_step`` (one line each,
    required); ``state`` (``active``, default, or ``waiting``); ``body``
    (free text, no heading of level 1-3); ``question`` (``{"text",
    "views": [{"date": "YYYY-MM-DD", "view"}, ...]}``, two views at least).
    The system writes the id and the check date (``now``'s date; ``now``
    is an aware local time, default the current one). An open topic with the
    same title and the same content: unchanged (a repeated save adds nothing);
    with other content: conflict."""
    return _run(gate, ADD, request, cwd=cwd, now=now, preview=preview)


def update(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
           now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Update an open topic named by ``id`` (then ``title`` renames it) or,
    without an id, by ``title``. Fields given replace the old ones: ``body``
    replaces the whole previous body; ``question: null`` removes the open
    question; ``state`` moves the topic between running and waiting. The
    check date becomes today's. Only this topic's block changes."""
    return _run(gate, UPDATE, request, cwd=cwd, now=now, preview=preview)


def close(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
          now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Close an open topic (``id`` or ``title``) with a one-line ``summary``:
    it moves to the closed section as ``### <date> · <title>``. Closing a
    closed topic again: unchanged (``topics.already_closed``)."""
    return _run(gate, CLOSE, request, cwd=cwd, now=now, preview=preview)


def promote(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
            now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Turn a carried line into an open topic: ``item`` (the line's text as in
    the file) and the fields of :func:`add`. The topic is added and the line
    leaves the carried section in one write."""
    return _run(gate, PROMOTE, request, cwd=cwd, now=now, preview=preview)


def drop(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
         now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Take a carried line (``item``) out of the carried section; a line that
    is not there: unchanged (``topics.carried_absent``)."""
    return _run(gate, DROP, request, cwd=cwd, now=now, preview=preview)


def apply(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
          now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """One request with ``op`` (``add``, ``update``, ``close``, ``promote``,
    ``drop``) and that operation's fields; for the ``topic`` and ``save``
    commands."""
    op = request.get("op") if isinstance(request, Mapping) else None
    return _run(gate, op if isinstance(op, str) else str(op), request, cwd=cwd, now=now, preview=preview)
