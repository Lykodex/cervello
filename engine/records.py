"""Work receipts, their views and lesson candidates (``records``, layer 2).

Uses ``fsio``, ``mdfile``, ``secretscan`` (layer 1) and layer 0. The
commands (``record``, ``lesson``, ``digest``, ``save``)
read the request, call these functions and print the :class:`Result`.
Every write goes through the gate, under the vault lock.

**Receipt** (:func:`write_receipt`): one file per finished piece of work,
``receipts/<date>-<slug>-<code>.md``; ``code`` comes from the event id, so
two copies of a vault that write receipts offline never pick the same name. Front matter, one
``key: <JSON value>`` per line, then the label as a
heading and the summary as the body::

    ---
    format_version: 1
    event_id: "evt-42"
    created: "2026-12-09T14:03:22+01:00"
    client: "claude-code"
    session_prefix: "a1b2c3"
    label: "Migrazione database"
    lesson: "Prima di migrare, fare una copia."
    lesson_none_reason: ""
    sources: ["notes/Progetto.md"]
    links: ["https://example.org/guida"]
    checksum: "<sha256 of the file without this line>"
    ---
    # Migrazione database

    Fatto: ... Verificato: ... Resta: ...

``created`` never changes: a receipt is written once (create only). The
``checksum`` seals the file: a receipt (or a view) whose content no longer
matches it was changed by hand. Line endings are not part of it.

**Views** under ``viste/``: ``viste/<date>.md`` (that day's receipts) and
``viste/Risultati.md`` (one line per day), sealed the same way. They are
rebuilt from the receipts after every receipt write and by
:func:`rebuild_views`; a view changed by hand is never overwritten
(``records.view_edited``).

**Lesson candidates** (``Memoria/Lezioni-Candidate.md``; :func:`add_lesson`,
:func:`lessons`): lesson, source, scope. A later receipt of the same session
(same non-empty key prefix) that cites the candidate's source among its
sources or links closes it.

**Recent receipts** (:func:`digest`): machine-readable, newest first.

Statuses are the four of ``fsio``; with ``preview`` nothing is written and no
lock is taken. The secret rule of ``notes`` applies (``secretscan.guard``).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional

from engine import formats, fsio, lang, mdfile, paths, secretscan, settings
from engine.lang import record_words as W
from engine.settings import Notice

WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

RECEIPTS_ROLE = "receipts_dir"
VIEWS_ROLE = "views_dir"
LESSONS_ROLE = "lesson_candidates"

VIEW_DAY = "day"
VIEW_RESULTS = "results"

LESSON_OPEN = "open"
LESSON_CLOSED = "closed"

CHECKSUM_FIELD = "checksum"
VIEW_FIELD = "view"
_SUFFIX = ".md"
_FENCE = "---"

# Content fields of a receipt, in file order.
RECEIPT_FIELDS = ("event_id", "created", "client", "session_prefix", "label", "lesson",
                  "lesson_none_reason", "sources", "links")
_REQUEST_FIELDS = ("event_id", "label", "summary", "lesson", "lesson_none_reason", "sources", "links",
                   "client", "session_prefix")

_NAME = re.compile(r"(?P<date>\d{4}-\d{2}-\d{2})-(?:(?P<slug>[a-z0-9-]*)-)?(?P<code>[0-9a-f]+)\.md")
_DATE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.md")
# The session key prefix: 8 hex digits (``memory.card.PREFIX_CHARS``; a format
# constant there, which this layer 2 module may not import; a test keeps the
# two equal). A full key never matches, so it can never reach the vault.
_PREFIX = re.compile(r"[0-9a-f]{8}")
_CONTROL = re.compile(r"[\x00-\x20\x7f]")
_MARK = re.compile(r"<!--\s*(?P<word>\S+)\s+(?P<attrs>[^>]*?)\s*-->")
_FIELD_LINE = re.compile(r"[-*+][ \t]+(?P<label>[^:\n]+?)[ \t]*:[ \t]*(?P<value>.*)")


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Result:
    """Outcome of a write.

    ``status``: written, unchanged, conflict or error (with ``preview``:
    what the call would do); for a receipt, the receipt file's status.
    ``paths``: in-vault paths written (or that would be). ``notice``: why,
    for conflict and error. ``notices``: informational. ``data``: details
    (``receipt``, ``event_id``, ``closed_lessons``; ``id`` of a candidate).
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


def _stopped(stop: _Stop, preview: bool) -> Result:
    notices = tuple(stop.data.pop("notices", ()))
    places = tuple(stop.data.pop("secrets", ()))
    return Result(stop.status, (), stop.notice, notices, places, preview, stop.data)


def _locked(gate: fsio.Gate, preview: bool, work, rel: str) -> Result:
    """Run ``work()`` under the vault lock (without it for a preview);
    ``rel`` names the file a busy or failed lock is reported for."""
    try:
        if preview:
            return work()
        with gate.locked() as recovered:
            result = work()
        extra = tuple(r.notice for r in recovered if r.notice is not None)
        return replace(result, notices=extra + result.notices) if extra else result
    except _Stop as stop:
        return _stopped(stop, preview)
    except fsio.Busy:
        return Result(CONFLICT, (), Notice("fsio.busy", {"path": rel}), preview=preview)
    except OSError:
        return Result(ERROR, (), Notice("fsio.lock_failed", {"path": rel}), preview=preview)


# ---------------------------------------------------------------------------
# sealed files: front matter of ``key: <JSON>`` lines and a checksum
# ---------------------------------------------------------------------------
def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _front(pairs: Iterable[tuple[str, Any]], version: int) -> list[str]:
    lines = [_FENCE, f"{formats.VERSION_FIELD}: {version}"]
    lines += [f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in pairs]
    return lines


def _seal(front: list[str], body: str) -> str:
    """The file text: front matter lines, the checksum line, the body. The
    checksum is the SHA-256 of the text without its own line."""
    unsealed = "\n".join(front + [_FENCE]) + "\n" + body
    line = f"{CHECKSUM_FIELD}: {json.dumps(_digest(unsealed))}"
    return "\n".join(front + [line, _FENCE]) + "\n" + body


@dataclass(frozen=True)
class _Sealed:
    fields: dict[str, Any]
    body: str
    sealed: bool  # the checksum is there and matches
    readable: bool  # front matter in our form


def _open_sealed(text: str) -> _Sealed:
    """Read a sealed file (normalised text). Never raises."""
    lines = text.split("\n")
    if not lines or lines[0] != _FENCE or _FENCE not in lines[1:]:
        return _Sealed({}, text, False, False)
    close = lines.index(_FENCE, 1)
    fields: dict[str, Any] = {}
    checksum_at = None
    readable = True
    for index in range(1, close):
        key, sep, raw = lines[index].partition(": ")
        if not sep:
            readable = False
            continue
        try:
            value = json.loads(raw)
        except ValueError:
            readable = False
            continue
        if key == CHECKSUM_FIELD:
            checksum_at = index
        fields.setdefault(key, value)
    body = "\n".join(lines[close + 1:])
    sealed = False
    if checksum_at is not None and isinstance(fields.get(CHECKSUM_FIELD), str):
        unsealed = "\n".join(lines[:checksum_at] + lines[checksum_at + 1:])
        sealed = _digest(unsealed) == fields[CHECKSUM_FIELD]
    return _Sealed(fields, body, sealed, readable)


# ---------------------------------------------------------------------------
# receipts: model and reading
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Receipt:
    """A receipt as read back. ``edited``: it no longer matches its checksum
    (changed by hand, or not written by the system); its fields are then a
    best effort. ``readable`` False: not a receipt in our form at all (or a
    newer format)."""

    path: str
    event_id: str = ""
    created: Optional[datetime.datetime] = None
    client: str = ""
    session_prefix: str = ""
    label: str = ""
    summary: str = ""
    lesson: str = ""
    lesson_none_reason: str = ""
    sources: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    edited: bool = False
    readable: bool = True

    def content(self) -> dict[str, Any]:
        """What "same content" compares: every field but the
        creation time."""
        return {"event_id": self.event_id, "client": self.client, "session_prefix": self.session_prefix,
                "label": self.label, "summary": self.summary, "lesson": self.lesson,
                "lesson_none_reason": self.lesson_none_reason, "sources": list(self.sources),
                "links": list(self.links)}

    def as_json(self) -> dict[str, Any]:
        """The machine output of :func:`digest` (JSON-ready)."""
        out: dict[str, Any] = {"path": self.path, "readable": self.readable}
        if not self.readable:
            return out
        out.update(self.content())
        out["created"] = self.created.isoformat() if self.created else None
        out["edited"] = self.edited
        return out


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _texts(value: Any) -> tuple[str, ...]:
    return tuple(v for v in value if isinstance(v, str)) if isinstance(value, list) else ()


def _when(value: Any) -> Optional[datetime.datetime]:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def parse_receipt(rel: str, text: str) -> Receipt:
    """A receipt from its normalised text."""
    got = _open_sealed(text)
    version = formats.check(formats.RECEIPT_META, got.fields)
    if not got.readable or version not in (formats.OK, formats.OLDER):
        return Receipt(rel, readable=False)
    body = got.body
    summary = body
    if body.startswith("# "):  # the label heading, then one blank line
        _heading, _, summary = body.partition("\n")
        summary = summary[1:] if summary.startswith("\n") else summary
    summary = summary[:-1] if summary.endswith("\n") else summary
    f = got.fields
    return Receipt(rel, _text(f.get("event_id")), _when(f.get("created")), _text(f.get("client")),
                   _text(f.get("session_prefix")), _text(f.get("label")), summary, _text(f.get("lesson")),
                   _text(f.get("lesson_none_reason")), _texts(f.get("sources")), _texts(f.get("links")),
                   edited=not got.sealed, readable=True)


def render_receipt(receipt: Receipt) -> str:
    """The text of a receipt as the system writes it."""
    created = receipt.created.isoformat(timespec="seconds") if receipt.created else ""
    pairs = [("event_id", receipt.event_id), ("created", created), ("client", receipt.client),
             ("session_prefix", receipt.session_prefix), ("label", receipt.label), ("lesson", receipt.lesson),
             ("lesson_none_reason", receipt.lesson_none_reason), ("sources", list(receipt.sources)),
             ("links", list(receipt.links))]
    body = f"# {receipt.label}\n\n{receipt.summary}\n"
    return _seal(_front(pairs, formats.RECEIPT_META.version), body)


def _dir_rel(role: str) -> str:
    return paths.ROLES[role]


def _list(gate: fsio.Gate, role: str) -> list[str]:
    """Names of the Markdown files directly in a role folder (none when it
    is missing, unreadable, or reached through a link that leads out)."""
    folder = paths.from_vault_relpath(gate.root, _dir_rel(role))
    if not paths.resolves_inside(gate.root, folder):
        return []
    try:
        with os.scandir(folder) as entries:
            return sorted(unicodedata.normalize("NFC", e.name) for e in entries
                          if e.name.endswith(_SUFFIX) and not e.name.startswith(".")
                          and e.is_file())
    except OSError:
        return []


def _read_receipt(gate: fsio.Gate, name: str) -> Receipt:
    rel = f"{_dir_rel(RECEIPTS_ROLE)}/{name}"
    try:
        return parse_receipt(rel, gate.read(rel).text)
    except (OSError, fsio.Unreadable, ValueError):
        return Receipt(rel, readable=False)


# ---------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------
def _invalid(name: str) -> _Stop:
    return _Stop(ERROR, Notice("records.request_invalid", {"field": name}))


def _check_fields(data: Any, allowed: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise _invalid("request")
    for name in data:
        if name not in allowed:
            raise _Stop(ERROR, Notice("records.request_unknown_field", {"field": str(name)}))
    return data


def _string(data: Mapping[str, Any], name: str, *, required: bool, one_line: bool, where: str = "") -> str:
    """A text field ('' when absent and optional), normalised to ``\\n``."""
    shown = where or name
    value = data.get(name)
    if value is None:
        if required:
            raise _invalid(shown)
        return ""
    if not isinstance(value, str):
        raise _invalid(shown)
    problem = fsio.text_problem(value, shown)
    if problem is not None:
        raise _Stop(ERROR, problem)
    value = fsio.normalize_text(value)
    if one_line and "\n" in value:
        raise _Stop(ERROR, Notice("records.one_line", {"field": shown}))
    value = value.strip() if one_line else (value.strip("\n") if value.strip() else "")
    if required and not value:
        raise _invalid(shown)
    return value


def _string_list(data: Mapping[str, Any], name: str) -> list[str]:
    value = data.get(name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _invalid(name)
    return [_string({"v": item}, "v", required=True, one_line=True, where=f"{name}[{i}]")
            for i, item in enumerate(value)]


def _prefix(data: Mapping[str, Any]) -> str:
    """The session key prefix ('' for a save without a key). The caller
    passes the prefix of the key (the full key is never written
    to the vault; a full key is refused here)."""
    value = _string(data, "session_prefix", required=False, one_line=True).lower()
    if value and not _PREFIX.fullmatch(value):
        raise _invalid("session_prefix")
    return value


def _source(gate: fsio.Gate, given: str) -> str:
    """Stored in-vault path of an existing vault file."""
    try:
        rel, target = gate.resolve(given)
    except (ValueError, TypeError):
        raise _Stop(ERROR, Notice("records.source_invalid", {"source": given})) from None
    if paths.is_reserved_relpath(rel) or not paths.resolves_inside(gate.root, target):
        raise _Stop(ERROR, Notice("records.source_invalid", {"source": given}))
    if not os.path.isfile(target):
        raise _Stop(ERROR, Notice("records.source_missing", {"source": given}))
    return rel


def _link(given: str) -> str:
    """An http or https address."""
    try:
        parts = urllib.parse.urlsplit(given)
    except ValueError:
        parts = None
    if parts is None or parts.scheme.lower() not in ("http", "https") or not parts.netloc \
            or _CONTROL.search(given):
        raise _Stop(ERROR, Notice("records.link_invalid", {"link": given}))
    return given


def _unique(items: Iterable[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return tuple(seen)


def _now(now: Optional[datetime.datetime]) -> datetime.datetime:
    """Aware local time; ``now`` is the caller's (tests), else the clock's."""
    when = now if now is not None else datetime.datetime.now().astimezone()
    if when.tzinfo is None:
        when = when.astimezone()
    return when.replace(microsecond=0)


_SLUG_TABLE = str.maketrans({k: v for k, v in W.SLUG_LETTERS.items() if len(k) == 1})


def cut_at_word(text: str, limit: int, *, separator: str = " ") -> str:
    """At most ``limit`` characters, never ending inside a word: a cut that
    falls in a word goes back to the separator before it (a single word
    longer than the limit is cut where the limit falls)."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != separator and separator in cut:
        cut = cut[:cut.rindex(separator)]
    return cut.rstrip(separator + " ")


def slug(label: str) -> str:
    """File-name part of a label: ``a-z0-9`` and dashes, at most
    ``receipt_slug_max_chars``. Every letter keeps a spelling: folded
    (case, accents: ``è`` -> ``e``), letters of their own spelled out
    (``ı`` -> ``i``, ``ł`` -> ``l``, ``æ`` -> ``ae``; ``W.SLUG_LETTERS``),
    the rest by compatibility decomposition without marks."""
    folded = lang.fold(label).translate(_SLUG_TABLE)
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", folded) if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    text = cut_at_word(text, settings.default("receipt_slug_max_chars"), separator="-")
    return text or W.RECEIPT_DEFAULT_SLUG


def _event_code(event_id: str) -> str:
    return _digest(event_id)


def _receipt_name(created: datetime.datetime, label: str, event_id: str, long: bool = False) -> str:
    chars = settings.default("record_code_chars") * (2 if long else 1)
    return f"{created.date().isoformat()}-{slug(label)}-{_event_code(event_id)[:chars]}{_SUFFIX}"


# ---------------------------------------------------------------------------
# lesson candidates
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Lesson:
    """One lesson candidate. ``start``/``end``: its block in the file."""

    id: str
    lesson: str
    source: str
    scope: str
    state: str  # LESSON_OPEN or LESSON_CLOSED
    session_prefix: str
    created: Optional[datetime.datetime]
    closed_by: str = ""
    start: int = 0
    end: int = 0
    state_line: Optional[tuple[int, int]] = None  # span of the state line


_LESSON_LABELS = {lang.fold(W.FIELD_LESSON): "lesson", lang.fold(W.FIELD_SOURCE): "source",
                  lang.fold(W.FIELD_SCOPE): "scope", lang.fold(W.FIELD_STATE): "state"}


def _mark_attrs(line: str, word: str) -> Optional[dict[str, str]]:
    match = _MARK.fullmatch(line.strip())
    if match is None or lang.fold(match["word"]) != lang.fold(word):
        return None
    out = {}
    for attr in match["attrs"].split():
        name, _, value = attr.partition("=")
        out[lang.fold(name)] = value
    return out


def parse_lessons(text: str) -> tuple[Lesson, ...]:
    """Lesson candidates of the file text: every heading block whose first
    lines hold a lesson mark."""
    doc = mdfile.parse(text)
    out = []
    for section in doc.sections:
        block = text[section.start:section.own_end]
        lines = block.split("\n")
        offsets = []
        pos = section.start
        for line in lines:
            offsets.append(pos)
            pos += len(line) + 1
        attrs = None
        values: dict[str, str] = {}
        state_span = None
        for index, line in enumerate(lines[1:], 1):
            if attrs is None:
                attrs = _mark_attrs(line, W.MARK_WORD)
                if attrs is not None:
                    continue
            got = _FIELD_LINE.fullmatch(line)
            name = _LESSON_LABELS.get(lang.fold(got["label"])) if got else None
            if name is not None and name not in values:
                values[name] = got["value"].strip()
                if name == "state":
                    state_span = (offsets[index], offsets[index] + len(line))
        if attrs is None or not attrs.get(lang.fold(W.MARK_ID)):
            continue
        state_text = values.get("state", "")
        word, _, rest = state_text.partition(" ")
        state = LESSON_OPEN if lang.fold(word) == lang.fold(W.STATE_OPEN) else LESSON_CLOSED
        session = attrs.get(lang.fold(W.MARK_SESSION), "")
        out.append(Lesson(attrs[lang.fold(W.MARK_ID)], values.get("lesson", ""), values.get("source", ""),
                          values.get("scope", ""), state,
                          "" if session == W.MARK_NO_SESSION else session,
                          _when(attrs.get(lang.fold(W.MARK_CREATED))), rest.strip(),
                          section.start, section.own_end, state_span))
    return tuple(out)


def _render_lesson(item: Lesson, created: datetime.datetime) -> str:
    session = item.session_prefix or W.MARK_NO_SESSION
    mark = (f"<!-- {W.MARK_WORD} {W.MARK_ID}={item.id} {W.MARK_SESSION}={session} "
            f"{W.MARK_CREATED}={created.isoformat(timespec='seconds')} -->")
    return "\n".join([
        f"### {created.strftime('%Y-%m-%d %H:%M')}",
        mark,
        f"- {W.FIELD_LESSON}: {item.lesson}",
        f"- {W.FIELD_SOURCE}: {item.source}",
        f"- {W.FIELD_SCOPE}: {item.scope}",
        f"- {W.FIELD_STATE}: {W.STATE_OPEN}",
    ]) + "\n"


def _lessons_rel() -> str:
    return paths.ROLES[LESSONS_ROLE]


def _read_optional(gate: fsio.Gate, rel: str) -> Optional[fsio.TextFile]:
    try:
        return gate.read(rel)
    except FileNotFoundError:
        return None


def lessons(gate: fsio.Gate) -> tuple[Lesson, ...]:
    """Every lesson candidate (no lock). Missing file: none.
    :class:`fsio.Unreadable` when the file cannot be read."""
    current = _read_optional(gate, _lessons_rel())
    return parse_lessons(current.text) if current is not None else ()


def open_lesson_count(gate: fsio.Gate) -> int:
    """Open candidates, for the opening."""
    return sum(1 for item in lessons(gate) if item.state == LESSON_OPEN)


def add_lesson(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
               now: Optional[datetime.datetime] = None, preview: bool = False) -> Result:
    """Add a lesson candidate.

    Request: ``lesson``, ``source``, ``scope`` (one line each, required),
    ``session_prefix`` (optional; '' or absent for a save without a session
    key). The same lesson, source and scope again: unchanged (the id is
    their digest), open or closed."""
    rel = _lessons_rel()
    try:
        data = _check_fields(request, ("lesson", "source", "scope", "session_prefix"))
        fields = {name: _string(data, name, required=True, one_line=True) for name in ("lesson", "source", "scope")}
        prefix = _prefix(data)
        guarded = secretscan.guard(gate.root, list(fields.items()), cwd=cwd, path=rel, workspace=gate.workspace)
        if guarded.refused:
            raise _Stop(ERROR, guarded.notices[-1], secrets=guarded.places, notices=guarded.notices[:-1])
    except _Stop as stop:
        return _stopped(stop, preview)
    lesson, source, scope = guarded.texts
    item_id = _digest(json.dumps([lesson, source, scope], ensure_ascii=False))[:settings.default("record_code_chars")]
    created = _now(now)
    item = Lesson(item_id, lesson, source, scope, LESSON_OPEN, prefix, created)
    base = Result(UNCHANGED, (), None, guarded.notices, guarded.places, preview, {"id": item_id})

    def work() -> Result:
        current = _read_optional(gate, rel)
        existing = parse_lessons(current.text) if current is not None else ()
        if any(other.id == item_id for other in existing):
            return replace(base, notices=base.notices + (Notice("records.lesson_exists", {"path": rel}),))
        block = _render_lesson(item, created)
        if current is None:
            text = f"# {W.LESSONS_TITLE}\n\n{block}"
        else:
            before = current.text
            before += "" if not before or before.endswith("\n") else "\n"
            before += "" if not before or before.endswith("\n\n") else "\n"
            text = before + block
        if preview:
            return replace(base, status=WRITTEN, paths=(rel,))
        written = gate.write(rel, text, expected=current.fingerprint if current else None,
                             create_only=current is None)
        return replace(base, status=written.status, notice=written.notice,
                       paths=(rel,) if written.status == WRITTEN else (),
                       notices=base.notices + written.notices)

    try:
        return _locked(gate, preview, work, rel)
    except fsio.Unreadable as exc:
        return Result(ERROR, (), Notice(exc.notice.key, {"path": rel}), preview=preview)


def _source_key(value: str) -> str:
    text = unicodedata.normalize("NFC", value.strip())
    while text.startswith("./"):
        text = text[2:]
    return text.casefold()


def _close_lessons(gate: fsio.Gate, receipt: Receipt, keep: frozenset[str] = frozenset()
                   ) -> tuple[Optional[tuple[str, str, Optional[str]]], list[Lesson]]:
    """Plan: (rel, new text, expected fingerprint) of the candidates file and
    the candidates the receipt closes. Candidates in ``keep``
    (ids) stay open."""
    if not receipt.session_prefix or receipt.created is None:
        return None, []
    rel = _lessons_rel()
    try:
        current = _read_optional(gate, rel)
    except (fsio.Unreadable, OSError):
        return None, []
    if current is None:
        return None, []
    cited = {_source_key(s) for s in receipt.sources} | {_source_key(s) for s in receipt.links}
    closing = [item for item in parse_lessons(current.text)
               if item.state == LESSON_OPEN and item.session_prefix == receipt.session_prefix
               and item.id not in keep
               and item.created is not None and item.created <= receipt.created
               and item.state_line is not None and _source_key(item.source) in cited]
    if not closing:
        return None, []
    text = current.text
    stamp = receipt.created.date().isoformat()
    for item in sorted(closing, key=lambda i: i.start, reverse=True):
        start, end = item.state_line
        line = f"- {W.FIELD_STATE}: {W.STATE_CLOSED} {stamp} · {receipt.path}"
        text = text[:start] + line + text[end:]
    return (rel, text, current.fingerprint), closing


# ---------------------------------------------------------------------------
# views
# ---------------------------------------------------------------------------
def _day_rel(day: str) -> str:
    return f"{_dir_rel(VIEWS_ROLE)}/{day}{_SUFFIX}"


def _results_rel() -> str:
    return f"{_dir_rel(VIEWS_ROLE)}/{W.RESULTS_NAME}{_SUFFIX}"


def _link_text(text: str) -> str:
    return re.sub(r"[\[\]|\n]+", " ", text).strip()


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.split("\n") if line.strip()), "")


def render_day(day: str, receipts: Iterable[Receipt]) -> str:
    """The view of ``day`` from its receipts (oldest first)."""
    ordered = sorted(receipts, key=_newest)
    lines = []
    for receipt in ordered:
        at = receipt.created.strftime("%H:%M") if receipt.created else "--:--"
        target = receipt.path[:-len(_SUFFIX)] if receipt.path.endswith(_SUFFIX) else receipt.path
        shown = _link_text(receipt.label) or os.path.basename(target)
        summary = _first_line(receipt.summary)
        lines.append(f"- {at} · [[{target}|{shown}]]" + (f": {summary}" if summary else ""))
    body = f"# {day}\n\n" + "".join(line + "\n" for line in lines)
    return _seal(_front([(VIEW_FIELD, VIEW_DAY)], formats.RECEIPT_VIEW.version), body)


def render_results(counts: Mapping[str, int]) -> str:
    """The results index: one line per day with receipts, newest first."""
    lines = [f"- [[{_day_rel(day)[:-len(_SUFFIX)]}|{day}]] ({counts[day]})"
             for day in sorted(counts, reverse=True)]
    body = f"# {W.RESULTS_TITLE}\n\n" + "".join(line + "\n" for line in lines)
    return _seal(_front([(VIEW_FIELD, VIEW_RESULTS)], formats.RECEIPT_VIEW.version), body)


def _receipt_days(names: Iterable[str]) -> dict[str, list[str]]:
    days: dict[str, list[str]] = {}
    for name in names:
        match = _NAME.fullmatch(name)
        if match:
            days.setdefault(match["date"], []).append(name)
    return days


def _plan_view(gate: fsio.Gate, rel: str, text: str) -> tuple[str, Optional[tuple[str, str, Optional[str]]], Optional[Notice]]:
    """(status, planned write or None, notice). A view that exists but is not
    ours, or was changed by hand, is left alone and reported."""
    try:
        current = _read_optional(gate, rel)
    except (fsio.Unreadable, OSError):
        return CONFLICT, None, Notice("records.view_edited", {"path": rel})
    if current is None:
        return WRITTEN, (rel, text, None), None
    got = _open_sealed(current.text)
    if not got.sealed or VIEW_FIELD not in got.fields:
        return CONFLICT, None, Notice("records.view_edited", {"path": rel})
    if current.text == fsio.normalize_text(text):
        return UNCHANGED, None, None
    return WRITTEN, (rel, text, current.fingerprint), None


def _apply(gate: fsio.Gate, planned: tuple[str, str, Optional[str]]) -> fsio.WriteResult:
    rel, text, expected = planned
    return gate.write(rel, text, expected=expected, create_only=expected is None)


def _views_for(gate: fsio.Gate, days: Iterable[str], extra: Optional[Receipt] = None
               ) -> list[tuple[str, str]]:
    """(rel, text) of the day views of ``days`` and of the results index,
    from the receipts in the folder (plus ``extra``, not yet written)."""
    names = _list(gate, RECEIPTS_ROLE)
    if extra is not None and os.path.basename(extra.path) not in names:
        names.append(os.path.basename(extra.path))
    by_day = _receipt_days(names)
    out = []
    for day in sorted(set(days)):
        receipts = []
        for name in by_day.get(day, []):
            if extra is not None and name == os.path.basename(extra.path):
                receipts.append(extra)
            else:
                receipts.append(_read_receipt(gate, name))
        out.append((_day_rel(day), render_day(day, [r for r in receipts if r.readable])))
    out.append((_results_rel(), render_results({day: len(items) for day, items in by_day.items()})))
    return out


def _write_views(gate: fsio.Gate, views: list[tuple[str, str]], preview: bool
                 ) -> tuple[list[str], list[Notice]]:
    written: list[str] = []
    notices: list[Notice] = []
    for rel, text in views:
        status, planned, notice = _plan_view(gate, rel, text)
        if notice is not None:
            notices.append(notice)
        if planned is None:
            continue
        if preview:
            written.append(rel)
            continue
        result = _apply(gate, planned)
        if result.status == WRITTEN:
            written.append(rel)
        elif not result.ok:
            notices.append(Notice("records.view_failed", {"path": rel}))
    return written, notices


def rebuild_views(gate: fsio.Gate, *, preview: bool = False) -> Result:
    """Rebuild every day view and the results index from the receipts. A
    view changed by hand stays as it is and is reported."""
    def work() -> Result:
        days = _receipt_days(_list(gate, RECEIPTS_ROLE))
        written, notices = _write_views(gate, _views_for(gate, days), preview)
        return Result(WRITTEN if written else UNCHANGED, tuple(written), None, tuple(notices), (), preview)

    return _locked(gate, preview, work, _dir_rel(VIEWS_ROLE))


# ---------------------------------------------------------------------------
# writing a receipt
# ---------------------------------------------------------------------------
def _find_event(gate: fsio.Gate, event_id: str) -> Optional[Receipt]:
    """The receipt that carries ``event_id``: files whose name code matches
    the event's code, and files whose name is not in the system's form (a
    renamed receipt keeps its identity in the front matter)."""
    code = _event_code(event_id)
    for name in _list(gate, RECEIPTS_ROLE):
        match = _NAME.fullmatch(name)
        if match and not code.startswith(match["code"]):
            continue
        receipt = _read_receipt(gate, name)
        if receipt.readable and receipt.event_id == event_id:
            return receipt
    return None


def _receipt_request(gate: fsio.Gate, request: Any, cwd: Optional[str], created: datetime.datetime
                     ) -> tuple[Receipt, secretscan.Guarded]:
    data = _check_fields(request, _REQUEST_FIELDS)
    summary = _string(data, "summary", required=True, one_line=False)
    label = _string(data, "label", required=False, one_line=True)
    lesson = _string(data, "lesson", required=False, one_line=False)
    reason = _string(data, "lesson_none_reason", required=False, one_line=False)
    client = _string(data, "client", required=False, one_line=True)
    prefix = _prefix(data)
    event_id = _string(data, "event_id", required=False, one_line=True)
    sources = _unique(_source(gate, s) for s in _string_list(data, "sources"))
    links = _unique(_link(s) for s in _string_list(data, "links"))
    pairs = [("summary", summary), ("label", label), ("lesson", lesson), ("lesson_none_reason", reason)]
    plain = len(pairs)
    pairs += [(f"links[{i}]", link) for i, link in enumerate(links)]
    guarded = secretscan.guard(gate.root, pairs, cwd=cwd, path=_dir_rel(RECEIPTS_ROLE), workspace=gate.workspace)
    if guarded.refused:
        raise _Stop(ERROR, guarded.notices[-1], secrets=guarded.places, notices=guarded.notices[:-1])
    summary, label, lesson, reason = guarded.texts[:plain]
    links = tuple(guarded.texts[plain:])
    label = label or cut_at_word(_first_line(summary).strip(), settings.default("receipt_slug_max_chars"))
    receipt = Receipt("", event_id, created, client, prefix, label, summary, lesson, reason, sources, links)
    if not event_id:  # no event id given: the content is the identity
        digest = _digest(json.dumps(receipt.content(), ensure_ascii=False, sort_keys=True))
        receipt = replace(receipt, event_id="auto-" + digest[:settings.default("record_code_chars") * 2])
    return receipt, guarded


def write_receipt(gate: fsio.Gate, request: Mapping[str, Any], *, cwd: Optional[str],
                  now: Optional[datetime.datetime] = None, preview: bool = False,
                  keep_lessons: Iterable[str] = ()) -> Result:
    """Write a work receipt.

    Request: ``summary`` (required: what was done, how it was checked, the
    open step), ``label`` (one line; default: the summary's first line),
    ``event_id`` (one line; default: derived from the content), ``lesson``,
    ``lesson_none_reason``, ``sources`` (paths of existing vault files),
    ``links`` (http/https), ``client``, ``session_prefix`` ('' or absent
    without a session key). ``now``: aware local time (default: the clock);
    it becomes ``created``.

    Same event id and same content: unchanged, no new file; other content:
    conflict; the stored receipt changed by hand: conflict; a source that is
    not a vault file: error, nothing written. After the receipt (also when it
    was already there) open lesson candidates it closes are closed and the
    day's view and the results index are rebuilt; those steps report their
    problems as notices and never undo the receipt. ``data``: ``receipt``
    (path), ``event_id``, ``closed_lessons`` (ids). ``keep_lessons``: ids
    of candidates this receipt must not close (those a save adds in the same
    call: a candidate is closed by a *later* receipt).
    """
    keep = frozenset(keep_lessons)
    created = _now(now)
    try:
        wanted, guarded = _receipt_request(gate, request, cwd, created)
    except _Stop as stop:
        return _stopped(stop, preview)

    def work() -> Result:
        notices = list(guarded.notices)
        existing = _find_event(gate, wanted.event_id)
        filling = False
        if existing is not None:
            if existing.edited:
                raise _Stop(CONFLICT, Notice("records.receipt_edited", {"path": existing.path}),
                            receipt=existing.path, event_id=wanted.event_id, notices=tuple(notices))
            filled = _fills_lesson(existing, wanted)
            if existing.content() != wanted.content() and filled is None:
                raise _Stop(CONFLICT, Notice("records.event_conflict", {"path": existing.path}),
                            receipt=existing.path, event_id=wanted.event_id, notices=tuple(notices))
            if filled is not None:  # the same receipt, its empty lesson fields filled
                receipt, status, filling = filled, WRITTEN, True
                notices.append(Notice("records.lesson_filled", {"path": existing.path}))
            else:
                receipt, status = existing, UNCHANGED
                notices.append(Notice("records.repeated", {"path": existing.path}))
        else:
            receipt, status = _new_receipt(gate, wanted), WRITTEN
        written: list[str] = []
        if status == WRITTEN:
            if not preview:
                if filling:  # write over the sealed receipt, under its own name
                    current = gate.read(receipt.path)
                    result = gate.write(receipt.path, render_receipt(receipt), expected=current.fingerprint)
                else:
                    result = gate.create(receipt.path, render_receipt(receipt))
                if not result.ok:
                    return Result(result.status, (), result.notice, tuple(notices) + result.notices,
                                  guarded.places, preview, {"receipt": receipt.path, "event_id": receipt.event_id})
                status = result.status
                notices += result.notices
            written.append(receipt.path)
        planned, closing = _close_lessons(gate, receipt, keep)
        if planned is not None:
            if preview:
                written.append(planned[0])
            else:
                result = _apply(gate, planned)
                if result.status == WRITTEN:
                    written.append(planned[0])
                    notices += [Notice("records.lesson_closed", {"path": planned[0], "lesson": item.lesson})
                                for item in closing]
                elif not result.ok:
                    notices.append(Notice("records.lessons_failed", {"path": planned[0]}))
        day = receipt.created.date().isoformat() if receipt.created else created.date().isoformat()
        views = _views_for(gate, [day], extra=receipt if status == WRITTEN and preview and not filling else None)
        view_paths, view_notices = _write_views(gate, views, preview)
        return Result(status, tuple(written + view_paths), None, tuple(notices + view_notices),
                      guarded.places, preview,
                      {"receipt": receipt.path, "event_id": receipt.event_id,
                       "closed_lessons": [item.id for item in closing]})

    try:
        return _locked(gate, preview, work, _dir_rel(RECEIPTS_ROLE))
    except fsio.Unreadable as exc:
        return Result(ERROR, (), exc.notice, preview=preview)


_LESSON_FIELDS = ("lesson", "lesson_none_reason")


def _fills_lesson(existing: Receipt, wanted: Receipt) -> Optional[Receipt]:
    """The stored receipt with its lesson fields filled, when ``wanted``
    differs from it only there and only by filling fields that are empty
    (product owner decision, 2026-12-09: a receipt saved without a lesson is
    completed under its event id; any other difference stays a conflict).
    None otherwise."""
    old, new = existing.content(), wanted.content()
    if any(old[k] != new[k] for k in old if k not in _LESSON_FIELDS):
        return None
    changed = [k for k in _LESSON_FIELDS if old[k] != new[k]]
    if not changed or any(old[k].strip() or not new[k].strip() for k in changed):
        return None
    return replace(existing, **{k: new[k] for k in changed})


def _new_receipt(gate: fsio.Gate, wanted: Receipt) -> Receipt:
    """The receipt with its file name: the short code, or the long one when
    another file already holds the short name."""
    for long in (False, True):
        rel = f"{_dir_rel(RECEIPTS_ROLE)}/{_receipt_name(wanted.created, wanted.label, wanted.event_id, long)}"
        if _exists(gate, rel):
            continue
        return replace(wanted, path=rel)
    raise _Stop(CONFLICT, Notice("records.name_taken", {"path": rel}))


def _exists(gate: fsio.Gate, rel: str) -> bool:
    return os.path.lexists(paths.from_vault_relpath(gate.root, rel))


# ---------------------------------------------------------------------------
# recent receipts (machine output)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Digest:
    """Recent receipts, newest first. ``status``: ``ok`` or ``error``
    (``notice`` says why)."""

    status: str
    receipts: tuple[Receipt, ...] = ()
    notice: Optional[Notice] = None

    def as_json(self) -> dict[str, Any]:
        return {"status": self.status, "receipts": [r.as_json() for r in self.receipts]}


def digest(gate: fsio.Gate, *, limit: Optional[int] = None, session_prefix: Optional[str] = None,
           since: Optional[datetime.date] = None) -> Digest:
    """The last ``limit`` receipts of the vault (default
    ``digest_default_limit``), newest first by creation time; optionally
    only one session's (``session_prefix``) or those created on or after
    ``since``. Reads only as many days as it needs (the file name starts
    with the creation day); files not named in the system's form are always
    read. No lock; nothing is written."""
    if limit is None:
        limit = settings.default("digest_default_limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return Digest("error", (), Notice("records.limit_invalid", {}))
    names = _list(gate, RECEIPTS_ROLE)
    by_day = _receipt_days(names)

    def keep(receipt: Receipt) -> bool:
        if session_prefix is not None and receipt.session_prefix != session_prefix:
            return False
        if since is not None and (receipt.created is None or receipt.created.date() < since):
            return False
        return True

    kept = [r for r in (_read_receipt(gate, n) for n in names if not _NAME.fullmatch(n)) if keep(r)]
    for day in sorted(by_day, reverse=True):
        if since is not None and day < since.isoformat():
            break
        if len(kept) >= limit:  # the older days cannot reach the first ``limit`` any more
            kept.sort(key=_newest, reverse=True)
            last = kept[limit - 1].created
            # A file is named after the local day of its creation; in UTC that
            # day can reach into the next one (zones up to 14 hours ahead or
            # 12 behind), so stop only when the last kept receipt is at least
            # two UTC days after the file's day.
            if last is not None and (last.astimezone(datetime.timezone.utc).date()
                                     - datetime.date.fromisoformat(day)).days >= 2:  # boundaries: number-ok
                break
        kept += [r for r in (_read_receipt(gate, n) for n in by_day[day]) if keep(r)]
    kept.sort(key=_newest, reverse=True)
    return Digest("ok", tuple(kept[:limit]))


def _newest(receipt: Receipt) -> tuple[str, str]:
    """Sort key: creation time in UTC (unknown first when ascending), path."""
    when = receipt.created.astimezone(datetime.timezone.utc).isoformat() if receipt.created else ""
    return when, receipt.path
