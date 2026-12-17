"""Codex adapter (layer 5).

Written from Codex's official documentation (hook reference,
configuration, skills; read 2026-12-10), with contract tests on inputs built
from it (``tests/clients/codex/``), and tried live on 2026-12-17 (headless
CLI and desktop app). Data: ``clients.spec.CODEX`` and ``CODEX_HOOKS``.

* :func:`to_event`: the hook input (JSON on standard input) -> a normalised
  ``events.Event``, or None when the engine has nothing to do with it.
  The opening after a compaction is ``SessionStart`` with
  ``source=compact``; the continuation after a turn-end stop is told by
  ``stop_hook_active`` (no loop). A sub-agent is recognised by
  ``agent_id`` or ``agent_type`` (seen live on its tool events): the
  adapter stays silent on every recognisable sign.
* A forked session (``SessionStart`` with ``source=fork``) already holds the
  parent's history, opening included: no event. Its own key comes with every
  message context ("Chiave di sessione: …", the line the block says to save
  with: the last one). A prompt the desktop app makes by itself (one that
  starts with ``HookProtocol.client_request_marks``, leading blanks and
  letter case ignored) gets nothing: the event says so
  (``client_request``) with its ``turn_id``, so that the engine leaves the
  rest of that turn, its turn end included, alone.
* One opening handler: the engine builds both opening outputs (``part``
  None) and they go out in one string, each under its own title.
* File edits come as tool ``apply_patch``: the written paths are read from
  the patch's file lines (:func:`patch_paths`; grammar in Codex's own
  repository, ``codex-rs/apply-patch/src/parser.rs``).
* :func:`answer`: the engine's ``events.Result`` -> JSON or the empty
  answer (exit 0 with no output is success for every event; never plain
  text, which ``Stop`` would reject). The limit is in tokens; Codex counts
  it as UTF-8 bytes / 4 (measured), the guard at one token per character,
  which never undercounts: several texts for one field are joined and
  guarded again as a whole.

Hooks not approved in Codex do not run, and nothing says so: the block's
"missing opening context" item tells the agent to say where to approve them.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional

from engine import events, paths, session
from engine.clients import spec

CLIENT = spec.CODEX
HOOKS = spec.CODEX_HOOKS
STATUS_NOTE = "tried in real sessions (headless CLI and desktop app, 2026-12-17)"
_FIELD = HOOKS.input
_ANSWER = HOOKS.answer
_TURN_END = CLIENT.events[spec.TURN_END]
# events that take an answer at all (context, a stop's decision, a line for the user)
_ANSWERED = frozenset(HOOKS.context_events) | {_TURN_END}

# client event name -> normalised kind
KINDS: Mapping[str, str] = {**{name: kind for kind, name in CLIENT.events.items() if name}, **HOOKS.aliases}

# a prompt that starts with a tag (``<name>`` or ``<name attr…>``)
_LEADING_TAG = re.compile(r"<([A-Za-z][\w.:-]*)(?=[\s>/])")

# apply_patch envelope (Codex's Lark grammar; the parser allows blanks
# around the markers). Only header lines name files: "+", "-" and " "
# lines are content.
_PATCH_BEGIN = "*** Begin Patch"
_PATCH_FILE_LINES = ("*** Add File: ", "*** Delete File: ", "*** Update File: ", "*** Move to: ")


def _text(data: Mapping[str, Any], name: str) -> Optional[str]:
    value = data.get(name)
    return value if isinstance(value, str) else None


def patch_paths(patch: Any) -> tuple[str, ...]:
    """The files an apply_patch input adds, deletes, updates or moves to,
    in order, each once; () for anything that is not a patch envelope."""
    if not isinstance(patch, str):
        return ()
    lines = [line.strip() for line in patch.splitlines()]
    if _PATCH_BEGIN not in lines:
        return ()
    found: list[str] = []
    for line in lines:
        marker = next((m for m in _PATCH_FILE_LINES if line.startswith(m)), None)
        name = line[len(marker):].strip() if marker else ""
        if name and name not in found:
            found.append(name)
    return tuple(found)


def prompt_origin(text: Optional[str]) -> Optional[str]:
    """The prompt's origin as the classifier takes it (``session.ORIGIN_*``).

    The app's own requests never come here (:func:`client_request`); no
    other prompt the client submits itself is known (``HOOKS.artificial_prompts``
    is empty). A prompt that starts with a tag
    is an unknown form: None (taken as real and counted); anything else
    is the user's own text."""
    if not isinstance(text, str) or not text.strip():
        return None
    head = text.lstrip()
    for prefix, origin, report_origin in HOOKS.artificial_prompts:
        if head.startswith(prefix):
            return report_origin if HOOKS.report_mark and HOOKS.report_mark in head else origin
    match = _LEADING_TAG.match(head)
    if match and match.group(1) not in HOOKS.user_prompt_tags:
        return None
    return session.ORIGIN_USER


def event_name(data: Any) -> Optional[str]:
    if isinstance(data, Mapping):
        return _text(data, _FIELD["event"])
    return None


def _agent(data: Mapping[str, Any]) -> Optional[str]:
    """The sub-agent sign, if any (assumption: either field)."""
    for name in (_FIELD["agent_id"], _FIELD["agent_type"]):
        value = data.get(name)
        if isinstance(value, str) and value:
            return value
    return None


def client_request(prompt: Optional[str]) -> bool:
    """A prompt the client app makes by itself: it starts with one of the
    marks (leading blanks and letter case ignored; the same words further on
    are the user's)."""
    if not isinstance(prompt, str):
        return False
    folded = prompt.lstrip().casefold()
    return any(folded.startswith(mark.casefold()) for mark in HOOKS.client_request_marks)


def to_event(data: Any, *, vault: str, part: Optional[int] = None) -> Optional[events.Event]:
    """The normalised event of one hook input; None: nothing for the engine
    (an event or tool the engine does not use, no session id, a forked
    session's start). The app's own request is an event marked
    ``client_request``, without its text. ``part`` is ignored: Codex runs
    one opening handler, which gives both outputs."""
    if not isinstance(data, Mapping):
        return None
    name = event_name(data)
    kind = KINDS.get(name) if name else None
    session_id = _text(data, _FIELD["session_id"])
    if kind is None or not session_id:
        return None
    agent = _agent(data)
    common: dict[str, Any] = {
        "client": CLIENT.id, "session_id": session_id, "vault": vault, "cwd": _text(data, _FIELD["cwd"]),
        "subagent": agent is not None, "agent": agent, "turn_id": _text(data, _FIELD["turn_id"]),
    }
    if kind == events.SESSION_START:
        if data.get(_FIELD["source"]) in HOOKS.inherited_sources:
            return None
        compacted = data.get(_FIELD["source"]) == HOOKS.compact_source
        return events.Event(kind=events.AFTER_COMPACT if compacted else events.SESSION_START, **common)
    if kind == events.USER_MESSAGE:
        prompt = _text(data, _FIELD["prompt"])
        if client_request(prompt):  # no text: nothing of it is looked at
            return events.Event(kind=kind, client_request=True, **common)
        return events.Event(kind=kind, message=prompt, origin=prompt_origin(prompt), **common)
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
            found: list[str] = []
            for field in HOOKS.edit_tools[tool]:
                for path in patch_paths(tool_input.get(field)):
                    if path not in found:
                        found.append(path)
            return events.Event(kind=kind, tool=events.TOOL_EDIT, paths=tuple(found), tool_id=tool_id, **common)
        return events.Event(kind=kind, tool=events.TOOL_OTHER, tool_id=tool_id, **common)
    if kind == events.TURN_END:
        return events.Event(kind=kind, stop_continuation=data.get(_FIELD["stop_continuation"]) is True, **common)
    return events.Event(kind=kind, **common)


def one_text(texts: tuple[str, ...], *, workspace: Optional[paths.Workspace] = None) -> str:
    """One string for one answer field. One guarded text as it is; more
    than one (the opening's two outputs, or an opening and a message)
    joined with a blank line and guarded again as a whole, in tokens at the
    conservative ratio."""
    texts = tuple(t for t in texts if t)
    if len(texts) <= 1:
        return texts[0] if texts else ""
    from engine import context  # only when several texts come
    return context.guard("\n\n".join(texts), CLIENT, workspace=workspace).text


def answer(name: Optional[str], result: events.Result, *, stop_continuation: bool = False,
           workspace: Optional[paths.Workspace] = None) -> str:
    """The text for standard output: one JSON object, or the empty string
    (the smallest valid answer, ``ClientSpec.minimal_response``). Events
    outside :data:`_ANSWERED` get nothing at all."""
    minimal = CLIENT.minimal_response or ""
    if name not in _ANSWERED:
        return minimal
    body: dict[str, Any] = {}
    text = one_text(result.texts, workspace=workspace)
    if result.kind == events.STOP and text and name == _TURN_END:
        if not stop_continuation:  # never a stop on a continuation: no loop
            body[_ANSWER["decision"]] = _ANSWER["block"]
            body[_ANSWER["reason"]] = text
    elif result.kind == events.CONTEXT and text and name in HOOKS.context_events:
        body[_ANSWER["specific"]] = {_ANSWER["event"]: name, _ANSWER["context"]: text}
    if result.user_line:
        body[_ANSWER["user_line"]] = result.user_line
    if not body:
        return minimal
    return json.dumps(body, ensure_ascii=False)


__all__ = ["CLIENT", "HOOKS", "KINDS", "STATUS_NOTE", "answer", "client_request", "event_name", "one_text",
           "patch_paths", "prompt_origin", "to_event"]
