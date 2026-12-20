"""Protected note writing: read, edit, new.

Layer 2; uses ``fsio``, ``secretscan`` (layer 1) and layer 0. Holds the
repeat-key store as well (a same-layer helper module would need a new
same-layer pair). The commands (``engine.commands.note``)
only read the input, call these functions and print the outcome.

* :func:`read_note`: the text and fingerprint of a note.
* :func:`edit_note`: expected fingerprint plus targeted changes (old text ->
  new text). Every old text must occur exactly once in the current text;
  all changes are checked against the same original text and applied
  together; overlapping changes are refused. A different fingerprint is a
  conflict. Line-ending differences are no change.
* :func:`new_note`: a new note; never writes over an existing file.

Outcome statuses are the four of ``fsio`` (written, unchanged, conflict,
error) plus ``ok`` for a read. With ``preview`` nothing is written (no lock
is taken either: settling a left-over write would be a write) and the status
is what the write would do.

Secrets: the texts a request would write are
scanned. With the ``secret_filter`` setting on, recognised values are masked
and reported (kind, field, line; never the value). With it off, a request
that comes from outside the vault (the calling process works in a folder
outside it) and carries a recognised secret is refused; from inside it is
written as given. When the setting cannot be known (unreadable or newer
settings file, invalid entry) the filter counts as on and the result says so.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional

from engine import formats, fsio, paths, secretscan, settings
from engine.settings import Notice

OK = "ok"  # a successful read
WRITTEN, UNCHANGED, CONFLICT, ERROR = fsio.WRITTEN, fsio.UNCHANGED, fsio.CONFLICT, fsio.ERROR

EDIT = "edit"
NEW = "new"

# Secret actions reported per place.
MASKED = "masked"
REFUSED = "refused"

_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------
class RequestError(Exception):
    """A request is malformed; ``notice`` says which field."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


@dataclass(frozen=True)
class Change:
    old: str
    new: str


@dataclass(frozen=True)
class EditRequest:
    path: str
    fingerprint: str
    changes: tuple[Change, ...]
    repeat_key: Optional[str] = None


@dataclass(frozen=True)
class NewRequest:
    path: str
    text: str
    repeat_key: Optional[str] = None


def _invalid(name: str) -> RequestError:
    return RequestError(Notice("notes.request_invalid", {"field": name}))


def _fields(data: Any, required: tuple[str, ...], optional: tuple[str, ...], where: str = "") -> None:
    if not isinstance(data, Mapping):
        raise _invalid(where or "request")
    for name in data:
        if name not in required and name not in optional:
            raise RequestError(Notice("notes.request_unknown_field", {"field": where + str(name)}))
    for name in required:
        if name not in data:
            raise _invalid(where + name)


def _string(data: Mapping[str, Any], name: str, where: str = "") -> str:
    value = data[name]
    if not isinstance(value, str):
        raise _invalid(where + name)
    return value


def _valid_unicode(value: str) -> bool:
    """False for lone surrogates (JSON can carry them; no file system can)."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _repeat_key(data: Mapping[str, Any]) -> Optional[str]:
    if "repeat_key" not in data:
        return None
    value = data["repeat_key"]
    if not isinstance(value, str) or not value or "\x00" in value or not _valid_unicode(value):
        raise RequestError(Notice("notes.repeat_key_invalid", {}))
    return value


def _path(data: Mapping[str, Any]) -> str:
    value = _string(data, "path")
    if not _valid_unicode(value):
        raise _invalid("path")
    return value


def parse_edit(data: Any) -> EditRequest:
    """An edit request: ``path``, ``fingerprint``, ``changes`` (a list of
    ``{"old": ..., "new": ...}``), optional ``repeat_key``."""
    _fields(data, ("path", "fingerprint", "changes"), ("repeat_key",))
    path = _path(data)
    fp = _string(data, "fingerprint")
    items = data["changes"]
    if not isinstance(items, list):
        raise _invalid("changes")
    changes = []
    for index, item in enumerate(items):
        where = f"changes[{index}]."
        _fields(item, ("old", "new"), (), where)
        changes.append(Change(_string(item, "old", where), _string(item, "new", where)))
    return EditRequest(path, fp, tuple(changes), _repeat_key(data))


def parse_new(data: Any) -> NewRequest:
    """A new-note request: ``path``, ``text``, optional ``repeat_key``."""
    _fields(data, ("path", "text"), ("repeat_key",))
    return NewRequest(_path(data), _string(data, "text"), _repeat_key(data))


# ---------------------------------------------------------------------------
# repeat key (the repetition of a request never writes twice)
# ---------------------------------------------------------------------------
# A request may carry a key. A digest of the key and a digest of the request
# (as written: after masking, with the stored in-vault path) are kept in the
# workspace (``requests/``, one file per key, format ``repeat-record``) for
# ``repeat_keep_days``. Neither the key nor any request text is stored. :func:`recall` says whether the key is new, was
# used for the same request (not applied again) or for another one (conflict).
REPEAT_NEW = "new"  # key never seen (or expired, or record unreadable)
REPEAT_SAME = "same"  # key seen with the same request
REPEAT_DIFFERENT = "different"  # key seen with another request


@dataclass(frozen=True)
class Recall:
    state: str  # REPEAT_NEW, REPEAT_SAME, REPEAT_DIFFERENT
    record: Optional[Mapping[str, Any]] = None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def request_digest(command: str, request: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a request (the repeat key itself left
    out), so the same request always has the same digest."""
    body = {k: v for k, v in request.items() if k != "repeat_key"}
    canonical = json.dumps([command, body], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256(canonical)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _expired(record: Mapping[str, Any], now: datetime.datetime) -> bool:
    try:
        created = datetime.datetime.fromisoformat(str(record["created"]))
    except (KeyError, ValueError):
        return True
    if created.tzinfo is None:
        return True
    return now - created > datetime.timedelta(days=settings.default("repeat_keep_days"))


def _load_record(path: str) -> tuple[str, Optional[dict[str, Any]]]:
    """(format check result, record). A file that is not JSON counts as
    ``formats.INVALID``; a missing one as ``formats.MISSING``."""
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return formats.MISSING, None
    except (OSError, ValueError, RecursionError):
        return formats.INVALID, None
    status = formats.check(formats.REPEAT_RECORD, data)
    return status, (data if status == formats.OK else None)


def _read_record(path: str) -> Optional[dict[str, Any]]:
    return _load_record(path)[1]


def recall(workspace: paths.Workspace, key: str, digest: str, *,
           now: Optional[datetime.datetime] = None) -> Recall:
    """Was ``key`` used before, and for this request? An expired, unreadable
    or foreign record counts as unused (a request applied again is still
    guarded by the fingerprint and by "never write over" rules)."""
    record = _read_record(workspace.request_record(key))
    if record is None or record.get("key_sha256") != _sha256(key) or _expired(record, now or _now()):
        return Recall(REPEAT_NEW)
    return Recall(REPEAT_SAME if record.get("request") == digest else REPEAT_DIFFERENT, record)


def remember(workspace: paths.Workspace, key: str, digest: str, info: Mapping[str, Any], *,
             now: Optional[datetime.datetime] = None) -> bool:
    """Keep the key's digest with the request digest and what the write did,
    then drop expired records. False when the record could not be written
    (the write itself stays successful; the caller reports it)."""
    when = now or _now()
    record = formats.stamp(formats.REPEAT_RECORD, {
        "key_sha256": _sha256(key), "request": digest, "created": when.isoformat(), **info})
    data = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    try:
        fsio.write_workspace_file(workspace, workspace.request_record(key), data)
        saved = True
    except (OSError, ValueError):
        saved = False
    prune(workspace, now=when)
    return saved


def prune(workspace: paths.Workspace, *, now: Optional[datetime.datetime] = None) -> int:
    """Remove expired or unreadable repeat records (not those of a newer
    format); returns how many."""
    when = now or _now()
    folder = workspace.requests_dir
    try:
        names = [n for n in os.listdir(folder) if n.endswith(paths.REQUEST_SUFFIX)]
    except OSError:
        return 0
    removed = 0
    for name in names:
        path = os.path.join(folder, name)
        status, record = _load_record(path)
        if status == formats.NEWER:  # a newer engine's record: not ours to judge
            continue
        if record is None or _expired(record, when):
            try:
                removed += fsio.remove_workspace_file(workspace, path)
            except (OSError, ValueError):
                pass
    return removed


# ---------------------------------------------------------------------------
# outcomes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SecretPlace:
    """Where a recognised secret was: request field, line in it, kind."""

    field: str
    line: int
    kind: str
    action: str  # MASKED or REFUSED


@dataclass(frozen=True)
class Outcome:
    status: str  # OK (read), WRITTEN, UNCHANGED, CONFLICT, ERROR
    relpath: str = ""
    fingerprint: Optional[str] = None  # of the note after the call, when known
    notice: Optional[Notice] = None  # why, for CONFLICT and ERROR
    notices: tuple[Notice, ...] = ()  # informational
    preview: bool = False
    repeated: Optional[Mapping[str, Any]] = None  # the earlier write, for a repeat
    secrets: tuple[SecretPlace, ...] = ()
    text: Optional[str] = None  # read
    line_ending: Optional[str] = None  # read
    bom: Optional[bool] = None  # read

    @property
    def ok(self) -> bool:
        return self.status in (OK, WRITTEN, UNCHANGED)


def _error(notice: Notice, rel: str = "", **extra: Any) -> Outcome:
    return Outcome(ERROR, rel, notice=notice, **extra)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _target(gate: fsio.Gate, path: str) -> tuple[str, str]:
    """(stored in-vault path, file-system path); RequestError when invalid,
    outside the vault or reserved."""
    try:
        rel, target = gate.resolve(path)
    except (ValueError, TypeError):
        raise RequestError(Notice("fsio.invalid_path", {"path": str(path)})) from None
    if paths.is_reserved_relpath(rel):
        raise RequestError(Notice("notes.reserved_path", {"path": rel}))
    # Through a link inside the vault (reads follow those) a reserved folder
    # is still reserved.
    if paths.resolves_inside(gate.root, target):
        try:
            real_rel = paths.to_vault_relpath(gate.root, os.path.realpath(target))
        except ValueError:
            real_rel = rel
        if paths.is_reserved_relpath(real_rel):
            raise RequestError(Notice("notes.reserved_path", {"path": rel}))
    return rel, target


# Files whose content belongs to the save commands (role table):
# every card of the session card file is some session's card, and the
# general commands carry no session key, so they never write it (acceptance table).
# The decision log and the archive folder belong to the archive command
# (role table). Reading stays open.
_SAVE_ONLY_ROLES = ("last_session",)
_ARCHIVE_ONLY_FILES = ("decisions",)
_ARCHIVE_ONLY_FOLDERS = ("archive_dir",)


def _save_only(gate: fsio.Gate, rel: str, target: str) -> Optional[Notice]:
    """Refusal for a write to a file only the save or archive commands write
    (compared case-folded; through a link inside the vault too); None
    otherwise."""
    cards = {paths.ROLES[role].casefold() for role in _SAVE_ONLY_ROLES}
    archive = {paths.ROLES[role].casefold() for role in _ARCHIVE_ONLY_FILES}
    folders = tuple(paths.ROLES[role].casefold() + "/" for role in _ARCHIVE_ONLY_FOLDERS)
    candidates = [rel]
    if paths.resolves_inside(gate.root, target):
        try:
            candidates.append(paths.to_vault_relpath(gate.root, os.path.realpath(target)))
        except ValueError:
            pass
    for candidate in candidates:
        folded = paths.normalize_relpath(candidate).casefold()
        if folded in cards:
            return Notice("notes.session_cards_protected", {"path": rel})
        if folded in archive or folded.startswith(folders):
            return Notice("notes.archive_protected", {"path": rel})
    return None


# The secret rule is ``secretscan.guard`` (one definition for every writer);
# this command keeps its own message keys (its output stays the same).
_NOTE_KEYS = {
    "secretscan.masked": "notes.secret_masked",
    "secretscan.refused": "notes.secret_refused",
    "secretscan.filter_assumed": "notes.secret_filter_assumed",
}


def _note_notice(notice: Notice) -> Notice:
    key = _NOTE_KEYS.get(notice.key)
    return notice if key is None else Notice(key, notice.params)


def _guard_secrets(gate: fsio.Gate, rel: str, texts: list[tuple[str, str]], cwd: Optional[str]
                   ) -> tuple[list[str], tuple[SecretPlace, ...], Optional[Outcome], tuple[Notice, ...]]:
    """Scan the texts a request writes (``secretscan.guard``). Returns (texts
    to write, places, refusal outcome or None, notices)."""
    guarded = secretscan.guard(gate.root, texts, cwd=cwd, path=rel, workspace=gate.workspace)
    places = tuple(SecretPlace(p.field, p.line, p.kind, MASKED if p.action == secretscan.MASKED else REFUSED)
                   for p in guarded.places)
    notices = tuple(_note_notice(n) for n in guarded.notices)
    if not guarded.refused:
        return list(guarded.texts), places, None, notices
    return list(guarded.texts), places, _error(notices[-1], rel, secrets=places), notices[:-1]


def _text_problem(texts: list[tuple[str, str]], rel: str) -> Optional[Notice]:
    for _name, text in texts:
        problem = fsio.text_problem(text, rel)
        if problem is not None:
            return problem
    return None


class _View:
    """A text seen in Unicode NFC, with the way back to positions in the text
    itself, so an old text matches whatever normal form the note or the
    request uses while the note keeps its own bytes everywhere else.

    The text is cut before every starter character (combining class 0) and
    each piece is normalised on its own; if that does not give the NFC of
    the whole text (composition across starters, e.g. Hangul jamo) matching
    falls back to the exact characters."""

    def __init__(self, text: str):
        self.exact = False
        self.back: Optional[dict[int, int]] = None
        self.nfc = text
        if unicodedata.is_normalized("NFC", text):
            return
        bounds = [0] + [i for i in range(1, len(text)) if unicodedata.combining(text[i]) == 0] + [len(text)]
        pieces: list[str] = []
        back, at = {0: 0}, 0
        for a, b in zip(bounds, bounds[1:]):
            piece = unicodedata.normalize("NFC", text[a:b])
            pieces.append(piece)
            at += len(piece)
            back[at] = b
        joined = "".join(pieces)
        if joined != unicodedata.normalize("NFC", text):
            self.exact = True
            return
        self.nfc, self.back = joined, back

    def spans(self, old: str) -> list[Optional[tuple[int, int]]]:
        """Spans of ``old`` in the text (overlapping ones count), at most two:
        one is all that matters. None for a match that splits a character
        and its marks (it has no span in the text)."""
        key = old if self.exact else unicodedata.normalize("NFC", old)
        found: list[Optional[tuple[int, int]]] = []
        index = self.nfc.find(key)
        while index != -1 and len(found) < 2:
            end = index + len(key)
            if self.back is None:
                found.append((index, end))
            else:
                a, b = self.back.get(index), self.back.get(end)
                found.append(None if a is None or b is None else (a, b))
            index = self.nfc.find(key, index + 1)
        return found


def apply_changes(text: str, changes: tuple[Change, ...], rel: str) -> str:
    """Apply targeted changes to normalised ``text``; every one is checked
    against the original. RequestError (nothing applied) when an old text is
    empty, missing, not unique, or two changes overlap. Old texts match
    regardless of Unicode normal form (NFC/NFD); new texts are written as
    given and the rest of the note keeps its own form."""
    if not changes:
        raise RequestError(Notice("notes.changes_empty", {"path": rel}))
    view = _View(text)
    spans: list[tuple[int, int, int, str]] = []
    for number, change in enumerate(changes, 1):
        old = fsio.normalize_text(change.old)
        if not old:
            raise RequestError(Notice("notes.old_text_empty", {"path": rel, "number": number}))
        found = view.spans(old)
        if not found or found == [None]:
            raise RequestError(Notice("notes.old_text_missing", {"path": rel, "number": number}))
        if len(found) > 1:
            raise RequestError(Notice("notes.old_text_ambiguous", {"path": rel, "number": number}))
        start, end = found[0]
        spans.append((start, end, number, fsio.normalize_text(change.new)))
    spans.sort()
    for (_s1, end1, first, _n1), (start2, _e2, second, _n2) in zip(spans, spans[1:]):
        if start2 < end1:
            a, b = sorted((first, second))
            raise RequestError(Notice("notes.changes_overlap", {"path": rel, "first": a, "second": b}))
    out, cursor = [], 0
    for start, end, _number, new in spans:
        out.append(text[cursor:start])
        out.append(new)
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def _from_write(result: fsio.WriteResult, **extra: Any) -> Outcome:
    notices = tuple(extra.pop("notices", ())) + result.notices
    return Outcome(result.status, result.relpath, result.fingerprint, result.notice, notices, **extra)


def _locked(gate: fsio.Gate, rel: str, work) -> Outcome:
    """Run ``work()`` under the vault lock; a busy lock is a conflict. Left-over
    write records settled on taking the lock are reported in the result."""
    recovered: tuple[fsio.Recovery, ...] = ()
    try:
        with gate.locked() as recovered:
            outcome = work()
    except fsio.Busy:
        return Outcome(CONFLICT, rel, notice=Notice("fsio.busy", {"path": rel}))
    except OSError:
        return _error(Notice("fsio.lock_failed", {"path": rel}), rel)
    extra = tuple(r.notice for r in recovered if r.notice is not None)
    return replace(outcome, notices=extra + outcome.notices) if extra else outcome


def _repeat_outcome(rel: str, recalled: Recall, preview: bool, notices: tuple[Notice, ...]
                    ) -> Optional[Outcome]:
    if recalled.state == REPEAT_SAME:
        record = recalled.record or {}
        earlier = {k: record.get(k) for k in ("status", "fingerprint", "created")}
        return Outcome(UNCHANGED, rel, record.get("fingerprint"),
                       notices=notices + (Notice("notes.repeated", {"path": rel}),),
                       preview=preview, repeated=earlier)
    if recalled.state == REPEAT_DIFFERENT:
        return Outcome(CONFLICT, rel, notice=Notice("notes.repeat_mismatch", {"path": rel}),
                       notices=notices, preview=preview)
    return None


def _remember(gate: fsio.Gate, key: Optional[str], digest: str, outcome: Outcome) -> Outcome:
    if key is None or outcome.status not in (WRITTEN, UNCHANGED):
        return outcome
    if remember(gate.workspace, key, digest, {
            "relpath": outcome.relpath, "status": outcome.status, "fingerprint": outcome.fingerprint}):
        return outcome
    return replace(outcome, notices=outcome.notices + (Notice("notes.repeat_not_saved", {"path": outcome.relpath}),))


def _link_refusal(gate: fsio.Gate, rel: str, target: str) -> Optional[Outcome]:
    """What the gate would refuse because of a link (for a preview)."""
    link = paths.link_in_path(gate.root, target)
    if link is None and paths.below_root(gate.root, target) is not None:
        return None
    return _error(Notice("fsio.link_in_path", {"path": rel, "link": link or rel}), rel)


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def read_note(gate: fsio.Gate, path: str) -> Outcome:
    """Text, fingerprint, line ending and mark of a note."""
    try:
        rel, _target_path = _target(gate, path)
    except RequestError as exc:
        return _error(exc.notice)
    try:
        current = gate.read(rel)
    except FileNotFoundError:
        return _error(Notice("notes.not_found", {"path": rel}), rel)
    except fsio.Unreadable as exc:
        return _error(Notice("fsio.unreadable_" + exc.reason, {"path": rel}), rel)
    except IsADirectoryError:
        return _error(Notice("fsio.unreadable_os", {"path": rel}), rel)
    return Outcome(OK, rel, current.fingerprint, text=current.text,
                   line_ending=current.newline, bom=current.bom)


def edit_note(gate: fsio.Gate, request: EditRequest, *, cwd: Optional[str],
              preview: bool = False) -> Outcome:
    """Apply an edit request (see the module docstring)."""
    try:
        rel, target = _target(gate, request.path)
    except RequestError as exc:
        return _error(exc.notice, preview=preview)
    protected = _save_only(gate, rel, target)
    if protected is not None:
        return _error(protected, rel, preview=preview)
    if not _FINGERPRINT.match(request.fingerprint):
        return _error(Notice("notes.fingerprint_invalid", {"path": rel}), rel, preview=preview)
    texts = [(f"changes[{i}].old", c.old) for i, c in enumerate(request.changes)]
    texts += [(f"changes[{i}].new", c.new) for i, c in enumerate(request.changes)]
    problem = _text_problem(texts, rel)
    if problem is not None:  # NUL or invalid text: refused before any lock
        return _error(problem, rel, preview=preview)
    news = [(f"changes[{i}].new", c.new) for i, c in enumerate(request.changes)]
    written, places, refusal, notices = _guard_secrets(gate, rel, news, cwd)
    if refusal is not None:
        return replace(refusal, preview=preview, notices=notices)
    changes = tuple(Change(c.old, new) for c, new in zip(request.changes, written))
    # The digest is of the request as written: masked texts, stored path.
    digest = request_digest(EDIT, {"path": rel, "fingerprint": request.fingerprint,
                                   "changes": [{"old": c.old, "new": c.new} for c in changes]}) \
        if request.repeat_key is not None else ""

    def work() -> Outcome:
        if request.repeat_key is not None:
            repeated = _repeat_outcome(rel, recall(gate.workspace, request.repeat_key, digest),
                                       preview, notices)
            if repeated is not None:
                return repeated
        try:
            current = gate.read(rel)
        except FileNotFoundError:
            return Outcome(CONFLICT, rel, notice=Notice("fsio.conflict_missing", {"path": rel}),
                           notices=notices, preview=preview)
        except fsio.Unreadable as exc:
            return _error(Notice("fsio.unreadable_" + exc.reason, {"path": rel}), rel,
                          notices=notices, preview=preview)
        except IsADirectoryError:
            return _error(Notice("fsio.unreadable_os", {"path": rel}), rel, notices=notices, preview=preview)
        if current.fingerprint != request.fingerprint:
            return Outcome(CONFLICT, rel, current.fingerprint,
                           notice=Notice("fsio.conflict_changed", {"path": rel}),
                           notices=notices, preview=preview)
        try:
            new_text = apply_changes(current.text, changes, rel)
        except RequestError as exc:
            return _error(exc.notice, rel, notices=notices, preview=preview)
        if preview:
            refused = _link_refusal(gate, rel, target)
            if refused is not None:
                return replace(refused, preview=True, notices=notices)
            if new_text == current.text:
                return Outcome(UNCHANGED, rel, current.fingerprint, notices=notices, preview=True,
                               secrets=places)
            return Outcome(WRITTEN, rel, fsio.fingerprint(new_text), notices=notices, preview=True,
                           secrets=places)
        outcome = _from_write(gate.write(rel, new_text, expected=current.fingerprint),
                              notices=notices, secrets=places)
        return _remember(gate, request.repeat_key, digest, outcome)

    return work() if preview else _locked(gate, rel, work)


def new_note(gate: fsio.Gate, request: NewRequest, *, cwd: Optional[str],
             preview: bool = False) -> Outcome:
    """Create a note; an existing file is never written over (same text:
    unchanged; other text: conflict)."""
    try:
        rel, target = _target(gate, request.path)
    except RequestError as exc:
        return _error(exc.notice, preview=preview)
    protected = _save_only(gate, rel, target)
    if protected is not None:
        return _error(protected, rel, preview=preview)
    problem = _text_problem([("text", request.text)], rel)
    if problem is not None:
        return _error(problem, rel, preview=preview)
    written, places, refusal, notices = _guard_secrets(gate, rel, [("text", request.text)], cwd)
    if refusal is not None:
        return replace(refusal, preview=preview, notices=notices)
    text = written[0]
    digest = request_digest(NEW, {"path": rel, "text": text}) if request.repeat_key is not None else ""

    def work() -> Outcome:
        if request.repeat_key is not None:
            repeated = _repeat_outcome(rel, recall(gate.workspace, request.repeat_key, digest),
                                       preview, notices)
            if repeated is not None:
                return repeated
        if preview:
            refused = _link_refusal(gate, rel, target)
            if refused is not None:
                return replace(refused, preview=True, notices=notices)
            try:
                current = gate.read(rel)
            except FileNotFoundError:
                return Outcome(WRITTEN, rel, fsio.fingerprint(text), notices=notices, preview=True,
                               secrets=places)
            except fsio.Unreadable as exc:
                return _error(Notice("fsio.unreadable_" + exc.reason, {"path": rel}), rel,
                              notices=notices, preview=True)
            except OSError:
                return _error(Notice("fsio.unreadable_os", {"path": rel}), rel, notices=notices, preview=True)
            if current.text == fsio.normalize_text(text):
                return Outcome(UNCHANGED, rel, current.fingerprint, notices=notices, preview=True,
                               secrets=places)
            return Outcome(CONFLICT, rel, current.fingerprint, notice=Notice("fsio.already_exists", {"path": rel}),
                           notices=notices, preview=True, secrets=places)
        outcome = _from_write(gate.create(rel, text), notices=notices, secrets=places)
        return _remember(gate, request.repeat_key, digest, outcome)

    return work() if preview else _locked(gate, rel, work)


__all__ = [
    "CONFLICT", "EDIT", "ERROR", "NEW", "OK", "UNCHANGED", "WRITTEN",
    "Change", "EditRequest", "NewRequest", "Outcome", "RequestError", "SecretPlace",
    "apply_changes", "edit_note", "new_note", "parse_edit", "parse_new", "read_note",
]
