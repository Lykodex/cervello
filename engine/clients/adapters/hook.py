"""The one command a client's hooks call (``event``).

::

    python -m engine.clients.adapters.hook --vault <vault> <client> [--part 1|2]

The client's event input comes on standard input (JSON, UTF-8); the answer
goes to standard output, nothing else is written there. The vault's entry
file (``<entry file> event <client>``) calls :func:`main`.

**Fixed principles.** Every run ends with a valid answer and the exit
status the client takes as success (``HookProtocol.exit_ok``), whatever
fails: unreadable input, an unknown client or event, an error anywhere (the
error goes to the workspace's error log: time, event kind, action, error
type; never input content). A watchdog gives the smallest valid answer and
ends the process before the client's time-out (the registered time-out less
half the internal margin) if the engine has not answered by then; the
engine's own ceiling (time-out less the margin) comes first. An adapter
with ``minimal_answer(event name)`` gives the smallest answer per event (a
field the client requires there, e.g. Antigravity's ``PreToolUse``
decision); the watchdog and the error path then give that one.

**Speed**: only the client's adapter and the event engine
are loaded; the engine loads the context, search and index modules only
for the events that need them.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
import time
from typing import Any, BinaryIO, Callable, Optional, Sequence

from engine import events, paths, settings
from engine.clients import spec
from engine.clients.adapters import ADAPTERS

VAULT_OPTION = "--vault"
PART_OPTION = "--part"
INPUT_EVENT = "input"  # the error log's event kind when the input cannot be read


def parse_args(argv: Sequence[str]) -> Optional[tuple[str, str, Optional[int]]]:
    """(vault, client id, part) from ``--vault <vault> <client> [--part N]``."""
    args = list(argv)
    if len(args) < 3 or args[0] != VAULT_OPTION or not args[1]:  # boundaries: number-ok
        return None
    vault, client, rest = args[1], args[2], args[3:]  # boundaries: number-ok
    part = None
    if rest:
        if len(rest) != 2 or rest[0] != PART_OPTION or rest[1] not in [str(p) for p in events.OPENING_PARTS]:  # boundaries: number-ok
            return None
        part = int(rest[1])
    if client not in ADAPTERS:
        return None
    return vault, client, part


def watchdog_seconds(kind: Optional[str]) -> float:
    """When the watchdog answers: the registered time-out of the event kind
    less half the internal margin (the engine stops at the full margin)."""
    timeout = settings.default("session_end_hook_timeout_seconds" if kind == events.SESSION_END
                               else "hook_timeout_seconds")
    return float(timeout - settings.default("hook_internal_margin_seconds") / 2)


class _Answer:
    """Writes the one answer: the first caller wins (the run or the watchdog)."""

    def __init__(self, out: BinaryIO):
        self._out = out
        self._lock = threading.Lock()
        self.given = False

    def give(self, text: str) -> bool:
        with self._lock:
            if self.given:
                return False
            self.given = True
            if text:
                self._out.write(text.encode("utf-8"))
                self._out.write(b"\n")
            try:
                self._out.flush()
            except (OSError, ValueError):
                pass
            return True


class _Watchdog:
    """Gives the smallest answer and ends the process when time is up."""

    def __init__(self, answer: _Answer, minimal: str, exit_status: int, end: Callable[[int], Any],
                 clock: Callable[[], float] = time.monotonic):
        self._answer, self.minimal, self._status, self._end = answer, minimal, exit_status, end
        self._started = clock()
        self._clock = clock
        self._timer: Optional[threading.Timer] = None
        self.fired = False

    def arm(self, seconds_from_start: float) -> None:
        self.cancel()
        delay = max(0.0, seconds_from_start - (self._clock() - self._started))
        self._timer = threading.Timer(delay, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        if self._answer.give(self.minimal):
            self.fired = True
            self._end(self._status)

    def cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()


def _log(vault: str, kind: str, action: str, error: BaseException) -> None:
    """Best effort: the error log of the vault's workspace."""
    try:
        events.log_error(paths.workspace_for(vault), event=kind, action=action, error=error)
    except Exception:  # noqa: BLE001 - nothing else to do
        pass


def run(argv: Sequence[str], *, stdin: BinaryIO, stdout: BinaryIO,
        handle: Callable[[events.Event], events.Result] = events.handle,
        end: Callable[[int], Any] = os._exit, watchdog: Optional[Callable[[Optional[str]], float]] = None) -> int:
    """One hook call. ``handle``, ``end`` and ``watchdog`` are for tests."""
    answer = _Answer(stdout)
    parsed = parse_args(argv)
    if parsed is None:  # a broken registration: nothing to log into
        answer.give("")
        return 0
    vault, client_id, part = parsed
    client = spec.get(client_id)
    protocol = spec.HOOKS[client_id]
    minimal = client.minimal_response or ""
    timing = watchdog or watchdog_seconds
    dog = _Watchdog(answer, minimal, protocol.exit_ok, end)
    dog.arm(timing(None))
    kind: Optional[str] = None
    text = minimal
    try:
        adapter = importlib.import_module(ADAPTERS[client_id])
        try:
            data = json.loads(stdin.read().decode("utf-8"))
        except (ValueError, OSError) as exc:  # broken input
            _log(vault, INPUT_EVENT, "read_input", exc)
            data = None
        if data is not None and hasattr(adapter, "minimal_answer"):  # an event with a required field
            minimal = text = adapter.minimal_answer(adapter.event_name(data))
            dog.minimal = minimal
        event = adapter.to_event(data, vault=vault, part=part) if data is not None else None
        if event is not None:
            kind = event.kind
            if kind == events.SESSION_END:
                dog.arm(timing(kind))
            if (event.kind in (events.SESSION_START, events.AFTER_COMPACT) and event.part is None
                    and client.opening_handlers > 1):
                # a two-handler client gives one output per handler: never both in one
                raise ValueError("opening handler without --part")
            result = handle(event)
            workspace = paths.workspace_for(vault)
            text = adapter.answer(adapter.event_name(data), result,
                                  stop_continuation=event.stop_continuation, workspace=workspace)
    except Exception as exc:  # noqa: BLE001 - a valid answer whatever happened
        _log(vault, kind or INPUT_EVENT, "hook", exc)
        text = minimal
    dog.cancel()
    answer.give(text)
    return protocol.exit_ok


def main(argv: Optional[Sequence[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv), stdin=sys.stdin.buffer, stdout=sys.stdout.buffer)


if __name__ == "__main__":
    sys.exit(main())
