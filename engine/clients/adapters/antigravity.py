"""Antigravity adapter (layer 5). Data: ``clients.spec.ANTIGRAVITY`` and ``ANTIGRAVITY_HOOKS``.

* :func:`to_event`: the hook input (JSON on standard input) -> a normalised
  ``events.Event``, or None when the engine has nothing to do with it.

  - The opening (``SessionStart``) comes with the first user message, before
    the first model call; two handlers give two steps.
  - The user message is the model call's ``PreInvocation`` while
    ``invocationNum`` is 0, and only once for one user input: a sub-agent's
    answer opens a new turn of the main conversation with ``invocationNum``
    0 again and the same ``lastUserInput`` (seen in live captures); that second
    first call gives nothing.
  - A sub-agent: ``rootConversationId`` differs from ``conversationId``.
    Its events carry the main conversation as the session (its writes count
    for the main session's edit window) and its own id as ``agent``; the
    engine gives it nothing.
  - A start without user input (an empty ``lastUserInput`` in the main
    conversation, a nested agent): ``has_user_input`` False, nothing.
  - The turn end only when the conversation is fully idle.

* **Compaction.** There is no compaction event and the opening does
  not run again. On the message's first model call the adapter reads
  the transcript (``transcriptPath``, JSONL, one step a line) from where it
  stopped the last time, and keeps per session, in the workspace
  (``paths.Workspace.client_trace``): the newest compaction step seen
  (source ``SYSTEM``, type ``CHECKPOINT``), the newest user input step and
  the read offset. A compaction step newer than the one kept marks the
  message ``after_compact``: the engine gives the opening again, once. A
  transcript that is missing, empty or broken is passed over in silence
  (the block's fallback item is the way then); the repeated first call is
  then told by the input's digest (never its text).

* :func:`answer`: the engine's ``events.Result`` -> the text for standard
  output: ``injectSteps`` (one system message step per guarded text: each
  is measured alone) for the opening and the message, ``decision:
  continue`` for the turn-end reminder (never on a continuation), the
  required ``decision: allow`` (no say) before a shell command, ``{}``
  otherwise. Antigravity has no line for the user: ``Result.user_line`` is
  not given.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import secrets
import stat
from typing import Any, Mapping, Optional

from engine import events, formats, fsio, paths, session, settings
from engine.clients import spec

CLIENT = spec.ANTIGRAVITY
HOOKS = spec.ANTIGRAVITY_HOOKS
_FIELD = HOOKS.input
_ANSWER = HOOKS.answer

# client event name -> normalised kind
KINDS: Mapping[str, str] = {**{name: kind for kind, name in CLIENT.events.items() if name}, **HOOKS.aliases}
_BEFORE_TOOL, _TURN_END = CLIENT.events[events.BEFORE_SHELL], CLIENT.events[events.TURN_END]


def _text(data: Any, name: str) -> Optional[str]:
    value = data.get(name) if isinstance(data, Mapping) else None
    return value if isinstance(value, str) else None


def event_name(data: Any) -> Optional[str]:
    return _text(data, _FIELD["event"])


def minimal_answer(name: Optional[str]) -> str:
    """The smallest valid answer of one client event."""
    return HOOKS.minimal_by_event.get(name or "", CLIENT.minimal_response or "")


# ---------------------------------------------------------------------------
# the transcript trace (the repeated first call)
# ---------------------------------------------------------------------------
class Trace:
    """What the adapter last saw of one session's transcript."""

    def __init__(self, offset: int = 0, checkpoint: Optional[int] = None, user_input: Optional[int] = None,
                 input_digest: Optional[str] = None):
        self.offset, self.checkpoint, self.user_input, self.input_digest = offset, checkpoint, user_input, input_digest

    @classmethod
    def load(cls, workspace: paths.Workspace, key: str) -> "Trace":
        try:
            with open(workspace.client_trace(key), "rb") as handle:
                data = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError):
            return cls()
        if formats.check(formats.CLIENT_TRACE, data) != formats.OK:
            return cls()

        def number(name: str) -> Optional[int]:
            value = data.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
        digest = data.get("input_digest")
        return cls(number("offset") or 0, number("checkpoint"), number("user_input"),
                   digest if isinstance(digest, str) else None)

    def save(self, workspace: paths.Workspace, key: str) -> None:
        body = formats.stamp(formats.CLIENT_TRACE, {
            "offset": self.offset, "checkpoint": self.checkpoint, "user_input": self.user_input,
            "input_digest": self.input_digest})
        fsio.write_workspace_file(workspace, workspace.client_trace(key),
                                  (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"))


def _step(line: bytes) -> Optional[tuple[str, int]]:
    """("checkpoint" | "input", step index) of one transcript line, or None."""
    if (_ANSWER["checkpoint_type"].encode() not in line and _ANSWER["input_type"].encode() not in line):
        return None  # most lines: not even parsed
    try:
        step = json.loads(line.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(step, dict):
        return None
    index = step.get(_ANSWER["step_index"])
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        return None
    kind = step.get(_ANSWER["step_type"])
    if kind == _ANSWER["checkpoint_type"] and step.get(_ANSWER["step_source"]) == _ANSWER["checkpoint_source"]:
        return "checkpoint", index
    if kind == _ANSWER["input_type"]:
        return "input", index
    return None


# The newest part of a transcript one hook reads at most, and the piece read
# at a time (a long transcript never comes into memory whole).
READ_WINDOW = settings.default("antigravity_transcript_window")
READ_PIECE = settings.default("antigravity_transcript_piece")


def read_transcript(path: Optional[str], trace: Trace) -> Optional[Trace]:
    """The trace after the transcript's new complete lines (a copy), or
    None when the transcript cannot be read. Only a regular file is read (a
    FIFO or a device would block or never end), piece by piece, and at most
    its newest ``READ_WINDOW`` bytes: a first read, or a kept offset far
    behind, starts there, at the next line (a compaction step older than
    that is not looked for). A file shorter than the kept offset was written
    anew: it is read from the start."""
    if not path:
        return None
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):  # never opened: a FIFO would block
            return None
        handle = open(path, "rb", buffering=0)
    except (OSError, ValueError):
        return None
    try:
        fd = handle.fileno()
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        size = info.st_size
        seen = Trace(trace.offset, trace.checkpoint, trace.user_input, trace.input_digest)
        if size < seen.offset:
            seen = Trace(input_digest=trace.input_digest)
        start, skip_partial = seen.offset, False
        if size - start > READ_WINDOW:
            start, skip_partial = size - READ_WINDOW, True
        os.lseek(fd, start, os.SEEK_SET)
        position, rest = start, b""
        while position < size:
            piece = os.read(fd, min(READ_PIECE, size - position))
            if not piece:
                break
            position += len(piece)
            data = rest + piece
            if skip_partial:  # started inside a line: from the next one
                cut = data.find(b"\n")
                if cut < 0:
                    rest = b""
                    start = position
                    continue
                data, start, skip_partial = data[cut + 1:], start + cut + 1, False
            end = data.rfind(b"\n") + 1  # a half-written last line waits for the next read
            for line in data[:end].splitlines():
                found = _step(line)
                if found is not None:
                    what, index = found
                    if what == "checkpoint":
                        seen.checkpoint = index if seen.checkpoint is None else max(seen.checkpoint, index)
                    else:
                        seen.user_input = index if seen.user_input is None else max(seen.user_input, index)
            start += end
            rest = data[end:]
            if len(rest) > READ_WINDOW:  # no line end at all: nothing to read here
                return None
        seen.offset = start
        return seen
    except (OSError, ValueError):
        return None
    finally:
        handle.close()


def _secret(workspace: paths.Workspace) -> bytes:
    """The workspace's random key for input digests, made once."""
    path = workspace.trace_secret
    try:
        with open(path, "rb") as handle:
            key = handle.read()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    fsio.write_workspace_file(workspace, path, key)
    return key


def _digest(workspace: paths.Workspace, text: str) -> str:
    """A keyed digest of the input (HMAC-SHA-256 with the workspace's
    secret): the same input is told again, a short one cannot be guessed
    from a word list."""
    return hmac.new(_secret(workspace), text.encode("utf-8"), hashlib.sha256).hexdigest()


def first_call(workspace: paths.Workspace, key: str, transcript: Optional[str],
               prompt: str) -> tuple[bool, bool]:
    """(repeated, compacted) for one message's first model call, the trace
    kept. ``repeated``: the same user input as the last first call (a
    sub-agent's answer): nothing to give. ``compacted``: a compaction step
    newer than the one kept. Never raises: anything unreadable is silence."""
    try:
        kept = Trace.load(workspace, key)
    except (OSError, ValueError):
        kept = Trace()
    try:
        digest = _digest(workspace, prompt)
    except (OSError, ValueError):
        digest = None
    seen = read_transcript(transcript, kept)
    same_text = digest is not None and kept.input_digest == digest
    if seen is not None and seen.user_input is not None:
        # the same input step and the same text: a sub-agent's answer. A new
        # text on the same step: the new input step is not written yet (a
        # race the live captures never showed): a new message all the same.
        repeated = kept.user_input == seen.user_input and (same_text or kept.input_digest is None)
    else:  # no transcript (or no input step in it): the input's digest tells
        repeated = same_text
        seen = seen or Trace(kept.offset, kept.checkpoint, kept.user_input)
    if repeated:  # nothing kept: what came after waits for the next real message
        return True, False
    compacted = seen.checkpoint is not None and (kept.checkpoint is None or seen.checkpoint > kept.checkpoint)
    seen.input_digest = digest
    try:
        seen.save(workspace, key)
    except (OSError, ValueError):
        pass
    return repeated, compacted


def prune_traces(workspace: paths.Workspace, now: Optional[datetime.datetime] = None, *,
                 loaded: Optional[settings.Loaded] = None) -> int:
    """Remove traces not written for ``closed_session_keep_days`` (the
    vault's settings as loaded; the secret key stays)."""
    folder = workspace.traces_dir
    when = (now or datetime.datetime.now(datetime.timezone.utc)).timestamp()
    days = (loaded or settings.load(None, None))["closed_session_keep_days"]
    keep = datetime.timedelta(days=days).total_seconds()
    removed = 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    for name in names:
        path = os.path.join(folder, name)
        if path == workspace.trace_secret:
            continue
        try:
            if when - os.stat(path).st_mtime > keep:
                removed += bool(fsio.remove_workspace_file(workspace, path))
        except (OSError, ValueError):
            continue
    return removed


# ---------------------------------------------------------------------------
# input -> event
# ---------------------------------------------------------------------------
def to_event(data: Any, *, vault: str, part: Optional[int] = None,
             workspace: Optional[paths.Workspace] = None) -> Optional[events.Event]:
    """The normalised event of one hook input; None: nothing for the engine
    (an event or tool the engine does not use, a later model call, a turn
    end that is not idle, the repeated first call, no conversation id)."""
    if not isinstance(data, Mapping):
        return None
    name = event_name(data)
    kind = KINDS.get(name) if name else None
    conversation = _text(data, _FIELD["session_id"])
    if kind is None or not conversation:
        return None
    root = _text(data, _FIELD["root_id"]) or conversation
    subagent = root != conversation
    prompt = _text(data, _FIELD["prompt"]) or ""
    has_input = bool(prompt.strip())
    if prompt.strip() in HOOKS.client_commands and kind in (events.USER_MESSAGE, events.TURN_END):
        return None  # the client's own command (/compact): not a user turn
    common: dict[str, Any] = {
        "client": CLIENT.id, "session_id": root, "vault": vault, "cwd": _text(data, _FIELD["cwd"]),
        "subagent": subagent, "agent": conversation if subagent else None,
    }
    if kind == events.SESSION_START:
        if part == 2 and not subagent:  # the opening's working handler: old traces go
            ws = workspace or paths.workspace_for(vault)
            prune_traces(ws, loaded=settings.load_for(vault, ws))
        return events.Event(kind=kind, part=part if part in events.OPENING_PARTS else None,
                            has_user_input=has_input or subagent, **common)
    if kind == events.USER_MESSAGE:
        if data.get(_FIELD["invocation"]) != 0:
            return None
        if subagent or not has_input:  # the engine gives nothing
            return events.Event(kind=kind, has_user_input=has_input, **common)
        ws = workspace or paths.workspace_for(vault)
        repeated, compacted = first_call(ws, session.derive_key(CLIENT.id, root),
                                         _text(data, _FIELD["transcript"]), prompt)
        if repeated:
            return None
        return events.Event(kind=kind, message=prompt, origin=session.ORIGIN_USER, after_compact=compacted,
                            **common)
    if kind in (events.BEFORE_SHELL, events.AFTER_TOOL):
        call = data.get(_FIELD["tool_call"])
        call = call if isinstance(call, Mapping) else {}
        tool = _text(call, _FIELD["tool_name"])
        given = call.get(_FIELD["tool_input"])
        tool_input = given if isinstance(given, Mapping) else {}
        tool_id = _text(call, _FIELD["tool_id"])
        if tool in HOOKS.shell_tools:
            return events.Event(kind=kind, tool=events.TOOL_SHELL, command=_text(tool_input, HOOKS.shell_tools[tool]),
                                tool_id=tool_id, **common)
        if kind == events.BEFORE_SHELL:
            return None
        if tool in HOOKS.edit_tools:
            found = tuple(value for value in (_text(tool_input, f) for f in HOOKS.edit_tools[tool]) if value)
            return events.Event(kind=kind, tool=events.TOOL_EDIT, paths=found, tool_id=tool_id, **common)
        return events.Event(kind=kind, tool=events.TOOL_OTHER, tool_id=tool_id, **common)
    if kind == events.TURN_END:
        if data.get(_FIELD["idle"]) is not True:  # the conversation is not idle yet (a sub-agent runs)
            return None
        return events.Event(kind=kind, stop_continuation=data.get(_FIELD["stop_continuation"]) is True, **common)
    return None


# ---------------------------------------------------------------------------
# result -> answer
# ---------------------------------------------------------------------------
def answer(name: Optional[str], result: events.Result, *, stop_continuation: bool = False,
           workspace: Optional[paths.Workspace] = None) -> str:
    """The text for standard output (every text went through the guard in
    the client's unit; each becomes its own step)."""
    texts = tuple(t for t in result.texts if t)
    if name == _BEFORE_TOOL:
        return minimal_answer(name)
    if name == _TURN_END and result.kind == events.STOP and texts and not stop_continuation:
        return json.dumps({_ANSWER["decision"]: _ANSWER["continue"], _ANSWER["reason"]: texts[0]},
                          ensure_ascii=False)
    if name in HOOKS.context_events and result.kind == events.CONTEXT and texts:
        steps = [{_ANSWER["system"]: {_ANSWER["system"]: text}} for text in texts]
        return json.dumps({_ANSWER["inject"]: steps}, ensure_ascii=False)
    return minimal_answer(name)


__all__ = ["CLIENT", "HOOKS", "KINDS", "Trace", "answer", "event_name", "first_call",
           "minimal_answer", "prune_traces", "read_transcript", "to_event"]
