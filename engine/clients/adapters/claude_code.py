"""Claude Code adapter (layer 5). Data: ``clients.spec.CLAUDE_CODE`` and ``CLAUDE_CODE_HOOKS``.

* :func:`to_event`: the hook input (JSON on standard input) -> a normalised
  ``events.Event``, or None when the engine has nothing to do with it. A
  sub-agent (or in-process teammate) is recognised by ``agent_id``;
  the opening after a compaction by ``source=compact``; the continuation
  after a turn-end stop by ``stop_hook_active`` (no loop). Claude Code has
  no start without user input: the opening always precedes a prompt.
* :func:`prompt_origin`: which prompts the client itself submitted (a
  background task's notification, a background sub-agent's report) and
  which are of an unknown form.
* :func:`answer`: the engine's ``events.Result`` -> the text for standard
  output (JSON, or the empty answer). Every string in it went through the
  output guard; strings are never joined unguarded.

The opening has two handlers: each asks the engine for its own output
(``Event.part``), so the two outputs are never joined.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional

from engine import events, paths, session
from engine.clients import spec

CLIENT = spec.CLAUDE_CODE
HOOKS = spec.CLAUDE_CODE_HOOKS
_FIELD = HOOKS.input
_ANSWER = HOOKS.answer

# client event name -> normalised kind
KINDS: Mapping[str, str] = {**{name: kind for kind, name in CLIENT.events.items() if name}, **HOOKS.aliases}

# a prompt that starts with a tag (``<name>`` or ``<name attr…>``)
_LEADING_TAG = re.compile(r"<([A-Za-z][\w.:-]*)(?=[\s>/])")


def _text(data: Mapping[str, Any], name: str) -> Optional[str]:
    value = data.get(name)
    return value if isinstance(value, str) else None


def prompt_origin(text: Optional[str]) -> Optional[str]:
    """The prompt's origin as the classifier takes it (``session.ORIGIN_*``).

    The client's own prompts (background command, Monitor event, background
    sub-agent) start with a known tag: artificial. A prompt that starts with
    any other tag is an unknown form: None (taken as real and counted).
    Anything else is the user's own text (typed, dictated or pasted: the
    client does not tell them apart)."""
    if not isinstance(text, str) or not text.strip():
        return None
    head = text.lstrip()
    for prefix, origin, report_origin in HOOKS.artificial_prompts:
        if head.startswith(prefix):
            return report_origin if HOOKS.report_mark in head else origin
    match = _LEADING_TAG.match(head)
    if match and match.group(1) not in HOOKS.user_prompt_tags:
        return None
    return session.ORIGIN_USER


def event_name(data: Any) -> Optional[str]:
    if isinstance(data, Mapping):
        return _text(data, _FIELD["event"])
    return None


def to_event(data: Any, *, vault: str, part: Optional[int] = None) -> Optional[events.Event]:
    """The normalised event of one hook input; None: nothing for the engine
    (an event or tool the engine does not use, or no session id)."""
    if not isinstance(data, Mapping):
        return None
    name = event_name(data)
    kind = KINDS.get(name) if name else None
    session_id = _text(data, _FIELD["session_id"])
    if kind is None or not session_id:
        return None
    common: dict[str, Any] = {
        "client": CLIENT.id, "session_id": session_id, "vault": vault, "cwd": _text(data, _FIELD["cwd"]),
        "subagent": bool(data.get(_FIELD["agent_id"])), "agent": _text(data, _FIELD["agent_id"]),
    }
    if kind == events.SESSION_START:
        compacted = data.get(_FIELD["source"]) == HOOKS.compact_source
        return events.Event(kind=events.AFTER_COMPACT if compacted else events.SESSION_START,
                            part=part if part in events.OPENING_PARTS else None, **common)
    if kind == events.USER_MESSAGE:
        prompt = _text(data, _FIELD["prompt"])
        return events.Event(kind=kind, message=prompt, origin=prompt_origin(prompt),
                            permission_mode=_text(data, _FIELD["permission_mode"]), **common)
    if kind in (events.BEFORE_SHELL, events.AFTER_TOOL):
        tool = _text(data, _FIELD["tool_name"])
        given = data.get(_FIELD["tool_input"])
        tool_input = given if isinstance(given, Mapping) else {}
        tool_id = _text(data, _FIELD["tool_id"])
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
        return events.Event(kind=kind, stop_continuation=data.get(_FIELD["stop_continuation"]) is True, **common)
    return events.Event(kind=kind, **common)


def one_text(texts: tuple[str, ...], *, workspace: Optional[paths.Workspace] = None) -> str:
    """One string for one answer field. One guarded text as it is; more
    than one (an engine path that gives several where the client takes one)
    joined and guarded again as a whole."""
    texts = tuple(t for t in texts if t)
    if len(texts) <= 1:
        return texts[0] if texts else ""
    from engine import context  # only on this rare path
    return context.guard("\n\n".join(texts), CLIENT, workspace=workspace).text


def answer(name: Optional[str], result: events.Result, *, stop_continuation: bool = False,
           workspace: Optional[paths.Workspace] = None) -> str:
    """The text for standard output. The empty string is the smallest valid
    answer (``ClientSpec.minimal_response``)."""
    body: dict[str, Any] = {}
    text = one_text(result.texts, workspace=workspace)
    if result.kind == events.STOP and text and name == CLIENT.events[events.TURN_END]:
        if not stop_continuation:  # never a stop on a continuation: no loop
            body[_ANSWER["decision"]] = _ANSWER["block"]
            body[_ANSWER["reason"]] = text
    elif result.kind == events.CONTEXT and text and name in HOOKS.context_events:
        body[_ANSWER["specific"]] = {_ANSWER["event"]: name, _ANSWER["context"]: text}
    if result.user_line:
        body[_ANSWER["user_line"]] = result.user_line
    if not body:
        return CLIENT.minimal_response or ""
    return json.dumps(body, ensure_ascii=False)


__all__ = ["CLIENT", "HOOKS", "KINDS", "answer", "event_name", "one_text", "prompt_origin", "to_event"]
