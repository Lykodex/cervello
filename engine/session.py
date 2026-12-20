"""Session key and session record (``session``, layer 3). It holds the key and the record; save debt and the
edit observer come with the event engine.

**Session key.** Derived from the client's real session id and the client
name: one-way and deterministic (:func:`derive_key`). Shape: the card prefix
(``card.PREFIX_CHARS`` hex digits), a hyphen, the rest of the digest
(``KEY_HEX`` hex digits in all)::

    3f9a1c2e-7b4d0e8f9a1b2c3d4e5f6a7b

A card shows only the prefix (``3f9a1c2e``). The full key lives in the
workspace (session record) and in the context line, never in the vault.
:func:`check_key` tells a full key from a bare prefix and from anything
malformed; :func:`card_owner` is what a save calls before writing a card.

**Session record.** One file per session in the workspace
(``paths.Workspace.session_record``), written with
``fsio.write_workspace_file``: atomic, never waiting for the vault lock. Fields: key, client,
first and last event time,
closing time and reason. Fields this version does not know are kept when the
record is rewritten (room for later fields). The client's raw session id is not
stored.

**Open session.** :func:`is_open`: not closed and last event within the
open window (``memory.card.is_recent``, the one definition). Records the
window has passed are closed by :func:`close_stale` (at each opening); closed records older than
``closed_session_keep_days`` go in
:func:`prune`.

**Work state** (bottom of this module): the session's *work state* in the
record's ``work`` field (edit observation, edit window, save debt), the shell observer and the
turn-source classifier.
"""

from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
import shlex
import time
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional

from engine import formats, fsio, naming, paths, secretscan, settings
from engine.memory import card

# ``records`` (as ``worklog``: ``records`` here is this module's session-record
# list), ``memory.archive`` and ``memory.topics`` are imported where a save or
# a turn end needs them: a hook's tool event loads neither.
from engine.settings import Notice

KEY_HEX = 32  # hex digits of a full key, prefix included (a format constant, like paths.DIGEST_LENGTH)
SEPARATOR = "-"
_TAIL_HEX = KEY_HEX - card.PREFIX_CHARS
_KEY = re.compile("^(" + card.PREFIX_PATTERN + ")" + SEPARATOR + "[0-9a-f]{%d}$" % _TAIL_HEX)
_BARE_PREFIX = re.compile("^" + card.PREFIX_PATTERN + "$")
_DERIVATION = b"session-key\x00"  # domain of the one-way derivation

# check_key results
VALID = "valid"
ABSENT = "absent"  # no key given (None, empty): the save makes an orphan card
PREFIX_ONLY = "prefix_only"  # a card's short code, not a key
MALFORMED = "malformed"

# closing reasons
CLOSED_BY_EVENT = "event"  # the client's session-end event
CLOSED_BY_TIME = "expired"  # no event within the open window


# ---------------------------------------------------------------------------
# key
# ---------------------------------------------------------------------------
def _utf8(value: Any, name: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{name} is not valid Unicode") from None


def derive_key(client: str, session_id: str) -> str:
    """The session key of ``client``'s session ``session_id``: SHA-256 over
    both, cut to ``KEY_HEX`` hex digits and split after the card prefix.
    The same session always gets the same key; the id cannot be recovered."""
    digest = hashlib.sha256(_DERIVATION + _utf8(client, "client") + b"\x00"
                            + _utf8(session_id, "session id")).hexdigest()
    return digest[:card.PREFIX_CHARS] + SEPARATOR + digest[card.PREFIX_CHARS:KEY_HEX]


def prefix_of(key: str) -> str:
    """The short prefix of a full key (shown on its card)."""
    match = _KEY.match(key)
    if not match:
        raise ValueError("not a session key")
    return match.group(1)


@dataclass(frozen=True)
class KeyCheck:
    status: str  # VALID, ABSENT, PREFIX_ONLY, MALFORMED
    key: Optional[str] = None  # the full key (lower case, trimmed) when VALID
    notice: Optional[Notice] = None  # why, for PREFIX_ONLY and MALFORMED

    @property
    def prefix(self) -> Optional[str]:
        return None if self.key is None else self.key[:card.PREFIX_CHARS]


def check_key(value: Any) -> KeyCheck:
    """Classify a key given to a save. Surrounding spaces and letter case are
    forgiven; None or an empty text is "no key"."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return KeyCheck(ABSENT)
    if not isinstance(value, str):
        return KeyCheck(MALFORMED, notice=Notice("session.key_malformed", {}))
    text = value.strip().lower()
    if _KEY.match(text):
        return KeyCheck(VALID, text)
    if _BARE_PREFIX.match(text):
        return KeyCheck(PREFIX_ONLY, notice=Notice("session.key_prefix_only", {"prefix": text}))
    return KeyCheck(MALFORMED, notice=Notice("session.key_malformed", {}))


@dataclass(frozen=True)
class Owner:
    """Whose card a save writes. ``refusal``: write nothing (a bare prefix or
    a malformed key). ``prefix`` None and no refusal: an orphan card."""

    prefix: Optional[str] = None
    refusal: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    status: str = ABSENT  # the KeyCheck status

    @property
    def refused(self) -> bool:
        return self.refusal is not None


def card_owner(workspace: paths.Workspace, value: Any) -> Owner:
    """Acceptance table, key side:

    * no key: orphan card;
    * bare prefix or malformed key: refused, nothing is written;
    * well-formed key with no session record: orphan card, and a notice
      saying so;
    * key of a recorded session: that session's card.
    """
    checked = check_key(value)
    if checked.status == ABSENT:
        return Owner()
    if checked.status != VALID:
        return Owner(refusal=checked.notice, status=checked.status)
    if not is_known(workspace, checked.key):
        return Owner(notices=(Notice("session.key_unknown", {}),), status=VALID)
    return Owner(prefix=checked.prefix, status=VALID)


# ---------------------------------------------------------------------------
# record
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SessionRecord:
    key: str
    client: str
    first_event: datetime.datetime
    last_event: datetime.datetime
    closed: Optional[datetime.datetime] = None
    close_reason: Optional[str] = None
    extra: Mapping[str, Any] = field(default_factory=dict)  # fields of later versions, kept

    @property
    def prefix(self) -> str:
        return self.key[:card.PREFIX_CHARS]


_OK, _MISSING, _BAD, _NEWER = "ok", "missing", "bad", "newer"
_FIELDS = ("key", "client", "first_event", "last_event", "closed", "close_reason")


def _stamp(when: datetime.datetime) -> str:
    return card.aware(when).astimezone(datetime.timezone.utc).isoformat(timespec="seconds")


def _time(value: Any) -> Optional[datetime.datetime]:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def _parse_record(data: Any, path: str) -> Optional[SessionRecord]:
    if not isinstance(data, dict):
        return None
    key, client = data.get("key"), data.get("client")
    if not isinstance(key, str) or not _KEY.match(key) or not isinstance(client, str):
        return None
    first, last = _time(data.get("first_event")), _time(data.get("last_event"))
    if first is None or last is None:
        return None
    closed = data.get("closed")
    closed_at = None if closed is None else _time(closed)
    if closed is not None and closed_at is None:
        return None
    reason = data.get("close_reason")
    extra = {k: v for k, v in data.items() if k not in _FIELDS and k != formats.VERSION_FIELD}
    return SessionRecord(key, client, first, last, closed_at,
                         reason if isinstance(reason, str) else None, extra)


def _load(workspace: paths.Workspace, path: str) -> tuple[str, Optional[SessionRecord]]:
    """State and record of one record file. A record whose key does not
    belong to its file name (copied or renamed by hand) is not readable."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return _MISSING, None
    except OSError:
        return _BAD, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _BAD, None
    status = formats.check(formats.SESSION_RECORD, data)
    if status == formats.NEWER:
        return _NEWER, None
    if status != formats.OK:  # no older format exists yet
        return _BAD, None
    record = _parse_record(data, path)
    if record is None or os.path.normcase(os.path.abspath(workspace.session_record(record.key))) \
            != os.path.normcase(os.path.abspath(path)):
        return _BAD, None
    return _OK, record


def _serialize(record: SessionRecord) -> bytes:
    body: dict[str, Any] = dict(record.extra)
    body.update({
        "key": record.key,
        "client": record.client,
        "first_event": _stamp(record.first_event),
        "last_event": _stamp(record.last_event),
        "closed": None if record.closed is None else _stamp(record.closed),
        "close_reason": record.close_reason,
    })
    return (json.dumps(formats.stamp(formats.SESSION_RECORD, body), ensure_ascii=False, indent=2)
            + "\n").encode("utf-8")


def _write(workspace: paths.Workspace, record: SessionRecord) -> SessionRecord:
    fsio.write_workspace_file(workspace, workspace.session_record(record.key), _serialize(record))
    return record


def read_record(workspace: paths.Workspace, key: str) -> Optional[SessionRecord]:
    """The record of a full key; None when there is none or it cannot be read
    (a newer format included)."""
    if not isinstance(key, str) or not _KEY.match(key):
        return None
    state, record = _load(workspace, workspace.session_record(key))
    return record if state == _OK and record.key == key else None


def is_known(workspace: paths.Workspace, key: str) -> bool:
    """A session record exists for this key. A record written by a newer
    engine counts (it cannot be read, but the session was seen)."""
    if not isinstance(key, str) or not _KEY.match(key):
        return False
    state, record = _load(workspace, workspace.session_record(key))
    return state == _NEWER or (state == _OK and record.key == key)


def touch(workspace: paths.Workspace, key: str, client: str,
          now: Optional[datetime.datetime] = None) -> Optional[SessionRecord]:
    """Record an event of the session (the hook calls this on every event it
    sees): first event kept, last event moved forward. A closed record seen
    again is opened again. Never waits for the vault lock. Returns the
    record, or None when a newer engine's record is left alone. ValueError
    for a malformed key or empty client; OSError when the workspace cannot
    be written (the old record stays)."""
    if not _KEY.match(key):
        raise ValueError("not a session key")
    _utf8(client, "client")
    when = card.aware(now)
    state, old = _load(workspace, workspace.session_record(key))
    if state == _NEWER:
        return None
    if state == _OK and old.key == key:
        record = SessionRecord(key, client, min(old.first_event, when), max(old.last_event, when),
                               None, None, old.extra)
    else:
        record = SessionRecord(key, client, when, when)
    return _write(workspace, record)


def close(workspace: paths.Workspace, key: str, now: Optional[datetime.datetime] = None
          ) -> Optional[SessionRecord]:
    """Close a session on the client's session-end event. None when there is
    no readable record (nothing to close)."""
    record = read_record(workspace, key)
    if record is None:
        return None
    if record.closed is not None:
        return record
    when = card.aware(now)
    return _write(workspace, SessionRecord(record.key, record.client, record.first_event,
                                           max(record.last_event, when), when, CLOSED_BY_EVENT,
                                           record.extra))


def records(workspace: paths.Workspace) -> list[SessionRecord]:
    """Every readable record of the workspace, oldest last event first."""
    found = []
    for path in _record_files(workspace):
        state, record = _load(workspace, path)
        if state == _OK:
            found.append(record)
    return sorted(found, key=lambda r: r.last_event)


def scan_records(workspace: paths.Workspace) -> tuple[list[SessionRecord], int]:
    """As :func:`records`, and how many record files could not be read
    (damaged, or written by a newer engine): the health report says
    "unknown" instead of counting them as nothing. OSError when the folder
    exists but cannot be listed."""
    try:
        with os.scandir(workspace.sessions_dir) as entries:
            files = [e.path for e in entries if e.name.endswith(".json") and not e.name.startswith(".")
                     and e.is_file(follow_symlinks=False)]
    except FileNotFoundError:
        return [], 0
    found, unreadable = [], 0
    for path in files:
        state, record = _load(workspace, path)
        if state == _OK:
            found.append(record)
        elif state in (_BAD, _NEWER):
            unreadable += 1
    return sorted(found, key=lambda r: r.last_event), unreadable


def _record_files(workspace: paths.Workspace) -> list[str]:
    try:
        with os.scandir(workspace.sessions_dir) as entries:
            return [e.path for e in entries
                    if e.name.endswith(".json") and not e.name.startswith(".")
                    and e.is_file(follow_symlinks=False)]
    except OSError:
        return []


def is_open(record: SessionRecord, now: Optional[datetime.datetime] = None) -> bool:
    """The open session: not closed, last event within the
    open window."""
    return record.closed is None and card.is_recent(record.last_event, card.aware(now))


def open_prefixes(workspace: paths.Workspace, now: Optional[datetime.datetime] = None) -> frozenset[str]:
    """Card prefixes of the open sessions (for ``memory.card`` readers)."""
    when = card.aware(now)
    return frozenset(r.prefix for r in records(workspace) if is_open(r, when))


def close_stale(workspace: paths.Workspace, now: Optional[datetime.datetime] = None
                ) -> tuple[SessionRecord, ...]:
    """Close the records the open window has passed (closing time: last
    event + window). Returns the records closed by this call (save debt is
    worked out from them). A record that cannot be written stays
    as it is and is not returned."""
    when = card.aware(now)
    closed = []
    for record in records(workspace):
        if record.closed is not None or is_open(record, when):
            continue
        done = SessionRecord(record.key, record.client, record.first_event, record.last_event,
                             record.last_event + card.open_window(), CLOSED_BY_TIME, record.extra)
        try:
            closed.append(_write(workspace, done))
        except OSError:
            continue
    return tuple(closed)


def prune(workspace: paths.Workspace, now: Optional[datetime.datetime] = None) -> int:
    """Remove closed records older than ``closed_session_keep_days`` (from
    their closing time) and unreadable record files not changed for as long.
    Records of a newer engine are left alone. Returns how many went."""
    when = card.aware(now)
    keep = datetime.timedelta(days=settings.default("closed_session_keep_days"))
    removed = 0
    for path in _record_files(workspace):
        state, record = _load(workspace, path)
        if state == _OK:
            expired = record.closed is not None and when - record.closed > keep
        elif state == _BAD:
            try:
                changed = datetime.datetime.fromtimestamp(os.stat(path).st_mtime, datetime.timezone.utc)
            except OSError:
                continue
            expired = when - changed > keep
        else:
            expired = False
        if expired:
            try:
                removed += bool(fsio.remove_workspace_file(workspace, path))
            except OSError:
                continue
    return removed


# ---------------------------------------------------------------------------
# saving a card (what the save command calls)
# ---------------------------------------------------------------------------
def save_card(gate: fsio.Gate, key: Any, content: card.CardInput, *,
              now: Optional[datetime.datetime] = None, preview: bool = False,
              cwd: Optional[str] = None) -> card.Outcome:
    """Write the card of a save: the key is checked
    (:func:`card_owner`); a bare prefix or a malformed key writes nothing
    (ERROR with the session notice; every card stays byte for byte); no key
    or an unknown key writes a new orphan card (an unknown key says so in
    ``notices``); a recorded session's key writes or updates that session's
    card. Open sessions' cards are left out of the size warning. Everything
    else is :func:`engine.memory.card.save_card`."""
    when = card.aware(now)
    owner = card_owner(gate.workspace, key)
    if owner.refused:
        return card.Outcome(card.ERROR, paths.ROLES[card.ROLE], notice=owner.refusal, preview=preview)
    return card.save_card(gate, content, prefix=owner.prefix, now=when,
                          open_prefixes=open_prefixes(gate.workspace, when),
                          notices=owner.notices, preview=preview, cwd=cwd)


# ---------------------------------------------------------------------------
# one-step save: what the save command and the separate save
# commands (record, topic, lesson) call
# ---------------------------------------------------------------------------
PART_CARD, PART_TOPICS, PART_LESSONS, PART_RECEIPT = "card", "topics", "lessons", "receipt"
SAVE_PARTS = (PART_CARD, PART_TOPICS, PART_LESSONS, PART_RECEIPT)  # also the order of the steps
_ENVELOPE = ("session_key", "client", "repeat_key")
SAVE_COMMAND = "save"
PART_ARCHIVE = "archive"  # the archiving step of a save; not a request part

DONE = "done"  # every step written or unchanged
PARTIAL = "partial"  # some steps failed, others did not
CONFLICT, ERROR = fsio.CONFLICT, fsio.ERROR  # every step failed (conflict: all of them busy or changed)

_PENDING = "pending"  # progress of a step that started and has not ended well (yet)


@dataclass(frozen=True)
class Step:
    """One step of a save. ``name``: ``card``, ``topics[i]``, ``lessons[i]``
    or ``receipt``. ``status``: the four write statuses (what it would do,
    in a preview). ``repeated``: done by an earlier run of the same request
    with the same content, not run again."""

    name: str
    status: str
    paths: tuple[str, ...] = ()
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    secrets: tuple[Any, ...] = ()  # secretscan.Place
    data: Mapping[str, Any] = field(default_factory=dict)
    repeated: bool = False

    @property
    def ok(self) -> bool:
        return self.status in (fsio.WRITTEN, fsio.UNCHANGED)

    @property
    def secret_refused(self) -> bool:
        return not self.ok and any(p.action == secretscan.REFUSED for p in self.secrets)


@dataclass(frozen=True)
class SaveResult:
    """``status``: DONE, PARTIAL, CONFLICT or ERROR. ``notice``: why, for a
    request that was not run at all (``steps`` empty) and for PARTIAL /
    failed runs. ``preview``: nothing was written; the statuses say what
    would happen.

    For the command: ``identity`` names the request's progress record
    (:func:`forget_progress` once the input file is gone); ``key_refused``:
    the request carried a full session key in a text field (the input file
    must go, like for a secret); ``hide_key``: the full key the input file
    holds in ``session_key`` (:func:`hide_key_in_input` when the file
    stays)."""

    status: str
    steps: tuple[Step, ...] = ()
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    preview: bool = False
    identity: Optional[str] = None
    repeat_keyed: bool = False
    key_refused: bool = False
    hide_key: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == DONE

    @property
    def paths(self) -> tuple[str, ...]:
        seen: list[str] = []
        for step in self.steps:
            seen += [p for p in step.paths if p not in seen]
        return tuple(seen)

    @property
    def secret_refused(self) -> bool:
        """A step was refused because the request carries a secret (the
        command then removes the input file)."""
        return any(step.secret_refused for step in self.steps)


class _Refused(Exception):
    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


def _list_of_objects(value: Any, name: str) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, Mapping) for v in value):
        raise _Refused(Notice("save.request_invalid", {"field": name}))
    for i, item in enumerate(value):
        if "session_prefix" in item:  # the prefix comes from the session key only
            raise _Refused(Notice("save.request_unknown_field", {"field": f"{name}[{i}].session_prefix"}))
    return list(value)


def _parse_save(request: Any, parts: tuple[str, ...], command: str) -> dict[str, Any]:
    if not isinstance(request, Mapping):
        raise _Refused(Notice("save.request_invalid", {"field": "request"}))
    for name in request:
        if name in SAVE_PARTS and name not in parts:
            raise _Refused(Notice("save.part_not_allowed", {"field": name, "command": command}))
        if name not in SAVE_PARTS and name not in _ENVELOPE:
            raise _Refused(Notice("save.request_unknown_field", {"field": str(name)}))
    if not any(request.get(name) not in (None, [], {}) for name in parts):
        raise _Refused(Notice("save.empty", {}))
    parsed: dict[str, Any] = {}
    for name in ("client", "repeat_key"):
        value = request.get(name)
        if value is not None and (not isinstance(value, str) or not value.strip() or "\n" in value
                                  or "\x00" in value):
            raise _Refused(Notice("save.request_invalid", {"field": name}))
        parsed[name] = value
    if request.get(PART_CARD) is not None:
        try:
            parsed[PART_CARD] = card.parse_request(request[PART_CARD])
        except card.CardError as exc:
            raise _Refused(exc.notice) from None
    parsed[PART_TOPICS] = _list_of_objects(request.get(PART_TOPICS) or [], PART_TOPICS)
    parsed[PART_LESSONS] = _list_of_objects(request.get(PART_LESSONS) or [], PART_LESSONS)
    receipt = request.get(PART_RECEIPT)
    if receipt is not None:
        if not isinstance(receipt, Mapping):
            raise _Refused(Notice("save.request_invalid", {"field": PART_RECEIPT}))
        if "session_prefix" in receipt:
            raise _Refused(Notice("save.request_unknown_field", {"field": PART_RECEIPT + ".session_prefix"}))
        parsed[PART_RECEIPT] = receipt
    return parsed


def _key_fields(value: Any, where: str) -> list[str]:
    """Request fields (never their values) holding a full session key."""
    if isinstance(value, str):
        return [where] if secretscan.has_session_key(value) else []
    if isinstance(value, Mapping):
        return [f for k, v in value.items() for f in _key_fields(v, f"{where}.{k}" if where else str(k))]
    if isinstance(value, list):
        return [f for i, v in enumerate(value) for f in _key_fields(v, f"{where}[{i}]")]
    return []


def _step(name: str, result: Any) -> Step:
    """A step from a ``topics``/``records`` Result or a ``card`` Outcome."""
    if isinstance(result, card.Outcome):
        written = (result.relpath,) if result.status == fsio.WRITTEN else ()
        data = {"action": result.action, "orphan": result.orphan, "length": result.length}
        return Step(name, result.status, written, result.notice, result.notices, result.secrets, data)
    return Step(name, result.status, tuple(result.paths), result.notice, tuple(result.notices),
                tuple(result.secrets), dict(result.data))


# --- progress record (workspace, one per request) ----------------------------
def save_identity(*, command: str, source: Optional[str], repeat_key: Optional[str]) -> Optional[str]:
    """What names a save request: its explicit repeat key, or
    else its input file (every save writes its own, uniquely named one). A
    new input file is a new request, whatever it holds."""
    if repeat_key:
        return "key\x00" + command + "\x00" + repeat_key
    if source:
        return "file\x00" + paths.normalize_relpath(source)
    return None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _content_digest(value: Any) -> str:
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _load_progress(workspace: paths.Workspace, identity: str) -> Optional[dict[str, Any]]:
    path = workspace.save_progress(identity)
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if formats.check(formats.SAVE_PROGRESS, data) != formats.OK or data.get("identity_sha256") != _sha(identity) \
            or not isinstance(data.get("steps"), dict):
        return None
    return data


def _write_progress(workspace: paths.Workspace, identity: str, record: dict[str, Any],
                    now: datetime.datetime) -> bool:
    record["updated"] = _stamp(now)
    body = formats.stamp(formats.SAVE_PROGRESS, record)
    data = (json.dumps(body, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8")
    try:
        fsio.write_workspace_file(workspace, workspace.save_progress(identity), data)
        return True
    except (OSError, ValueError):
        return False


def forget_progress(workspace: paths.Workspace, identity: Optional[str]) -> None:
    """Drop a request's progress (its input file is gone). Best effort."""
    if identity:
        try:
            fsio.remove_workspace_file(workspace, workspace.save_progress(identity))
        except (OSError, ValueError):
            pass


def prune_progress(workspace: paths.Workspace, vault: str, *,
                   now: Optional[datetime.datetime] = None) -> int:
    """Remove progress records whose input file is gone; those named by an
    explicit repeat key only after ``repeat_keep_days`` as well. A record
    whose input file is still there stays, however old (the same file run
    again must not double anything). Returns how many went."""
    when = card.aware(now)
    keep = datetime.timedelta(days=settings.default("repeat_keep_days"))
    removed = 0
    try:
        names = [n for n in os.listdir(workspace.saves_dir) if n.endswith(paths.REQUEST_SUFFIX)]
    except OSError:
        return 0
    for name in names:
        path = os.path.join(workspace.saves_dir, name)
        try:
            with open(path, "rb") as handle:
                data = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            data = None
        status = formats.check(formats.SAVE_PROGRESS, data)
        if status == formats.NEWER:
            continue
        gone = True
        if status == formats.OK and isinstance(data.get("input"), str):
            try:
                gone = not os.path.lexists(paths.from_vault_relpath(vault, data["input"]))
            except ValueError:
                gone = True
        elif status == formats.OK:
            gone = True  # no input file: a repeat key alone
        if status == formats.OK and gone and data.get("repeat_key"):
            updated = _time(data.get("updated"))
            gone = updated is None or when - updated > keep
        if gone:
            try:
                removed += bool(fsio.remove_workspace_file(workspace, path))
            except (OSError, ValueError):
                continue
    return removed


def hide_key_in_input(gate: fsio.Gate, source: str, key: str) -> tuple[Notice, ...]:
    """An input file that stays in the vault holds only the key's prefix
    (the full key is never in the vault): every spelling of the
    full key in it is written back as the prefix, through the gate. The
    progress record keeps the full key, so the same file run again still
    belongs to its session. Returns a notice when it could not be done."""
    try:
        current = gate.read(source)
    except (OSError, fsio.Unreadable):
        return (Notice("commands.input_key_not_hidden", {"path": source}),)
    pattern = re.compile(re.escape(key), re.IGNORECASE)
    text = pattern.sub(key[:card.PREFIX_CHARS], current.text)
    if text == current.text:
        return ()
    result = gate.write(source, text, expected=current.fingerprint)
    return () if result.ok else (Notice("commands.input_key_not_hidden", {"path": source}),)


def _lesson_missing(workspace: paths.Workspace, key: Optional[str], data: Mapping[str, Any],
                    preview: bool, now: datetime.datetime) -> tuple[Notice, ...]:
    """A receipt saved with neither a lesson nor the reason for none is
    reported by the save itself, with its event id to complete the same
    receipt; the turn-end lesson reminder then leaves it alone (product
    owner decision, 2026-12-09: the reminder had the agent write a second
    receipt). The session's work state marks the receipt as checked."""
    path, event_id = data.get("receipt"), data.get("event_id")
    if key and path and not preview:
        record = read_record(workspace, key)
        if record is not None:
            def checked(state: WorkState) -> None:
                if path not in state.receipts_checked:
                    state.receipts_checked.append(path)
            try:
                update(workspace, key, record.client, checked, now=now)
            except (OSError, ValueError):
                pass  # only the turn-end reminder may come as well
    return (Notice("save.lesson_missing", {"path": path or "", "event_id": event_id or ""}),)


# --- the save ------------------------------------------------------------------
def save(gate: fsio.Gate, request: Any, *, cwd: Optional[str], now: Optional[datetime.datetime] = None,
         preview: bool = False, parts: tuple[str, ...] = SAVE_PARTS, command: str = "save",
         source: Optional[str] = None) -> SaveResult:
    """One save request, every part optional::

        {"session_key": "...", "client": "claude-code", "repeat_key": "...",
         "card": {...}, "topics": [{"op": "add", ...}, ...],
         "lessons": [{"lesson", "source", "scope"}, ...], "receipt": {...}}

    Steps in order: card, topics, lessons, and the receipt last. A bare
    prefix or a malformed session key refuses the whole request (nothing is
    written); no key or an unknown key: orphan card and an empty prefix on
    the receipt and the lessons. A full session key in any other field
    refuses the whole request too (``key_refused``). Each step
    is its module's own write (``memory.card``, ``memory.topics``,
    ``records``); a failed step does not stop the next ones: PARTIAL says
    which failed and why. The receipt does not close a lesson candidate the
    same request adds (a *later* receipt closes it).

    **The same request again** (``source``, the input file's in-vault path,
    or an explicit ``repeat_key`` names it; :func:`save_identity`): a
    progress record in the workspace keeps, after every step, the step's
    content digest and what it made (the orphan card's id, the topic's id,
    the candidate's id, the receipt). Run again, a step that ended well with
    the same content is not run (``repeated``); a failed or changed one runs,
    on the same card (an orphan card is updated, never doubled) and the same
    topic (a changed ``add`` updates the topic it made). A new input file is
    a new request, even with the same content. Without a name nothing is
    remembered.

    ``parts`` limits the parts a command accepts (``record``: receipt only;
    ``topic``: topics; ``lesson``: lessons). ``preview``: nothing is written
    to the vault and no lock is taken; the steps say what they would do."""
    from engine import records as worklog
    from engine.memory import archive, topics

    when = card.aware(now)
    raw_key = request.get("session_key") if isinstance(request, Mapping) else None
    try:
        parsed = _parse_save(request, parts, command)
    except _Refused as exc:
        return SaveResult(ERROR, (), exc.notice, preview=preview)
    identity = save_identity(command=command, source=source, repeat_key=parsed["repeat_key"])
    record = (_load_progress(gate.workspace, identity) if identity else None) or {
        "identity_sha256": _sha(identity) if identity else None, "input": source,
        "repeat_key": bool(parsed["repeat_key"]), "session_key": None, "created": _stamp(when), "steps": {}}
    checked = check_key(raw_key)
    hide = checked.key if checked.status == VALID else None
    key: Any = raw_key
    stored = record.get("session_key")
    if checked.status == PREFIX_ONLY and isinstance(stored, str) and _KEY.match(stored) \
            and stored[:card.PREFIX_CHARS] == raw_key.strip().lower():
        key = stored  # the input file holds the prefix; the workspace kept the key
    fields = _key_fields({k: v for k, v in request.items() if k != "session_key"}, "")
    if fields:
        return SaveResult(ERROR, (), Notice("save.session_key_in_text", {"fields": ", ".join(fields)}),
                          preview=preview, identity=identity, key_refused=True)
    owner = card_owner(gate.workspace, key)
    base = SaveResult(ERROR, preview=preview, identity=identity, repeat_keyed=bool(parsed["repeat_key"]),
                      hide_key=hide)
    if owner.refused:
        return replace(base, notice=owner.refusal)
    notices = list(owner.notices)
    progress_ok = True
    full_key = check_key(key).key if check_key(key).status == VALID else None

    def remember() -> None:
        nonlocal progress_ok
        if identity and progress_ok and not _write_progress(gate.workspace, identity, record, when):
            progress_ok = False
            notices.append(Notice("save.progress_not_saved", {}))

    if full_key and identity and record.get("session_key") != full_key:
        record["session_key"] = full_key  # also in a preview: the input file will hold the prefix only
        remember()

    prefix = owner.prefix or ""
    done: dict[str, Any] = record["steps"]
    plan: list[tuple[str, Any, Any]] = []  # (name, content digest, run(previous) -> (result, ref))
    if PART_CARD in parsed:
        def run_card(previous: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
            card_id = None
            if owner.prefix is None:
                card_id = (previous.get("ref") or {}).get("card_id") or card.new_card_id()
                if not preview:  # before writing: a run cut short finds the same card again
                    done[PART_CARD] = {"digest": previous.get("digest"), "status": _PENDING,
                                       "ref": {"card_id": card_id}}
                    remember()
            outcome = card.save_card(gate, parsed[PART_CARD], prefix=owner.prefix, now=when,
                                     open_prefixes=open_prefixes(gate.workspace, when), preview=preview,
                                     cwd=cwd, card_id=card_id)
            return outcome, {"card_id": outcome.card_id}
        plan.append((PART_CARD, _content_digest([request.get(PART_CARD), owner.prefix]), run_card))
    for i, item in enumerate(parsed[PART_TOPICS]):
        def run_topic(previous: Mapping[str, Any], item: Mapping[str, Any] = item) -> tuple[Any, dict[str, Any]]:
            made = (previous.get("ref") or {}).get("id")
            request_now = dict(item)
            if made and item.get("op") == topics.ADD:  # changed after it made its topic: update that one
                request_now = {k: v for k, v in item.items() if k != "op"}
                request_now.update(op=topics.UPDATE, id=made)
            result = topics.apply(gate, request_now, cwd=cwd, now=when, preview=preview)
            return result, {"id": result.data.get("id") or made}
        plan.append((f"{PART_TOPICS}[{i}]", _content_digest(item), run_topic))
    lesson_ids: list[str] = []
    for i, item in enumerate(parsed[PART_LESSONS]):
        lesson = {**item, "session_prefix": prefix}

        def run_lesson(previous: Mapping[str, Any], lesson: Mapping[str, Any] = lesson) -> tuple[Any, dict[str, Any]]:
            result = worklog.add_lesson(gate, lesson, cwd=cwd, now=when, preview=preview)
            return result, {"id": result.data.get("id")}
        plan.append((f"{PART_LESSONS}[{i}]", _content_digest(lesson), run_lesson))
    if PART_RECEIPT in parsed:
        receipt = dict(parsed[PART_RECEIPT])
        receipt["session_prefix"] = prefix
        if parsed["client"] and "client" not in receipt:
            receipt["client"] = parsed["client"]

        def run_receipt(previous: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
            asked = dict(receipt)
            made = (previous.get("ref") or {}).get("event_id")
            if made and "event_id" not in asked:  # changed after it made its receipt: that receipt
                asked["event_id"] = made
            result = worklog.write_receipt(gate, asked, cwd=cwd, now=when, preview=preview,
                                           keep_lessons=[i for i in lesson_ids if i])
            if result.ok and not any(str(asked.get(k) or "").strip() for k in ("lesson", "lesson_none_reason")):
                result = replace(result, notices=result.notices + _lesson_missing(
                    gate.workspace, full_key if owner.prefix else None, result.data, preview, when))
            return result, {"receipt": result.data.get("receipt"), "event_id": result.data.get("event_id")}
        plan.append((PART_RECEIPT, _content_digest(receipt), run_receipt))

    steps: list[Step] = []
    for name, digest, run in plan:
        previous = done.get(name) or {}
        if previous.get("digest") == digest and previous.get("status") in (fsio.WRITTEN, fsio.UNCHANGED):
            step = Step(name, fsio.UNCHANGED, notices=(Notice("save.step_repeated", {"step": name}),),
                        data={"earlier": previous.get("status"), **(previous.get("ref") or {})}, repeated=True)
        else:
            result, ref = run(previous)
            step = _step(name, result)
            if step.ok and not preview:
                done[name] = {"digest": digest, "status": step.status, "ref": ref}
                remember()
        if name.startswith(PART_LESSONS + "["):
            lesson_ids.append(step.data.get("id"))
        steps.append(step)

    if command == SAVE_COMMAND:  # a file over its cap is archived by the same call
        prefixes = open_prefixes(gate.workspace, when) | ({owner.prefix} if owner.prefix else set())
        collected = archive.collect(gate, open_prefixes=prefixes, now=when, preview=preview)
        if collected.needed or collected.status != archive.UNCHANGED:
            steps.append(Step(PART_ARCHIVE, collected.status, collected.paths, collected.notice,
                              collected.notices, data=collected.as_json()))
            if not collected.ok:
                notices.append(Notice("save.archive_failed", {}))

    # The archive step never makes a save partial: what the request asked for
    # is saved, and the next save (or the archive command) completes it.
    failed = [s for s in steps if not s.ok and s.name != PART_ARCHIVE]
    if not failed:
        status, notice = DONE, None
    elif len(failed) < len([s for s in steps if s.name != PART_ARCHIVE]):
        status, notice = PARTIAL, Notice("save.partial", {"failed": ", ".join(s.name for s in failed)})
    else:
        status = CONFLICT if all(s.status == CONFLICT for s in failed) else ERROR
        notice = Notice("save.failed", {"failed": ", ".join(s.name for s in failed)})
    return replace(base, status=status, steps=tuple(steps), notice=notice, notices=tuple(notices))


# ---------------------------------------------------------------------------
# input folder: old input files, for the save result and
# the health report
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class InboxReport:
    count: int  # input files older than ``stale_inbox_days``
    oldest: Optional[datetime.timedelta] = None  # age of the oldest one


def stale_inputs(vault: str, *, now: Optional[datetime.datetime] = None,
                 exclude: Iterable[str] = ()) -> InboxReport:
    """Input files left in the vault's input folder for more than
    ``stale_inbox_days`` (by modification time): how many, and the oldest
    one's age. ``exclude``: paths not to count (the command's own file).
    Read only; a folder that cannot be listed counts nothing."""
    when = card.aware(now)
    limit = datetime.timedelta(days=settings.default("stale_inbox_days"))
    skip = {os.path.normcase(os.path.abspath(p)) for p in exclude}
    ages: list[datetime.timedelta] = []
    try:
        with os.scandir(paths.vault_layout(vault).inbox_dir) as entries:
            for entry in entries:
                if os.path.normcase(os.path.abspath(entry.path)) in skip:
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    changed = datetime.datetime.fromtimestamp(entry.stat(follow_symlinks=False).st_mtime,
                                                              datetime.timezone.utc)
                except OSError:
                    continue
                if when - changed > limit:
                    ages.append(when - changed)
    except OSError:
        return InboxReport(0)
    return InboxReport(len(ages), max(ages) if ages else None)


# ===========================================================================
# The session's work state
#
# Kept in the session record's ``work`` field (a field older readers keep
# untouched). Only *this session's own* writes count: paths an edit tool
# reports, and vault notes a shell command changed whose path or folder is
# in the command text. Never stored: message text, command text, file
# content.
# ===========================================================================
WORK_FIELD = "work"
NOTE_SUFFIXES = (".md", ".markdown")  # the index's MARKDOWN_SUFFIXES (a test keeps them equal)
UNKNOWN_TOOL = ""  # tool id key when the client gives none

DEBT_NONE = ""
DEBT_OWED = "owed"  # closed with an open edit window and no receipt after it
DEBT_PENDING = "pending"  # closed while the receipts could not be checked (vault lock busy)


@dataclass
class WorkState:
    """What the hooks keep about one session's own work. Times are aware.

    * edit window: opened by the first observed edit after the last receipt
      of this session; closed by a receipt written after it opened
      (:func:`settle_window`); edits made after that receipt open the next
      window at once (``path_times``: when each path of the window was last
      edited). ``reminded``: the turn end already asked for a save in this
      window (never twice).
    * ``no_save``: the user's no-save mark was seen: no reminders, no debt.
    * ``pending``: reminders for the next real message, as catalogue keys and
      parameters (``{"key", "params"}``), never as text.
    """

    edited: bool = False
    knowledge_edited: bool = False
    window_opened: Optional[datetime.datetime] = None
    window_paths: list[str] = field(default_factory=list)
    path_times: dict[str, str] = field(default_factory=dict)
    last_edit: Optional[datetime.datetime] = None
    reminded: bool = False
    interim_asked: bool = False
    last_window_opened: Optional[datetime.datetime] = None
    last_window_closed: Optional[datetime.datetime] = None
    last_window_count: int = 0
    no_save: bool = False
    shell_started: dict[str, int] = field(default_factory=dict)
    shell_targets: dict[str, list[str]] = field(default_factory=dict)
    pending: list[dict[str, Any]] = field(default_factory=list)
    receipts_checked: list[str] = field(default_factory=list)
    debt: str = DEBT_NONE
    debt_shown: bool = False
    mode_told: Optional[str] = None  # the no-prompt permission mode last told this session

    @property
    def window_open(self) -> bool:
        return self.window_opened is not None

    def open_at(self, when: datetime.datetime, closed: Optional[datetime.datetime] = None) -> bool:
        """Was an edit window of this session open at ``when``? A session
        ``closed`` by then had no open window any more."""
        if closed is not None and closed <= when:
            return False
        if self.window_opened is not None and self.window_opened <= when:
            return True
        return (self.last_window_opened is not None and self.last_window_closed is not None
                and self.last_window_opened <= when < self.last_window_closed)

    def to_json(self) -> dict[str, Any]:
        def stamp(when: Optional[datetime.datetime]) -> Optional[str]:
            return None if when is None else _stamp(when)
        return {
            "edited": self.edited, "knowledge_edited": self.knowledge_edited,
            "window_opened": stamp(self.window_opened), "window_paths": list(self.window_paths),
            "path_times": dict(self.path_times), "last_edit": stamp(self.last_edit),
            "reminded": self.reminded, "interim_asked": self.interim_asked,
            "last_window_opened": stamp(self.last_window_opened),
            "last_window_closed": stamp(self.last_window_closed),
            "last_window_count": self.last_window_count, "no_save": self.no_save,
            "shell_started": dict(self.shell_started), "shell_targets": dict(self.shell_targets),
            "pending": list(self.pending),
            "receipts_checked": list(self.receipts_checked), "debt": self.debt,
            "debt_shown": self.debt_shown, "mode_told": self.mode_told,
        }

    @classmethod
    def from_json(cls, data: Any) -> "WorkState":
        """Tolerant: a missing or damaged field takes its default."""
        if not isinstance(data, Mapping):
            return cls()

        def flag(name: str) -> bool:
            return data.get(name) is True

        def texts(name: str) -> list[str]:
            value = data.get(name)
            return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

        shell = data.get("shell_started")
        times = data.get("path_times")
        targets = data.get("shell_targets")
        pending = data.get("pending")
        count = data.get("last_window_count")
        debt = data.get("debt")
        return cls(
            edited=flag("edited"), knowledge_edited=flag("knowledge_edited"),
            window_opened=_time(data.get("window_opened")), window_paths=texts("window_paths"),
            path_times={k: v for k, v in times.items() if isinstance(k, str) and _time(v) is not None}
            if isinstance(times, Mapping) else {},
            last_edit=_time(data.get("last_edit")),
            reminded=flag("reminded"), interim_asked=flag("interim_asked"),
            last_window_opened=_time(data.get("last_window_opened")),
            last_window_closed=_time(data.get("last_window_closed")),
            last_window_count=count if isinstance(count, int) and not isinstance(count, bool) else 0,
            no_save=flag("no_save"),
            shell_started={k: v for k, v in shell.items() if isinstance(k, str) and isinstance(v, int)
                           and not isinstance(v, bool)} if isinstance(shell, Mapping) else {},
            shell_targets={k: [p for p in v if isinstance(p, str)] for k, v in targets.items()
                           if isinstance(k, str) and isinstance(v, list)} if isinstance(targets, Mapping) else {},
            pending=[p for p in pending if isinstance(p, Mapping) and isinstance(p.get("key"), str)
                     and isinstance(p.get("params", {}), Mapping)] if isinstance(pending, list) else [],
            receipts_checked=texts("receipts_checked"),
            debt=debt if debt in (DEBT_NONE, DEBT_OWED, DEBT_PENDING) else DEBT_NONE,
            debt_shown=flag("debt_shown"),
            mode_told=data.get("mode_told") if isinstance(data.get("mode_told"), str) else None,
        )


def work_of(record: SessionRecord) -> WorkState:
    return WorkState.from_json(record.extra.get(WORK_FIELD))


def _with_work(record: SessionRecord, state: WorkState, **changes: Any) -> SessionRecord:
    extra = dict(record.extra)
    extra[WORK_FIELD] = state.to_json()
    return replace(record, extra=extra, **changes)


def update(workspace: paths.Workspace, key: str, client: str, change=None, *,
           now: Optional[datetime.datetime] = None) -> Optional[tuple[SessionRecord, WorkState, Any]]:
    """:func:`touch` and a change of the work state in one write: the hooks'
    way to record an event. ``change(state)`` edits the state in place and
    may return a value (handed back). None when a newer engine's record is
    left alone. Same errors as :func:`touch`. Two hooks of one session
    writing at the same instant: the last write wins (known limit; a lost
    edit only costs a reminder, never data)."""
    if not _KEY.match(key):
        raise ValueError("not a session key")
    _utf8(client, "client")
    when = card.aware(now)
    state_, old = _load(workspace, workspace.session_record(key))
    if state_ == _NEWER:
        return None
    if state_ == _OK and old.key == key:
        record = SessionRecord(key, client, min(old.first_event, when), max(old.last_event, when),
                               None, None, old.extra)
    else:
        record = SessionRecord(key, client, when, when)
    work = work_of(record)
    value = change(work) if change is not None else None
    return _write(workspace, _with_work(record, work)), work, value


def read_work(workspace: paths.Workspace, key: str) -> Optional[WorkState]:
    record = read_record(workspace, key)
    return None if record is None else work_of(record)


# --- the edit window ---------------------------------------------------------
def record_edits(state: WorkState, relpaths: Iterable[str], now: datetime.datetime) -> list[str]:
    """Count observed edits (in-vault stored paths). The first edit after the
    last receipt opens a new window (a receipt, then a new
    edit: a new window). Returns the paths new to the window."""
    added = []
    limit = settings.default("edit_window_max_paths")
    when = card.aware(now)
    for rel in relpaths:
        if not state.window_open:
            state.window_opened, state.window_paths, state.path_times = when, [], {}
            state.reminded = state.interim_asked = False
        state.edited = True
        state.last_edit = when if state.last_edit is None else max(state.last_edit, when)
        if rel.split("/")[0].casefold() == paths.ROLES["knowledge_dir"].casefold():
            state.knowledge_edited = True
        if rel not in state.window_paths:
            added.append(rel)
            if len(state.window_paths) < limit:
                state.window_paths.append(rel)
        if rel in state.window_paths:
            state.path_times[rel] = _stamp(when)
    return added


def close_window(state: WorkState, closed_at: datetime.datetime) -> None:
    """A receipt was written after the window opened: the window closes;
    a reminder still waiting for it goes. Edits made after the receipt
    (later second) open the next window at once."""
    state.last_window_opened, state.last_window_closed = state.window_opened, closed_at
    state.last_window_count = len(state.window_paths)
    later = sorted(((_time(t), rel) for rel, t in state.path_times.items()
                    if _time(t) is not None and _whole_second(_time(t)) > closed_at), key=lambda x: x[0])
    state.window_opened, state.window_paths, state.path_times = None, [], {}
    state.reminded = state.interim_asked = False
    state.pending = [p for p in state.pending if not p.get("window")]
    if later:  # edited after the receipt: the next window is already open
        state.window_opened = later[0][0]
        state.window_paths = [rel for _, rel in later]
        state.path_times = {rel: _stamp(when) for when, rel in later}
    elif state.last_edit is not None and _whole_second(state.last_edit) > closed_at:
        state.window_opened = state.last_edit  # its path was beyond the kept ones


def _whole_second(when: datetime.datetime) -> datetime.datetime:
    return when.replace(microsecond=0)


def _closing_time(record: SessionRecord) -> datetime.datetime:
    """When the session closed, or will close if no event comes."""
    return record.closed if record.closed is not None else record.last_event + card.open_window()


def settle_window(gate: fsio.Gate, key: str, state: WorkState, *,
                  others: Optional[Iterable[tuple[str, WorkState, Optional[datetime.datetime]]]] = None
                  ) -> Optional[datetime.datetime]:
    """Close the open edit window when a receipt written after it opened
    exists: one of this session (its prefix), or a keyless
    one when this was the only session with an open window at the
    receipt's time (several waiting: none is closed; a session closed by
    then does not count). The newest such receipt closes it; edits after it
    open the next window (:func:`close_window`). ``others``: the other
    sessions' (key, state, closing time), read from the workspace when None.
    Returns the receipt time that closed the window, or None. Reads only."""
    from engine import records as worklog

    if not state.window_open:
        return None
    opened = _whole_second(state.window_opened)  # receipts carry whole seconds
    since = state.window_opened.date() - datetime.timedelta(days=1)  # local day of a receipt may lag the UTC day

    def after(found: Any) -> list[datetime.datetime]:
        if found.status != "ok":
            return []
        return [r.created for r in found.receipts if r.created is not None and r.created >= opened]

    closing = after(worklog.digest(gate, session_prefix=key[:card.PREFIX_CHARS], since=since))
    keyless = after(worklog.digest(gate, session_prefix="", since=since))
    if keyless:
        if others is None:
            others = [(r.key, work_of(r), _closing_time(r)) for r in records(gate.workspace) if r.key != key]
        others = [(k, s, c) for k, s, c in others if k != key]
        closing += [t for t in keyless if not any(s.open_at(t, c) for _, s, c in others)]
    if not closing:
        return None
    newest = max(closing)
    close_window(state, newest)
    return newest


# --- save debt (worked out when sessions close) ----------
def _debt_of(state: WorkState) -> str:
    return DEBT_OWED if state.window_open and not state.no_save else DEBT_NONE


def close_with_debt(gate: fsio.Gate, key: str, *, now: Optional[datetime.datetime] = None,
                    settle: bool = True) -> Optional[SessionRecord]:
    """The client's session-end event: settle the edit window against the
    receipts, note the debt, close the record. ``settle`` False (the vault
    lock was busy): the receipts are not read, the debt stays ``pending``
    and the next opening works it out. None when there is no record."""
    record = read_record(gate.workspace, key)
    if record is None:
        return None
    when = card.aware(now)
    state = work_of(record)
    if settle:
        settle_window(gate, key, state)
        state.debt = _debt_of(state)
    else:
        state.debt = DEBT_PENDING if state.window_open and not state.no_save else DEBT_NONE
    closed = record.closed if record.closed is not None else when
    reason = record.close_reason if record.closed is not None else CLOSED_BY_EVENT
    return _write(gate.workspace, _with_work(record, state, last_event=max(record.last_event, when),
                                              closed=closed, close_reason=reason))


def close_stale_with_debt(gate: fsio.Gate, *, now: Optional[datetime.datetime] = None,
                          settle: bool = True) -> tuple[SessionRecord, ...]:
    """At each opening: close the records the open window has
    passed (as :func:`close_stale`), noting their debt; records closed with
    a pending debt are worked out too. ``settle`` False: no receipt is read;
    newly closed records with an open window keep a pending debt. Returns
    the records written. A record that cannot be written is left as it is."""
    when = card.aware(now)
    every = records(gate.workspace)
    states = {r.key: work_of(r) for r in every}
    written = []
    for record in every:
        state = states[record.key]
        stale = record.closed is None and not is_open(record, when)
        if not stale and not (record.closed is not None and state.debt == DEBT_PENDING and settle):
            continue
        if settle:
            settle_window(gate, record.key, state,
                          others=[(r.key, states[r.key], _closing_time(r)) for r in every if r.key != record.key])
            state.debt = _debt_of(state)
        elif stale:
            state.debt = DEBT_PENDING if _debt_of(state) == DEBT_OWED else DEBT_NONE
        changes: dict[str, Any] = {}
        if stale:
            changes = {"closed": record.last_event + card.open_window(), "close_reason": CLOSED_BY_TIME}
        try:
            written.append(_write(gate.workspace, _with_work(record, state, **changes)))
        except OSError:
            continue
    return tuple(written)


@dataclass(frozen=True)
class DebtReport:
    count: int  # sessions closed with edits and no receipt after them
    keys: tuple[str, ...] = ()  # their keys (workspace only)


def debt_report(workspace: paths.Workspace, *, days: int, now: Optional[datetime.datetime] = None,
                unshown_only: bool = False) -> DebtReport:
    """Save debt of the last ``days`` days (by closing time): the opening
    shows the last ``save_debt_window_days`` once (``unshown_only``), the
    health report the last ``closed_session_keep_days``."""
    when = card.aware(now)
    limit = datetime.timedelta(days=days)
    keys = []
    for record in records(workspace):
        state = work_of(record)
        if record.closed is None or state.debt != DEBT_OWED or when - record.closed > limit:
            continue
        if unshown_only and state.debt_shown:
            continue
        keys.append(record.key)
    return DebtReport(len(keys), tuple(keys))


@dataclass(frozen=True)
class Coverage:
    """Receipt coverage for the health report. ``edited``:
    sessions closed (or past the open window) in the last ``days`` days
    with observed edits, the no-save mark left out; ``covered``: of them,
    those whose every edit is followed by a receipt (the debt rule's own
    test, :func:`settle_window`); ``missing``: their keys (workspace only).
    ``open_edited``: open sessions with edits (still working). ``stale``:
    records past the open window and not closed yet (the next opening
    closes them); ``stale_owing``: of them, those with edits and no receipt."""

    edited: int = 0
    covered: int = 0
    missing: tuple[str, ...] = ()
    open_edited: int = 0
    stale: tuple[str, ...] = ()
    stale_owing: tuple[str, ...] = ()
    unreadable: int = 0  # record files that could not be read: the counts may be short


def coverage(gate: fsio.Gate, *, days: int, now: Optional[datetime.datetime] = None) -> Coverage:
    """How many sessions with edits left a receipt, worked out the way the
    opening works out the save debt, without writing anything (the edit
    windows are settled in memory only). Reads the receipts of the sessions
    whose window is still open."""
    when = card.aware(now)
    limit = datetime.timedelta(days=days)
    every, unreadable = scan_records(gate.workspace)
    states = {r.key: work_of(r) for r in every}
    others = [(r.key, states[r.key], _closing_time(r)) for r in every]
    edited = covered = open_edited = 0
    missing: list[str] = []
    stale: list[str] = []
    stale_owing: list[str] = []
    for record in every:
        state = states[record.key]
        if is_open(record, when):
            if state.edited and not state.no_save:
                open_edited += 1
            continue
        if record.closed is None:
            stale.append(record.key)
        if not state.edited or state.no_save or when - _closing_time(record) > limit:
            continue
        settled = WorkState.from_json(state.to_json())  # a copy: the stored state stays as it is
        if settled.window_open:
            settle_window(gate, record.key, settled, others=[o for o in others if o[0] != record.key])
        edited += 1
        if settled.window_open:
            missing.append(record.key)
            if record.closed is None:
                stale_owing.append(record.key)
        else:
            covered += 1
    return Coverage(edited, covered, tuple(missing), open_edited, tuple(stale), tuple(stale_owing), unreadable)


def opening_debt(gate: fsio.Gate, *, now: Optional[datetime.datetime] = None) -> int:
    """How many sessions the next opening would show as save debt, worked
    out as the opening does it (:func:`close_stale_with_debt`, then
    :func:`debt_report` of the last ``save_debt_window_days``, unshown only)
    but in memory: nothing is closed, settled or marked. For the health
    report's dry run of the opening."""
    when = card.aware(now)
    limit = datetime.timedelta(days=settings.default("save_debt_window_days"))
    every = records(gate.workspace)
    states = {r.key: WorkState.from_json(work_of(r).to_json()) for r in every}
    count = 0
    for record in every:
        state = states[record.key]
        closed = record.closed
        stale = closed is None and not is_open(record, when)
        if stale or (closed is not None and state.debt == DEBT_PENDING):
            settle_window(gate, record.key, state,
                          others=[(r.key, states[r.key], _closing_time(r)) for r in every if r.key != record.key])
            state.debt = _debt_of(state)
            if stale:
                closed = record.last_event + card.open_window()
        if closed is None or state.debt != DEBT_OWED or state.debt_shown or when - closed > limit:
            continue
        count += 1
    return count


def mark_debt_shown(workspace: paths.Workspace, keys: Iterable[str]) -> int:
    """The opening showed these debts: not again. Returns how many records
    were written."""
    done = 0
    for key in keys:
        record = read_record(workspace, key)
        if record is None:
            continue
        state = work_of(record)
        if state.debt_shown:
            continue
        state.debt_shown = True
        try:
            _write(workspace, _with_work(record, state))
            done += 1
        except OSError:
            continue
    return done


# ---------------------------------------------------------------------------
# edit observation
# ---------------------------------------------------------------------------
def _visible(rel: str) -> bool:
    """Hidden parts (the system folder and its input folder, Obsidian's
    settings, version control) are not the user's notes."""
    return not any(part.startswith(".") for part in rel.split("/"))


def vault_paths(vault: str, reported: Iterable[str], cwd: Optional[str] = None) -> list[str]:
    """Stored in-vault paths of the files an edit tool reports (absolute, or
    relative to ``cwd``, else to the vault). Files outside the vault and
    hidden parts are left out."""
    found = []
    for item in reported:
        if not isinstance(item, str) or not item or "\x00" in item:
            continue
        path = os.path.expanduser(item)
        if not os.path.isabs(path):
            path = os.path.join(cwd if cwd else vault, path)
        try:
            rel = paths.to_vault_relpath(vault, path)
        except ValueError:
            continue
        if _visible(rel) and rel not in found:
            found.append(rel)
    return found


# Programs that only read, with the flags that would make them write.
_READ_ONLY = {
    "cat": (), "less": (), "more": (), "head": (), "tail": (), "grep": (), "egrep": (), "fgrep": (),
    "rg": (), "ag": (), "ls": (), "wc": (), "file": (), "stat": (), "du": (), "df": (), "pwd": (),
    "echo": (), "printf": (), "which": (), "type": (), "diff": (), "cmp": (), "uniq": (), "cut": (),
    "tr": (), "nl": (), "od": (), "xxd": (), "hexdump": (), "strings": (), "basename": (), "dirname": (),
    "realpath": (), "readlink": (), "date": (), "whoami": (), "true": (), "false": (), "test": (),
    "[": (), "jq": (), "column": (), "md5": (), "md5sum": (), "shasum": (), "sha256sum": (), "cd": (),
    "mdls": (), "export": (), "unset": (), ":": (),
    "tree": ("-o",),
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"),
    "sed": ("-i", "--in-place"), "awk": ("-i",), "sort": ("-o", "--output"),
}
# Programs whose n-th plain argument is an output file (``uniq in out``).
_OUTPUT_ARGUMENT = {"uniq": 2, "xxd": 2}  # boundaries: number-ok (argument position)
# Script text that writes: awk's print redirection, pipe and system();
# sed's ``w``/``W`` command and the ``w`` flag of ``s``. Unsure counts as writing.
_AWK_WRITES = re.compile(r">|\||system\s*\(")
_SED_WRITES = re.compile(r"(?:^|[;{}\s])[wW]\s*\S|/[A-Za-z0-9]*[wW]\s*\S")
_GIT_READ_ONLY = {"status", "log", "diff", "show", "blame", "grep", "ls-files", "rev-parse", "describe",
                  "shortlog", "cat-file", "ls-tree"}
_WRAPPERS = {"env", "command", "time", "nice", "builtin"}
_OPERATOR_CHARS = "();<>|&\n"  # a new line separates commands like ";"
_HARMLESS_TARGETS = {"/dev/null", "/dev/stdout", "/dev/stderr"}
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_GLOB = re.compile(r"[*?\[]")
_QUOTES = ("'", '"')


def _shell_tokens(command: str, platform: Optional[str] = None) -> Optional[list[str]]:
    """Words and operators of a shell command (quotes honoured; a new line
    is an operator); None when it cannot be split (an open quote). On
    Windows a back slash is a path separator, not an escape."""
    windows = paths.current_platform(platform) == paths.WINDOWS
    lexer = shlex.shlex(command.replace("\r\n", "\n"), posix=not windows, punctuation_chars=_OPERATOR_CHARS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    if windows:
        tokens = [t[1:-1] if len(t) > 1 and t[0] in _QUOTES and t[-1] == t[0] else t for t in tokens]
    return tokens


def _is_operator(token: str) -> bool:
    return bool(token) and all(ch in _OPERATOR_CHARS for ch in token)


def _is_separator(token: str) -> bool:
    return _is_operator(token) and "<" not in token and ">" not in token


def _segments(tokens: list[str]) -> list[list[str]]:
    """Simple commands: words and redirections between separators."""
    out: list[list[str]] = [[]]
    for token in tokens:
        if _is_separator(token):
            out.append([])
        else:
            out[-1].append(token)
    return [s for s in out if s]


def _words(segment: list[str]) -> list[str]:
    """The command's words: redirections and their targets left out,
    leading assignments and wrappers (``env``, ``time``...) dropped."""
    words, skip = [], False
    for token in segment:
        if skip:
            skip = False
            continue
        if _is_operator(token):
            skip = True
            continue
        words.append(token)
    while words and (_ASSIGNMENT.match(words[0]) or words[0] in _WRAPPERS):
        words.pop(0)
    return words


def _is_system_segment(segment: list[str]) -> bool:
    entry = naming.ENTRY_FILE
    package = __name__.rsplit(".", 1)[0] + ".commands"
    for i, token in enumerate(segment):
        if os.path.basename(token) == entry:
            return True
        if token == "-m" and i + 1 < len(segment) and segment[i + 1] in (package, package + ".__main__"):
            return True
    return False


_NOTE_COMMAND = "note"
_NOTE_WRITES = frozenset({"edit", "new"})  # protected note writes: the agent's own edits (owner decision)


def _note_input(segment: list[str]) -> Optional[str]:
    """The ``--file`` of a ``note edit``/``note new`` run; None for any other
    system command (save, record, topic, lesson, archive... are not edits)."""
    words = [t for t in segment if not _is_operator(t)]
    plain = [w for w in words if not w.startswith("-")]
    if _NOTE_COMMAND not in plain:
        return None
    rest = plain[plain.index(_NOTE_COMMAND) + 1:]
    if not rest or rest[0] not in _NOTE_WRITES:
        return None
    for i, word in enumerate(words):
        if word == "--file" and i + 1 < len(words):
            return words[i + 1]
        if word.startswith("--file="):
            return word.split("=", 1)[1]
    return None


def note_targets(vault: str, command: str, *, cwd: Optional[str]) -> list[str]:
    """The notes a ``note edit``/``note new`` in the command will write:
    the ``path`` of its input file, read **before** the command runs (a
    successful run removes the file). Stored paths; anything unreadable is
    left out."""
    if not isinstance(command, str):
        return []
    segments = _parse(command) or []
    base = cwd if cwd else vault
    found: list[str] = []
    for segment in segments:
        words = _words(segment)
        if words and words[0] == "cd" and len(words) > 1:
            target = os.path.join(base, os.path.expanduser(words[1]))
            if os.path.isdir(target):
                base = target
            continue
        if not _is_system_segment(segment):
            continue
        source = _note_input(segment)
        if not source:
            continue
        path = os.path.join(base, os.path.expanduser(source))
        try:
            with open(path, "rb") as handle:
                request = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        note = request.get("path") if isinstance(request, Mapping) else None
        if not isinstance(note, str) or not note:
            continue
        for rel in vault_paths(vault, [note], cwd=vault):
            if rel not in found:
                found.append(rel)
    return found


def _parse(command: str, platform: Optional[str] = None) -> Optional[list[list[str]]]:
    tokens = _shell_tokens(command, platform)
    return None if tokens is None else _segments(tokens)


def is_system_command(command: str) -> bool:
    """A part of the command runs one of the system's own commands (the
    entry file, or the command package). Only what that part writes is not
    the session's edit."""
    segments = _parse(command) or [command.split()]
    return any(_is_system_segment(s) for s in segments)


def _redirect_writes(segment: list[str]) -> bool:
    for i, token in enumerate(segment):
        if not (_is_operator(token) and ">" in token):
            continue
        target = segment[i + 1] if i + 1 < len(segment) and not _is_operator(segment[i + 1]) else ""
        if target in _HARMLESS_TARGETS:
            continue
        if token.endswith("&") and (target.isdigit() or target == "-"):  # 2>&1, >&2, >&-
            continue
        return True
    return False


def _segment_reads_only(segment: list[str]) -> bool:
    if _redirect_writes(segment):
        return False
    words = _words(segment)
    if not words:
        return True
    program = os.path.basename(words[0])
    args = words[1:]
    if program == "git":
        sub = next((w for w in args if not w.startswith("-")), "")
        return sub in _GIT_READ_ONLY and not any(w == "--output" or w.startswith("--output=") for w in args)
    if program not in _READ_ONLY:
        return False
    if any(_writes(word, flag) for word in args for flag in _READ_ONLY[program]):
        return False
    plain = [w for w in args if not w.startswith("-")]
    if program == "awk" and any(_AWK_WRITES.search(w) for w in plain):
        return False
    if program == "sed" and any(_SED_WRITES.search(w) for w in plain):
        return False
    if program in _OUTPUT_ARGUMENT and len(plain) >= _OUTPUT_ARGUMENT[program]:
        return False
    return True


def is_read_only_command(command: str) -> bool:
    """True only when every part of the command is a known reading program
    without a writing flag or writing script, and nothing is redirected
    into a file. Anything unsure (command substitution, an unknown program,
    a parse error, the system's own command) is not read only."""
    if "$(" in command or "`" in command or "<(" in command or ">(" in command:
        return False
    segments = _parse(command)
    if segments is None:
        return False
    return all(not _is_system_segment(s) and _segment_reads_only(s) for s in segments)


def _writes(word: str, flag: str) -> bool:
    """``word`` is the writing ``flag``: itself, ``flag=value``, or a short
    flag inside a group of short flags (``-Ei`` holds ``-i``)."""
    if word == flag or word.startswith(flag + "="):
        return True
    short = len(flag) == 2 and flag[0] == "-" and flag[1] != "-"  # boundaries: number-ok
    return short and word.startswith("-") and not word.startswith("--") and flag[1] in word[1:]


def _time_up(deadline: Optional[float]) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _mentioned(vault: str, segments: list[list[str]], cwd: Optional[str],
               deadline: Optional[float]) -> tuple[set[str], set[str]]:
    """Absolute files and folders inside the vault that the commands name
    (relative words against the working folder, ``cd`` followed). A glob is
    expanded only when its fixed part lies inside the vault, and only up to
    ``shell_scan_max_files`` names and the deadline."""
    base = cwd if cwd else vault
    files: set[str] = set()
    folders: set[str] = set()
    limit = settings.default("shell_scan_max_files")
    fold = paths.is_case_insensitive(os.path.realpath(os.path.abspath(vault)))

    def inside(path: str) -> bool:
        return paths.within_vault(vault, path, case_insensitive=fold)

    for segment in segments:
        words = [t for t in segment if not _is_operator(t)]
        changes_folder = bool(words) and words[0] == "cd"
        for word in words:
            if _time_up(deadline):
                return files, folders
            parts = [word] + ([word.split("=", 1)[1]] if "=" in word else [])
            for part in parts:
                if not part or (part is word and part.startswith("-")):
                    continue
                path = os.path.expanduser(part)
                if not os.path.isabs(path):
                    path = os.path.join(base, path)
                glob_at = _GLOB.search(path)
                if glob_at:
                    fixed = os.path.dirname(path[:glob_at.start()]) or base
                    if not inside(fixed):
                        continue
                    candidates = []
                    for item in glob.iglob(path, recursive=True):
                        if len(candidates) >= limit or _time_up(deadline):
                            break
                        candidates.append(item)
                else:
                    candidates = [path]
                for item in candidates:
                    item = os.path.abspath(item)
                    if not inside(item):
                        continue
                    if os.path.isdir(item):
                        folders.add(item)
                        if changes_folder and part is not words[0]:
                            base = item
                    elif os.path.isfile(item):
                        files.add(item)
    return files, folders


def _changed_since(st: os.stat_result, started_ns: int) -> bool:
    """Modified at or after ``started_ns``; a file system that keeps whole
    seconds is compared in whole seconds."""
    second = 1_000_000_000  # boundaries: number-ok (ns per s)
    mtime = st.st_mtime_ns
    if mtime % second == 0:
        return mtime >= started_ns - started_ns % second
    return mtime >= started_ns


def _changed_notes(vault: str, candidates: Iterable[str], started_ns: int,
                   deadline: Optional[float]) -> list[str]:
    changed = []
    for path in sorted(candidates):
        if _time_up(deadline):
            break
        if not path.lower().endswith(NOTE_SUFFIXES):
            continue
        try:
            st = os.stat(path)
            rel = paths.to_vault_relpath(vault, path)
        except (OSError, ValueError):
            continue
        if _visible(rel) and _changed_since(st, started_ns) and rel not in changed:
            changed.append(rel)
    return changed


@dataclass(frozen=True)
class ShellObservation:
    """What one shell command did to the vault: ``edits``, this session's
    own (stored paths)."""

    edits: tuple[str, ...] = ()


def shell_observe(vault: str, command: str, *, cwd: Optional[str], started_ns: int,
                  deadline: Optional[float] = None, targets: Iterable[str] = ()) -> ShellObservation:
    """Vault notes a shell command changed: modified since
    ``started_ns`` (the time stamp taken before the command) **and** named
    in the command text by their path or their folder. The system's own
    commands write nothing of the session's, except ``note edit``/``note
    new`` (owner decision, 2026-12-09): their ``targets`` (:func:`note_targets`,
    read before the command) count when changed. Nothing more when the other
    parts only read. ``deadline``: ``time.monotonic()`` value the work stops
    at (the hook's ceiling)."""
    if not isinstance(command, str) or not command.strip() or _time_up(deadline):
        return ShellObservation()
    segments = _parse(command)
    if segments is None:
        segments = [command.split()]
    noted = _changed_notes(vault, [paths.from_vault_relpath(vault, rel) for rel in targets],
                           started_ns, deadline)
    rest = [s for s in segments if not _is_system_segment(s)]
    substituted = "$(" in command or "`" in command or "<(" in command or ">(" in command
    if not rest or (not substituted and all(_segment_reads_only(s) for s in rest)):
        return ShellObservation(tuple(noted))
    files, folders = _mentioned(vault, rest, cwd, deadline)
    candidates = set(files)
    limit = settings.default("shell_scan_max_files")
    for folder in sorted(folders):
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if len(candidates) >= limit or _time_up(deadline):
                        break
                    if entry.name.lower().endswith(NOTE_SUFFIXES) and entry.is_file():
                        candidates.add(entry.path)
        except OSError:
            continue
    changed = _changed_notes(vault, candidates, started_ns, deadline)
    return ShellObservation(tuple(noted + [rel for rel in changed if rel not in noted]))


def shell_edits(vault: str, command: str, *, cwd: Optional[str], started_ns: int,
                deadline: Optional[float] = None) -> list[str]:
    """The edits of :func:`shell_observe` (stored paths)."""
    return list(shell_observe(vault, command, cwd=cwd, started_ns=started_ns, deadline=deadline).edits)


def shell_started(state: WorkState, tool_id: Optional[str], started_ns: int, *,
                  now: Optional[datetime.datetime] = None, targets: Iterable[str] = ()) -> None:
    """Keep the time stamp taken before a shell tool, and the notes a
    ``note edit``/``new`` in it will write (stale ones, older than the open
    window, go)."""
    oldest = int(card.aware(now).timestamp() * 1e9) - int(card.open_window().total_seconds() * 1e9)
    state.shell_started = {k: v for k, v in state.shell_started.items() if v >= oldest}
    state.shell_targets = {k: v for k, v in state.shell_targets.items() if k in state.shell_started}
    key = tool_id or UNKNOWN_TOOL
    state.shell_started[key] = started_ns
    state.shell_targets.pop(key, None)
    if targets:
        state.shell_targets[key] = list(targets)


def take_shell_targets(state: WorkState, tool_id: Optional[str], *, fallback: bool = True) -> list[str]:
    """The note targets kept for this shell tool (forgotten). Call before
    :func:`shell_finished`; ``fallback`` as there."""
    key = tool_id or UNKNOWN_TOOL
    if fallback and key not in state.shell_started and UNKNOWN_TOOL in state.shell_started:
        key = UNKNOWN_TOOL
    return state.shell_targets.pop(key, [])


def shell_finished(state: WorkState, tool_id: Optional[str], *, fallback: bool = True) -> Optional[int]:
    """The time stamp of the shell tool that ended (and forget it); None when
    none was taken (then nothing can be observed). ``fallback``: a named tool
    may take the stamp taken without a name (one client gives ids on one
    side only); a sub-agent's tool never does (its stamps are its own)."""
    key = tool_id or UNKNOWN_TOOL
    if key in state.shell_started:
        return state.shell_started.pop(key)
    if fallback and tool_id and UNKNOWN_TOOL in state.shell_started:
        return state.shell_started.pop(UNKNOWN_TOOL)
    return None


def add_pending(state: WorkState, key: str, params: Optional[Mapping[str, Any]] = None, *,
                window: bool = False) -> None:
    """A reminder for the next real message (once: the same one is not
    added twice). ``window``: it belongs to the open edit window and goes
    when a receipt closes it."""
    item = {"key": key, "params": dict(params or {})}
    if window:
        item["window"] = True
    if not any(p.get("key") == key and p.get("params", {}) == item["params"] for p in state.pending):
        state.pending.append(item)


def take_pending(state: WorkState) -> list[tuple[str, dict[str, Any]]]:
    """The waiting reminders (removed from the state)."""
    taken = [(p["key"], dict(p.get("params") or {})) for p in state.pending]
    state.pending = []
    return taken


# ---------------------------------------------------------------------------
# turn-source classifier
# ---------------------------------------------------------------------------
REAL = "real"  # a message the user wrote, in a known form
ARTIFICIAL = "artificial"  # sub-agent report, notification, side session, suggestion
UNKNOWN = "unknown"  # unknown form (voice dictation included): taken as real, counted

ORIGIN_USER = "user"
ORIGIN_SUBAGENT_REPORT = "subagent_report"
ORIGIN_NOTIFICATION = "notification"
ORIGIN_SIDE_SESSION = "side_session"
ORIGIN_SUGGESTION = "suggestion"
ORIGIN_VOICE = "voice"
ARTIFICIAL_ORIGINS = frozenset({ORIGIN_SUBAGENT_REPORT, ORIGIN_NOTIFICATION, ORIGIN_SIDE_SESSION,
                                ORIGIN_SUGGESTION})


@dataclass(frozen=True)
class TurnSource:
    kind: str  # REAL, ARTIFICIAL, UNKNOWN
    reason: str  # the origin, "marker", "no_input", "sub_agent" or "unknown_form"

    @property
    def gets_context(self) -> bool:
        """Search, context and reminders: real and unknown turns only."""
        return self.kind != ARTIFICIAL


def classify_turn(text: Optional[str], *, origin: Optional[str] = None, subagent: bool = False,
                  has_user_input: bool = True, markers: Iterable[Any] = ()) -> TurnSource:
    """The one classifier every hook uses. In order:

    1. a sub-agent session, or no user input (a nested start): artificial;
    2. an origin the client adapter recognised as artificial (sub-agent
       report, background notification, message from another session, the
       app's suggestion): artificial;
    3. the text matches a known artificial form (``markers``: compiled
       patterns or literal prefixes, client data given by the adapter):
       artificial;
    4. the adapter recognised the user's own prompt (``origin`` user): real;
    5. anything else (voice dictation, an unknown form, no text): unknown,
       taken as real and counted.
    """
    if subagent:
        return TurnSource(ARTIFICIAL, "sub_agent")
    if not has_user_input:
        return TurnSource(ARTIFICIAL, "no_input")
    if origin in ARTIFICIAL_ORIGINS:
        return TurnSource(ARTIFICIAL, origin)
    if isinstance(text, str):
        for marker in markers:
            if isinstance(marker, str) and marker and text.lstrip().startswith(marker):
                return TurnSource(ARTIFICIAL, "marker")
            if isinstance(marker, re.Pattern) and marker.search(text):
                return TurnSource(ARTIFICIAL, "marker")
    if origin == ORIGIN_USER and isinstance(text, str) and text.strip():
        return TurnSource(REAL, ORIGIN_USER)
    return TurnSource(UNKNOWN, origin if origin == ORIGIN_VOICE else "unknown_form")


def has_no_save_mark(text: Optional[str], mark: Optional[str]) -> bool:
    """The user's no-save mark as a whole word of the message,
    letter case ignored."""
    if not isinstance(text, str) or not isinstance(mark, str) or not mark.strip():
        return False
    pattern = r"(?<![\w#])" + re.escape(mark.strip()) + r"(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


__all__ = [
    "ABSENT", "CLOSED_BY_EVENT", "CLOSED_BY_TIME", "KEY_HEX", "MALFORMED", "PREFIX_ONLY", "VALID",
    "KeyCheck", "Owner", "SessionRecord", "card_owner", "check_key", "close", "close_stale",
    "derive_key", "is_known", "is_open", "open_prefixes", "prefix_of", "prune", "read_record",
    "records", "save_card", "touch",
    "DONE", "PARTIAL", "SAVE_PARTS", "InboxReport", "SaveResult", "Step", "forget_progress",
    "hide_key_in_input", "prune_progress", "save", "save_identity", "stale_inputs",
    "ARTIFICIAL", "ARTIFICIAL_ORIGINS", "DEBT_NONE", "DEBT_OWED", "DEBT_PENDING", "NOTE_SUFFIXES", "REAL",
    "UNKNOWN", "DebtReport", "TurnSource", "WorkState", "add_pending", "classify_turn", "close_window",
    "close_stale_with_debt", "close_with_debt", "debt_report", "has_no_save_mark", "is_read_only_command",
    "is_system_command", "mark_debt_shown", "note_targets", "shell_observe", "take_shell_targets", "read_work", "record_edits", "settle_window", "shell_edits",
    "shell_finished", "shell_started", "take_pending", "update", "vault_paths", "work_of",
]
