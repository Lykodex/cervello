"""Event engine (``events``, layer 4).

Takes one **normalised event** (:class:`Event`),
does the work of that moment and returns a client-independent
:class:`Result`: the strings for the model (every one through the output
guard) and the kind of answer. The client adapters (layer 5) turn client input into an
:class:`Event` and a :class:`Result` into the
client's answer; nothing here knows a client's event names or answer shape.

The moments:

* opening (start, resume, after compaction): background index refresh,
  the daily version query started in the background (the new-version line
  once, the withdrawn-version line every time, from an earlier answer),
  stale session records closed with their save debt, the debt line once,
  the recent hook errors line, the two opening outputs;
* user message: the turn-source classifier; the key line and the message
  context (or the "where were we" path); waiting reminders;
* before a shell tool: only a time stamp;
* after a tool: this session's own writes recorded (edit window); a memory
  file near or over its cap is said at once;
* turn end: the save reminder, the optional visible
  line, lesson reminders queued for the next message;
* before compaction: the "already shown" ledger reset;
* session end: the record closed and its save debt noted.

**Fixed principles.** Every event ends in a valid result, whatever fails:
each action has its own error boundary and a failure goes to the
bounded error log in the workspace (time, event kind, action, error type;
never message text or event content). The opening is bound to one internal
ceiling, the background wait included; a refresh that does not finish in
time leaves the previous index and a line saying so. A job that needs
the vault lock tries it for ``hook_lock_try_seconds`` and is skipped (and
noted) when it is busy. A sub-agent, the "no memory" mark, the environment
switch and the silent mode give nothing at all.

The child entries ``python -m engine.events --refresh <vault> --workspace
<folder>`` (the short-lived background refresh, single flight through the
index lock) and ``--release-query`` (the daily version query: started by an
opening at most once a day, never waited for; its answer is read at a
later opening) run detached.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from engine import formats, fsio, lang, naming, paths, release, renames, session, settings
from engine.clients import spec
from engine.memory import card
from engine.settings import Notice

# --- normalised event kinds (the client data names them; one list) ---------
SESSION_START = spec.SESSION_START
USER_MESSAGE = spec.USER_MESSAGE
BEFORE_SHELL = spec.BEFORE_SHELL
AFTER_TOOL = spec.AFTER_TOOL
TURN_END = spec.TURN_END
BEFORE_COMPACT = spec.BEFORE_COMPACT
AFTER_COMPACT = spec.AFTER_COMPACT
SESSION_END = spec.SESSION_END
KINDS = spec.EVENT_KINDS

# --- tools (after-tool events) ------------------------------------------------
TOOL_EDIT = "edit"  # a tool that writes or edits files and reports their paths
TOOL_SHELL = "shell"  # a tool that runs a shell command
TOOL_OTHER = "other"

# --- result kinds (client independent) ----------------------------------------
SILENT = "silent"  # nothing for the model: the client's smallest valid answer
CONTEXT = "context"  # ``texts`` go into the model's context
STOP = "stop"  # turn end: keep the agent going; ``texts[0]`` says why

TURN_END_SOFT = "soft"  # the soft turn-end setting (settings ``turn_end_reminder``)

SUB_AGENT_KINDS = (BEFORE_SHELL, AFTER_TOOL)  # a sub-agent's events the engine looks at
SUB_AGENT_TOOL = "agent:"  # prefix of a sub-agent's shell stamps (never the main session's)

OFF_SWITCH = naming.env_var("OFF")  # environment: the hooks say nothing at all

# Exit codes of the background refresh child (index.refresh statuses).
_REFRESH_EXIT = {"done": 0, "partial": 3, "busy": 4, "error": 5}  # boundaries: number-ok


@dataclass(frozen=True)
class Event:
    """The normalised event.

    * ``kind``: one of :data:`KINDS`; ``client``: the client id (``clients.spec``);
      ``session_id``: the client's own session id (never stored: the key is
      derived from it); ``vault``: the vault root; ``cwd``: the working folder.
    * ``message``: the user message text (user message events only).
    * ``paths``: files an edit tool reports (after-tool events), absolute or
      relative to ``cwd``.
    * ``tool``: :data:`TOOL_EDIT`, :data:`TOOL_SHELL` or :data:`TOOL_OTHER`;
      ``command``: the shell command text (before-shell and shell after-tool
      events; read, never stored); ``tool_id``: the client's id of the tool
      call, when it gives one (pairs before and after).
    * flags: ``subagent`` (sub-agent session), ``after_compact`` (the opening
      follows a compaction), ``stop_continuation`` (the client is already
      going on because of a turn-end hook), ``has_user_input`` (False: a
      start without user input, a nested agent), ``no_memory`` (the event's
      "no memory" mark).
    * ``agent``: the sub-agent's id when ``subagent`` (its tool events carry
      the main session's id; its edits count for that session).
    * ``origin``: what the adapter recognised the message to be
      (``session.ORIGIN_*``; None: not recognised); ``markers``: known
      artificial message forms of the client (client data).
    * ``part``: on an opening, the one output this handler gives (1:
      identity and rules, 2: where we left off; None: both). A client that
      runs one handler per output (Claude Code) runs the opening
      twice in parallel: handler 1 only reads and builds output 1, handler 2
      does the opening's work and builds output 2 (its warnings are there).
    * ``turn_id``: the client's id of the turn, when it gives one;
      ``client_request``: the message is one the client app makes by itself
      (Codex's suggested next message). Such a turn gets nothing: its id is
      kept (a digest, in the hook state) and the turn's later events,
      its turn end included, are silent too.
    """

    kind: str
    client: str
    session_id: str
    vault: str
    cwd: Optional[str] = None
    message: Optional[str] = None
    paths: tuple[str, ...] = ()
    tool: Optional[str] = None
    command: Optional[str] = None
    tool_id: Optional[str] = None
    subagent: bool = False
    agent: Optional[str] = None
    after_compact: bool = False
    stop_continuation: bool = False
    has_user_input: bool = True
    no_memory: bool = False
    origin: Optional[str] = None
    markers: tuple[Any, ...] = ()
    part: Optional[int] = None
    turn_id: Optional[str] = None
    client_request: bool = False
    permission_mode: Optional[str] = None  # Claude Code's, on the message event


OPENING_PARTS = (1, 2)  # the opening outputs a handler may ask for (``Event.part``)
TURN_DIGEST_CHARS = 16  # boundaries: number-ok (a client turn id kept as a digest prefix)


@dataclass(frozen=True)
class Result:
    """What the engine answers, client independent.

    ``texts``: strings for the model, each one through the output guard
    (the opening has two, each its own output). ``user_line``: a line for
    the user (turn end, optional setting), through the guard too.
    ``skipped``/``failed``: names of the actions skipped (busy lock, time
    up) or failed (logged); no content."""

    kind: str = SILENT
    texts: tuple[str, ...] = ()
    user_line: Optional[str] = None
    skipped: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# the context port: the engine takes every model-bound text from ``context``
# ---------------------------------------------------------------------------
class ContextPort:
    """What the engine needs from the context layer (``engine.context``):
    the texts and the output guard. :class:`EngineContext` maps it to the
    real module; tests may give their own. ``warnings`` are notices (a
    catalogue key and its parameters): the context renders them inside its
    warning share."""

    def opening(self, *, vault: str, workspace: paths.Workspace, loaded: settings.Loaded, client: str,
                key: str, warnings: Sequence[Notice], after_compact: bool,
                now: datetime.datetime, part: Optional[int] = None) -> tuple[str, str]:  # pragma: no cover
        """Both outputs; with ``part`` only that one is built, the other is ""."""
        raise NotImplementedError

    def message(self, *, vault: str, workspace: paths.Workspace, loaded: settings.Loaded, client: str,
                key: str, text: str, now: datetime.datetime) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def reset_repetition(self, *, workspace: paths.Workspace, key: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def guard(self, text: str, client: str, workspace: paths.Workspace) -> str:  # pragma: no cover
        raise NotImplementedError


class EngineContext(ContextPort):
    """The real context layer (``engine.context``, imported when first used).
    The engine's warnings go to the second opening output (the context's
    ``resume_warnings``); the message path's repetition ledger is loaded
    and saved here."""

    def __init__(self) -> None:
        from engine import context  # layer 3; loaded only by events that need it
        self._ctx = context

    def _vault(self, vault: str, workspace: paths.Workspace, loaded: settings.Loaded) -> Any:
        return self._ctx.VaultContext.open(vault, workspace=workspace, loaded=loaded)

    def opening(self, *, vault, workspace, loaded, client, key, warnings, after_compact, now, part=None):
        first, second = self._ctx.opening(self._vault(vault, workspace, loaded), client=client, session_key=key,
                                          now=now, resume_warnings=tuple(warnings), compacted=after_compact,
                                          part=part)
        return first.text, second.text

    def message(self, *, vault, workspace, loaded, client, key, text, now):
        ledger = self._ctx.load_ledger(workspace, key)
        out = self._ctx.message(self._vault(vault, workspace, loaded), text, client=client, session_key=key,
                                now=now, ledger=ledger)
        if out.ledger is not None:
            self._ctx.save_ledger(workspace, out.ledger)
        return out.text

    def reset_repetition(self, *, workspace, key):
        self._ctx.reset_ledger(workspace, key)

    def guard(self, text, client, workspace):
        return self._ctx.guard(text, client, workspace=workspace).text


# ---------------------------------------------------------------------------
# time
# ---------------------------------------------------------------------------
class Deadline:
    """The hook's internal ceiling: the client's time-out less a margin. Everything an event
    does, background wait included, fits
    in it."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._end = clock() + max(0.0, seconds)

    def remaining(self) -> float:
        return max(0.0, self._end - self._clock())

    @property
    def passed(self) -> bool:
        return self.remaining() <= 0.0


def ceiling_seconds(kind: str) -> float:
    """Internal ceiling of an event kind: the registered time-out (the
    session end has its own) less ``hook_internal_margin_seconds``."""
    timeout = settings.default("session_end_hook_timeout_seconds" if kind == SESSION_END
                               else "hook_timeout_seconds")
    return float(timeout - settings.default("hook_internal_margin_seconds"))


# ---------------------------------------------------------------------------
# error log (bounded; time, event kind, error type; no content)
# ---------------------------------------------------------------------------
def _stamp(when: datetime.datetime) -> str:
    return card.aware(when).astimezone(datetime.timezone.utc).isoformat(timespec="seconds")


def _parse_time(value: Any) -> Optional[datetime.datetime]:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


@dataclass(frozen=True)
class LoggedError:
    time: datetime.datetime
    event: str  # event kind
    action: str  # the engine's action name
    error: str  # the exception's class name
    id: str = ""  # random; tells entries of the same second apart


def read_errors(workspace: paths.Workspace) -> list[LoggedError]:
    """The error log, oldest first; unreadable lines are skipped."""
    try:
        with open(workspace.error_log, "rb") as handle:
            raw = handle.read().decode("utf-8", "replace")
    except OSError:
        return []
    found = []
    for line in raw.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if formats.check(formats.ERROR_LOG, data) != formats.OK:
            continue
        when = _parse_time(data.get("time"))
        if when is None:
            continue
        ident = data.get("id") if isinstance(data.get("id"), str) and data.get("id") \
            else hashlib.sha256(line.encode("utf-8")).hexdigest()[:paths.DIGEST_LENGTH]
        found.append(LoggedError(when, str(data.get("event", "")), str(data.get("action", "")),
                                 str(data.get("error", "")), ident))
    return found


def log_error(workspace: paths.Workspace, *, event: str, action: str, error: BaseException,
              now: Optional[datetime.datetime] = None) -> None:
    """Add one entry: time, event kind, action, error type. Never the
    error's message (it may quote content) nor anything from the event.
    Entries older than ``log_keep_days`` and beyond ``error_log_max_entries``
    go. Best effort: a log that cannot be written is left."""
    when = card.aware(now)
    keep = datetime.timedelta(days=settings.default("log_keep_days"))
    kept = [e for e in read_errors(workspace) if when - e.time <= keep]
    kept.append(LoggedError(when, event, action, type(error).__name__, secrets.token_hex(paths.DIGEST_LENGTH // 2)))
    kept = kept[-settings.default("error_log_max_entries"):]
    lines = [json.dumps(formats.stamp(formats.ERROR_LOG, {"time": _stamp(e.time), "event": e.event,
                                                           "action": e.action, "error": e.error,
                                                           "id": e.id}),
                        ensure_ascii=False) for e in kept]
    try:
        fsio.write_workspace_file(workspace, workspace.error_log, ("\n".join(lines) + "\n").encode("utf-8"))
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------------------
# hook state (workspace; no message text)
# ---------------------------------------------------------------------------
@dataclass
class HookState:
    last_run: dict[str, str] = field(default_factory=dict)  # event kind -> time
    unknown_turns: list[str] = field(default_factory=list)  # times of unknown-form messages
    skipped: list[dict[str, str]] = field(default_factory=list)  # {"time", "event", "action"}
    errors_shown: list[str] = field(default_factory=list)  # ids of errors an opening already gave
    last_refresh: Optional[str] = None  # last index refresh started by a hook
    release_shown: Optional[str] = None  # the newer version an opening last announced
    # client id -> (event kind -> time): the health report's last event per
    # client (two clients may share one vault); None in a state
    # written before it (``last_run`` then stands for every client)
    by_client: Optional[dict[str, dict[str, str]]] = None
    # digests of the turns the client app made by itself (``Event.client_request``):
    # the rest of such a turn is silent
    client_turns: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, workspace: paths.Workspace) -> "HookState":
        try:
            with open(workspace.hook_state, "rb") as handle:
                data = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError):
            return cls()
        if formats.check(formats.HOOK_STATE, data) != formats.OK:
            return cls()

        def texts(name: str) -> list[str]:
            value = data.get(name)
            return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

        last = data.get("last_run")
        skipped = data.get("skipped")
        clients = data.get("last_run_by_client")
        return cls(
            by_client={c: {k: v for k, v in runs.items() if isinstance(v, str)}
                       for c, runs in clients.items() if isinstance(runs, dict)}
            if isinstance(clients, dict) else None,
            last_run={k: v for k, v in last.items() if isinstance(v, str)} if isinstance(last, dict) else {},
            unknown_turns=texts("unknown_turns"),
            skipped=[s for s in skipped if isinstance(s, dict)] if isinstance(skipped, list) else [],
            errors_shown=texts("errors_shown"),
            last_refresh=data.get("last_refresh") if isinstance(data.get("last_refresh"), str) else None,
            release_shown=data.get("release_shown") if isinstance(data.get("release_shown"), str) else None,
            client_turns=texts("client_turns"),
        )

    def save(self, workspace: paths.Workspace, now: datetime.datetime) -> None:
        keep = datetime.timedelta(days=settings.default("log_keep_days"))
        most = settings.default("hook_state_max_entries")

        def recent(value: Optional[str]) -> bool:
            when = _parse_time(value)
            return when is not None and now - when <= keep

        self.unknown_turns = [t for t in self.unknown_turns if recent(t)][-most:]
        self.skipped = [s for s in self.skipped if recent(s.get("time"))][-most:]
        self.errors_shown = self.errors_shown[-settings.default("error_log_max_entries"):]
        self.client_turns = self.client_turns[-most:]
        body = formats.stamp(formats.HOOK_STATE, {
            "last_run": self.last_run, "unknown_turns": self.unknown_turns, "skipped": self.skipped,
            "errors_shown": self.errors_shown, "last_refresh": self.last_refresh,
            "release_shown": self.release_shown, "last_run_by_client": self.by_client or {},
            "client_turns": self.client_turns})
        fsio.write_workspace_file(workspace, workspace.hook_state,
                                  (json.dumps(body, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


# ---------------------------------------------------------------------------
# background refresh (short lived, single flight; the platform flags of a background run live here only)
# ---------------------------------------------------------------------------
def _detach_options() -> dict[str, Any]:
    """Platform flags of a background run: its own session/process group,
    no console, no inherited handles (the client must not wait for it)."""
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                               "stderr": subprocess.DEVNULL, "close_fds": True}
    if paths.current_platform() == paths.WINDOWS:
        options["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0)
                                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                                    | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        options["start_new_session"] = True
    return options


class Background:
    """A started background refresh. ``wait(seconds)``: its index status
    when it ended in time, else None (it goes on alone)."""

    def __init__(self, process: Any):
        self._process = process

    def wait(self, seconds: float) -> Optional[str]:
        try:
            code = self._process.wait(timeout=max(0.0, seconds))
        except subprocess.TimeoutExpired:
            return None
        return next((status for status, exit_code in _REFRESH_EXIT.items() if exit_code == code), "error")


REFRESH_FLAG = "--refresh"
RELEASE_QUERY_FLAG = "--release-query"


def _child(flag: str, vault: str, workspace: paths.Workspace) -> tuple[list[str], dict[str, Any]]:
    """Command line and process options of a background child of this module,
    with the workspace's byte-code cache."""
    env = dict(os.environ)
    env.update(paths.pycache_environment(workspace))
    argv = [sys.executable, "-m", __name__, flag, os.path.abspath(vault), "--workspace", workspace.root]
    options = dict(_detach_options(), env=env, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return argv, options


def spawn_refresh(vault: str, workspace: paths.Workspace) -> Background:
    """Start ``python -m engine.events --refresh <vault>`` detached. OSError
    when it cannot start."""
    argv, options = _child(REFRESH_FLAG, vault, workspace)
    return Background(subprocess.Popen(argv, **options))


def spawn_release_query(vault: str, workspace: paths.Workspace) -> Optional[Any]:
    """Start the daily version query detached; nobody waits for it (its
    answer is read at a later opening). None when network use is switched
    off. OSError when it cannot start."""
    if not release.network_allowed():
        return None
    argv, options = _child(RELEASE_QUERY_FLAG, vault, workspace)
    return subprocess.Popen(argv, **options)


def refresh_child(vault: str, workspace: Optional[paths.Workspace] = None) -> int:
    """The background run itself: one budgeted refresh (single flight)."""
    from engine import index  # the database is loaded only here
    report = index.Index(vault, workspace=workspace).refresh(
        budget_seconds=float(settings.default("background_refresh_seconds")))
    return _REFRESH_EXIT.get(report.status, _REFRESH_EXIT["error"])


def release_query_child(vault: str, workspace: Optional[paths.Workspace] = None, *,
                        now: Optional[datetime.datetime] = None, fetch: Optional[release.Fetch] = None) -> int:
    """The background version query itself: asks the official address once
    when it is still due and switched on, and keeps the answer (a failed
    attempt too) in the workspace. Always 0: it has nobody to tell."""
    ws = workspace or paths.workspace_for(vault)
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    loaded = settings.load_for(vault, ws)
    if release.query_due(ws, now=moment, enabled=bool(loaded["update_check"])):
        release.check(vault, ws, now=moment, fetch=fetch,
                      keep=lambda path, data: fsio.write_workspace_file(ws, path, data))
    return 0


# ---------------------------------------------------------------------------
# the engine
# ---------------------------------------------------------------------------
class _Run:
    """One event being handled: deadline, error boundaries, notes."""

    def __init__(self, engine: "Engine", event: Event, workspace: paths.Workspace, now: datetime.datetime):
        self.engine, self.event, self.workspace, self.now = engine, event, workspace, now
        self.deadline = Deadline(engine.ceiling(event.kind), engine.clock)
        self.skipped: list[str] = []
        self.failed: list[str] = []
        # called with the guarded texts once they are final (marks "shown")
        self.delivered: list[Callable[[tuple[str, ...]], None]] = []

    def deadline_at(self) -> float:
        """The ceiling as a ``time.monotonic()`` value (for reading loops)."""
        return time.monotonic() + self.deadline.remaining()

    def act(self, name: str, job: Callable[[], Any], default: Any = None, *, optional: bool = True) -> Any:
        """Run one action inside its own error boundary. An optional action is skipped once the
        ceiling is reached."""
        if optional and self.deadline.passed:
            self.skipped.append(name)
            return default
        try:
            return job()
        except Exception as exc:  # noqa: BLE001 - the boundary is the point
            self.failed.append(name)
            log_error(self.workspace, event=self.event.kind, action=name, error=exc, now=self.now)
            return default

    def locked(self, name: str, job: Callable[[fsio.Gate], Any], default: Any = None) -> Any:
        """A job that needs the vault lock: tried for ``hook_lock_try_seconds``;
        busy, it is skipped and noted."""
        gate = fsio.Gate(self.event.vault, workspace=self.workspace, caller=fsio.HOOK)

        def job_under_lock() -> Any:
            try:
                with gate.locked():
                    return job(gate)
            except fsio.Busy:
                self.skipped.append(name)
                self.engine.note_skipped(self, name)
                return default
        return self.act(name, job_under_lock, default)


class Engine:
    """The event engine. Every argument is for tests: ``context`` (the
    context port), ``clock`` (monotonic seconds), ``now`` (aware wall time),
    ``spawn`` (starts the background refresh), ``spawn_query`` (starts the
    daily version query), ``background_wait`` and
    ``ceiling`` (seconds, override the settings), ``environ``."""

    def __init__(self, *, context: Optional[ContextPort] = None, clock: Callable[[], float] = time.monotonic,
                 now: Optional[Callable[[], datetime.datetime]] = None,
                 spawn: Callable[[str, paths.Workspace], Background] = spawn_refresh,
                 spawn_query: Callable[[str, paths.Workspace], Any] = spawn_release_query,
                 background_wait: Optional[float] = None, ceiling: Optional[float] = None,
                 environ: Optional[Mapping[str, str]] = None, workspace: Optional[paths.Workspace] = None):
        self._context = context
        self.clock = clock
        self._now = now or (lambda: card.aware(None))
        self.spawn = spawn
        self.spawn_query = spawn_query
        self._background_wait = background_wait
        self._ceiling = ceiling
        self.environ = os.environ if environ is None else environ
        self._workspace = workspace
        self._hook_state: Optional[HookState] = None

    # --- small helpers ------------------------------------------------------
    @property
    def context(self) -> ContextPort:
        if self._context is None:
            self._context = EngineContext()
        return self._context

    def ceiling(self, kind: str) -> float:
        return ceiling_seconds(kind) if self._ceiling is None else self._ceiling

    def background_wait(self) -> float:
        return float(settings.default("background_wait_seconds") if self._background_wait is None
                     else self._background_wait)

    def note_skipped(self, run: _Run, name: str) -> None:
        if self._hook_state is not None:
            self._hook_state.skipped.append({"time": _stamp(run.now), "event": run.event.kind, "action": name})

    def _silent(self, event: Event) -> bool:
        switch = self.environ.get(OFF_SWITCH, "")
        # a start without user input (a nested agent) gets nothing at all.
        # a sub-agent gets nothing; only its tool events are looked at,
        # for the main session's edit window (owner decision, 2026-12-09).
        sub_agent_tool = event.subagent and event.kind in SUB_AGENT_KINDS
        return (event.no_memory or (event.subagent and not sub_agent_tool) or not event.has_user_input
                or bool(switch and switch.strip() not in ("0", "")))

    # --- entry ---------------------------------------------------------------
    def handle(self, event: Event) -> Result:
        """Handle one event; always returns a valid :class:`Result`."""
        try:
            if self._silent(event) or event.kind not in KINDS:
                return Result()
            workspace = self._workspace or paths.workspace_for(event.vault)
        except Exception:  # noqa: BLE001 - not even a workspace: nothing to log into
            return Result()
        now = self._now()
        run = _Run(self, event, workspace, now)
        try:
            return self._handle(run)
        except Exception as exc:  # noqa: BLE001 - last boundary: a valid answer whatever happened
            run.failed.append("event")
            log_error(workspace, event=event.kind, action="event", error=exc, now=now)
            return Result(failed=tuple(run.failed))

    def _handle(self, run: _Run) -> Result:
        event = run.event
        loaded = run.act("settings", lambda: settings.load_for(event.vault, run.workspace),
                         settings.load(None, None), optional=False)
        if loaded["mode"] == settings.MODE_SILENT:
            return Result()
        self._hook_state = run.act("hook_state", lambda: HookState.load(run.workspace), HookState(),
                                   optional=False)
        if self._client_turn(run):
            return Result(skipped=tuple(run.skipped), failed=tuple(run.failed))
        key = session.derive_key(event.client, event.session_id)
        if event.part == 1 and event.kind in (SESSION_START, AFTER_COMPACT):
            return self._identity_only(run, key, loaded)
        if event.subagent:  # its writes go to the main session's window; no text at all
            {BEFORE_SHELL: self._before_shell, AFTER_TOOL: self._after_tool}[event.kind](run, key, loaded)
            return Result(skipped=tuple(run.skipped), failed=tuple(run.failed))
        handler = {
            SESSION_START: self._opening, AFTER_COMPACT: self._opening, USER_MESSAGE: self._message,
            BEFORE_SHELL: self._before_shell, AFTER_TOOL: self._after_tool, TURN_END: self._turn_end,
            BEFORE_COMPACT: self._before_compact, SESSION_END: self._session_end,
        }[event.kind]
        kind, texts, user_line = handler(run, key, loaded)
        guarded = tuple(run.act("guard", lambda t=t: self.context.guard(t, event.client, run.workspace), "",
                               optional=False)
                        for t in texts if t)
        line = (run.act("guard", lambda: self.context.guard(user_line, event.client, run.workspace), None,
                        optional=False)
                if user_line else None)
        guarded = tuple(t for t in guarded if t)
        if kind != SILENT and not guarded and not line:
            kind = SILENT
        for after in run.delivered:
            run.act("delivered", lambda after=after: after(guarded), optional=False)
        hook_state = self._hook_state
        hook_state.last_run[event.kind] = _stamp(run.now)
        if hook_state.by_client is None:
            hook_state.by_client = {}
        hook_state.by_client.setdefault(event.client, {})[event.kind] = _stamp(run.now)
        run.act("hook_state_save", lambda: hook_state.save(run.workspace, run.now), optional=False)
        return Result(kind, guarded, line or None, tuple(run.skipped), tuple(run.failed))

    def _client_turn(self, run: _Run) -> bool:
        """A turn the client app made by itself: its message is kept by turn
        (a digest of the id) and every event of that turn is left alone; the
        turn end lets the id go. Nothing else is read or written (no session
        record, no event time). False: an ordinary event."""
        event, hook_state = run.event, self._hook_state
        turn = _turn_digest(event.turn_id)
        if event.client_request:
            if turn is not None and turn not in hook_state.client_turns:
                hook_state.client_turns.append(turn)
                run.act("hook_state_save", lambda: hook_state.save(run.workspace, run.now), optional=False)
            return True
        if turn is None or turn not in hook_state.client_turns:
            return False
        if event.kind == TURN_END:
            hook_state.client_turns.remove(turn)
            run.act("hook_state_save", lambda: hook_state.save(run.workspace, run.now), optional=False)
        return True

    def _identity_only(self, run: _Run, key: str, loaded: settings.Loaded) -> Result:
        """Opening handler 1 of a two-handler client: output 1 only. It reads
        and writes nothing else (no session record, no hook state, no
        refresh): handler 2 runs at the same time and does the opening's
        work, so two writers never race on one file."""
        texts = self._opening_texts(run, key, loaded, (), run.event.kind == AFTER_COMPACT
                                    or run.event.after_compact, part=1)
        guarded = tuple(t for t in (run.act("guard", lambda t=t: self.context.guard(t, run.event.client,
                                                                                    run.workspace), "",
                                            optional=False) for t in texts if t) if t)
        return Result(CONTEXT if guarded else SILENT, guarded, None, tuple(run.skipped), tuple(run.failed))

    def _record(self, run: _Run, key: str, change=None) -> Optional[tuple[Any, session.WorkState, Any]]:
        return run.act("session_record", lambda: session.update(
            run.workspace, key, run.event.client, change, now=run.now), optional=False)

    # --- opening ------------------------------------------------------------------
    def _wants_refresh(self, loaded: settings.Loaded, now: datetime.datetime) -> bool:
        if loaded["mode"] != settings.MODE_FRUGAL:
            return True
        last = _parse_time(self._hook_state.last_refresh)
        gap = datetime.timedelta(minutes=settings.default("frugal_refresh_minutes"))
        return last is None or now - last >= gap

    def _renames(self, run: _Run) -> Optional[Notice]:
        """Role names an older version used are moved at this version's
        first opening or message (never while an install, upgrade or revert
        is half done; a busy lock leaves it to a later event). The line that
        says what moved, or None."""
        vault = run.event.vault
        if not run.act("renames_due", lambda: renames.needed(vault), False):
            return None
        if run.act("renames_half", lambda: release.half_transaction(run.workspace)) is not None:
            return None
        result = run.locked("renames", lambda gate: renames.apply(gate, now=run.now))
        return result.notice() if result is not None else None

    def _opening(self, run: _Run, key: str, loaded: settings.Loaded):
        event = run.event
        renamed = self._renames(run)
        started = self.clock()
        background = None
        wanted = self._wants_refresh(loaded, run.now)
        if wanted:
            background = run.act("refresh_start", lambda: self.spawn(event.vault, run.workspace))
            if background is not None:
                self._hook_state.last_refresh = _stamp(run.now)
        self._record(run, key)
        compacted = event.after_compact or event.kind == AFTER_COMPACT
        if compacted:  # the compaction trace resets the ledger too
            run.act("reset_repetition", lambda: self.context.reset_repetition(workspace=run.workspace, key=key))
        warnings: list[Notice] = [renamed] if renamed is not None else []
        # A half install, upgrade or revert: the
        # context still comes whole, with this line first.
        half = run.act("upgrade_half", lambda: release.half_transaction(run.workspace))
        if half is not None:
            warnings.append(release.half_notice(half))
        warnings.extend(self._release(run, loaded))
        run.locked("close_stale", lambda gate: session.close_stale_with_debt(gate, now=run.now))
        if "close_stale" in run.skipped:  # busy lock: close them now, their debt at a later opening
            gate = fsio.Gate(event.vault, workspace=run.workspace, caller=fsio.HOOK)
            run.act("close_stale_unsettled", lambda: session.close_stale_with_debt(gate, now=run.now, settle=False))
        debt = run.act("debt", lambda: session.debt_report(
            run.workspace, days=settings.default("save_debt_window_days"), now=run.now, unshown_only=True))
        if debt is not None and debt.count:
            notice = Notice("events.save_debt", {"count": debt.count, "days": settings.default("save_debt_window_days")})
            warnings.append(notice)
            self._mark_when_given(run, notice, lambda: session.mark_debt_shown(run.workspace, debt.keys))
        errors = run.act("errors", lambda: [e.id for e in read_errors(run.workspace)
                                            if e.id not in self._hook_state.errors_shown], [])
        if errors:
            notice = Notice("events.recent_errors", {"count": len(errors)})
            warnings.append(notice)
            self._mark_when_given(run, notice, lambda: self._hook_state.errors_shown.extend(errors))
        run.act("prune", lambda: session.prune(run.workspace, now=run.now))
        refreshed = None
        if background is not None:
            wait = min(self.background_wait() - (self.clock() - started), run.deadline.remaining())
            refreshed = run.act("refresh_wait", lambda: background.wait(wait))
        if wanted and refreshed != "done":
            warnings.append(Notice("events.index_behind", {}))
        return CONTEXT, self._opening_texts(run, key, loaded, warnings, compacted, part=event.part), None

    def _release(self, run: _Run, loaded: settings.Loaded) -> list[Notice]:
        """The daily version query is only started here, in the background
        (no network wait inside the hook); the lines come from the answer an
        earlier query kept. A withdrawn active version is said at every
        opening, a newer version once."""
        vault = run.event.vault
        if run.act("release_due", lambda: release.query_due(run.workspace, now=run.now,
                                                           enabled=bool(loaded["update_check"])), False):
            run.act("release_query_start", lambda: self.spawn_query(vault, run.workspace))
        installed = run.act("release_installed", lambda: release.active_version(vault))
        known = run.act("release_known", lambda: release.read_query(run.workspace, installed))
        if installed is None or known is None:
            return []
        if known.installed_withdrawn:
            return [Notice("upgrade.installed_withdrawn", {"version": installed})]
        newest = known.latest
        if known.status != release.NEWER or newest is None or newest == self._hook_state.release_shown:
            return []
        notice = Notice("events.release_newer", {"latest": newest, "installed": installed,
                                                 "shortcut": paths.UPDATE_SHORTCUT, "entry": naming.ENTRY_FILE})
        self._mark_when_given(run, notice, lambda: setattr(self._hook_state, "release_shown", newest))
        return [notice]

    def _opening_texts(self, run: _Run, key: str, loaded: settings.Loaded, warnings: Sequence[Notice],
                       compacted: bool, part: Optional[int] = None) -> tuple[str, ...]:
        """The opening outputs; with ``part`` only that one."""
        event = run.event
        part = part if part in OPENING_PARTS else None
        options = {"part": part} if part is not None else {}
        first, second = run.act("opening", lambda: self.context.opening(
            vault=event.vault, workspace=run.workspace, loaded=loaded, client=event.client, key=key,
            warnings=tuple(warnings), after_compact=compacted, now=run.now, **options), ("", ""),
            optional=False)
        return {None: (first, second), 1: (first,), 2: (second,)}[part]

    @staticmethod
    def _mark_when_given(run: _Run, notice: Notice, mark: Callable[[], Any]) -> None:
        """Mark a warning shown only once its line is in a text that goes out
        (an opening that failed, or a warning the share left out, shows it
        again next time)."""
        line = lang.message(notice.key, **notice.params)

        def after(texts: tuple[str, ...]) -> None:
            if any(line in text for text in texts):
                mark()
        run.delivered.append(after)

    # --- user message ---------------------------------------------------------------
    def _message(self, run: _Run, key: str, loaded: settings.Loaded):
        event = run.event
        source = session.classify_turn(event.message, origin=event.origin, subagent=event.subagent,
                                       has_user_input=event.has_user_input, markers=event.markers)
        if not source.gets_context:
            self._record(run, key)  # the session is alive; nothing else
            return SILENT, (), None
        if source.kind == session.UNKNOWN:
            self._hook_state.unknown_turns.append(_stamp(run.now))
        renamed = self._renames(run)
        text = event.message if isinstance(event.message, str) else ""
        marked = session.has_no_save_mark(text, loaded["no_save_marker"])

        def mark(state: session.WorkState) -> None:
            if marked:
                state.no_save = True
        self._record(run, key, mark)
        opening: tuple[str, ...] = ()
        if event.after_compact:  # a compaction trace on the message (no compaction event)
            run.act("reset_repetition", lambda: self.context.reset_repetition(workspace=run.workspace, key=key))
            opening = self._opening_texts(run, key, loaded, (), True)
        if self._wants_refresh(loaded, run.now):
            run.act("refresh", lambda: self._refresh_here(run))
        # every message goes to the context: it picks the "where were we" path
        # itself, and searches when the question also names a topic
        body = run.act("message_context", lambda: self.context.message(
            vault=event.vault, workspace=run.workspace, loaded=loaded, client=event.client, key=key, text=text,
            now=run.now), "", optional=False)
        if renamed is not None:
            line = lang.message(renamed.key, **dict(renamed.params))
            body = line + "\n\n" + body if body else line
        client = spec.CLIENTS.get(event.client)

        def deliver(state: session.WorkState) -> str:
            """Waiting reminders that fit after the context, taken; the rest
            wait for the next message (the context's frame is never cut).
            First, once per session and again when it changes, a permission
            mode in which no command asks for permission (the installation
            does not ask about the system's commands then)."""
            told = body
            mode = event.permission_mode if event.permission_mode in spec.CLAUDE_CODE_NO_PROMPT_MODES else None
            if mode != state.mode_told and (mode is not None or state.mode_told is not None):
                state.mode_told = mode
                if mode is not None:
                    line = lang.message("context.permission_mode", mode=mode)
                    told = line + "\n\n" + body if body else line
            if state.no_save:
                state.pending = []
                return told
            joined, kept = told, []
            for item in state.pending:
                line = lang.message(item["key"], **dict(item.get("params") or {}))
                candidate = joined + "\n\n" + line if joined else line
                if client is not None and spec.fits(client, candidate):
                    joined = candidate
                else:
                    kept.append(item)
            state.pending = kept
            return joined
        done = self._record(run, key, deliver)
        joined = done[2] if done else body
        return CONTEXT, opening + (joined,), None

    def _refresh_here(self, run: _Run) -> Optional[str]:
        """The message's refresh, in this process, within the background wait
        (single flight: busy goes on with the index as it is)."""
        from engine import index  # the database is loaded only when refreshing
        budget = min(self.background_wait(), run.deadline.remaining())
        report = index.Index(run.event.vault, workspace=run.workspace).refresh(budget_seconds=budget)
        self._hook_state.last_refresh = _stamp(run.now)
        return report.status

    # --- tools ---------------------------------------------------------------------
    def _before_shell(self, run: _Run, key: str, loaded: settings.Loaded):
        stamp = time.time_ns()
        event = run.event
        tool = _tool_key(event)
        if event.subagent and tool is None:  # no id: its stamp could not be told apart
            return SILENT, (), None
        targets = run.act("note_targets", lambda: session.note_targets(event.vault, event.command, cwd=event.cwd),
                          []) if isinstance(event.command, str) else []
        self._record(run, key, lambda state: session.shell_started(state, tool, stamp, now=run.now,
                                                                   targets=targets))
        return SILENT, (), None

    def _after_tool(self, run: _Run, key: str, loaded: settings.Loaded):
        event = run.event
        if event.tool == TOOL_EDIT:
            observed = run.act("observe_edit", lambda: session.vault_paths(event.vault, event.paths, event.cwd), [])
            change = (lambda state: session.record_edits(state, observed, run.now)) if observed else None
            self._record(run, key, change)
        elif event.tool == TOOL_SHELL:
            holder: dict[str, list[str]] = {"paths": []}

            tool, fallback = _tool_key(event), not event.subagent

            def change(state: session.WorkState) -> None:
                if event.subagent and tool is None:
                    return
                targets = session.take_shell_targets(state, tool, fallback=fallback)
                started = session.shell_finished(state, tool, fallback=fallback)
                if started is None or not isinstance(event.command, str):
                    return
                seen = run.act("observe_shell", lambda: session.shell_observe(
                    event.vault, event.command, cwd=event.cwd, started_ns=started, deadline=run.deadline_at(),
                    targets=targets), session.ShellObservation())
                holder["paths"] = list(seen.edits)
                session.record_edits(state, seen.edits, run.now)
            self._record(run, key, change)
            observed = holder["paths"]
        else:
            self._record(run, key)
            return SILENT, (), None
        if event.subagent:  # no warning to a sub-agent
            return SILENT, (), None
        notices = run.act("memory_caps", lambda: _memory_notices(event.vault, run.workspace, observed, run.now),
                          [])
        if not notices:
            return SILENT, (), None
        client = spec.CLIENTS.get(event.client)
        if client is not None and not client.after_tool_context:
            # the client's after-tool answer takes no context; the
            # warning waits for the next message
            self._record(run, key, lambda state: [session.add_pending(state, k, p) for k, p in notices])
            return SILENT, (), None
        return CONTEXT, ("\n".join(lang.message(k, **p) for k, p in notices),), None

    # --- turn end --------------------------------------------------------------------
    def _turn_end(self, run: _Run, key: str, loaded: settings.Loaded):
        event = run.event
        record = run.act("read_record", lambda: session.read_record(run.workspace, key), optional=False)
        if record is None:
            self._record(run, key)
            return SILENT, (), None
        outcome: dict[str, Optional[str]] = {"stop": None, "line": None}

        def decide(gate: fsio.Gate) -> Any:
            def change(state: session.WorkState) -> None:
                if state.window_open:
                    session.settle_window(gate, key, state)
                if state.no_save or event.stop_continuation:
                    lessons = []  # never on a continuation; looked at again at the next turn end
                else:
                    lessons = run.act("lesson_reminders", lambda: _lesson_reminders(gate, key, record, state), [])
                stops: list[str] = []
                if state.window_open and not state.no_save and not event.stop_continuation:
                    interim_due = (loaded["interim_save"] and state.reminded and not state.interim_asked
                                   and run.now - state.window_opened
                                   >= datetime.timedelta(minutes=settings.default("interim_save_after_minutes")))
                    if not state.reminded:
                        state.reminded = True
                        if loaded["turn_end_reminder"] == TURN_END_SOFT:
                            session.add_pending(state, "events.save_reminder_soft", window=True)
                        else:
                            stops.append(lang.message("events.save_reminder", count=len(state.window_paths)))
                    elif interim_due:
                        state.interim_asked = True
                        stops.append(lang.message("events.interim_save"))
                # lesson reminders take the same way (owner decision, 2026-12-09): this
                # turn end stops once, the soft setting gives a line at the next message
                for message_key, params in lessons or ():
                    if loaded["turn_end_reminder"] == TURN_END_SOFT:
                        session.add_pending(state, message_key, params)
                    else:
                        stops.append(lang.message(message_key, **params))
                if stops:
                    outcome["stop"] = "\n\n".join(stops)
                if loaded["turn_end_line"] and state.edited:
                    outcome["line"] = (lang.message("events.turn_end_line_unsaved", count=len(state.window_paths))
                                       if state.window_open else
                                       lang.message("events.turn_end_line_saved", count=state.last_window_count))
            return session.update(run.workspace, key, event.client, change, now=run.now)

        if session.work_of(record).window_open:
            # a save may be under way: decide under the vault lock, or skip
            run.locked("settle_window", decide)
            if "settle_window" in run.skipped or "settle_window" in run.failed:
                self._record(run, key)
                return SILENT, (), None
        else:
            gate = fsio.Gate(event.vault, workspace=run.workspace, caller=fsio.HOOK)
            run.act("turn_end", lambda: decide(gate), optional=False)
        if outcome["stop"]:
            client = spec.CLIENTS.get(event.client)
            if client is not None and client.stop_hides_answer:
                outcome["stop"] += "\n\n" + lang.message("events.stop_repeat_answer")
            return STOP, (outcome["stop"],), outcome["line"]
        return SILENT, (), outcome["line"]

    # --- compaction and session end ----------------------------------------------------
    def _before_compact(self, run: _Run, key: str, loaded: settings.Loaded):
        run.act("reset_repetition", lambda: self.context.reset_repetition(workspace=run.workspace, key=key))

        def change(state: session.WorkState) -> None:
            if loaded["interim_save"] and state.window_open and not state.interim_asked and not state.no_save:
                state.interim_asked = True
                session.add_pending(state, "events.interim_save", window=True)
        self._record(run, key, change)
        return SILENT, (), None

    def _session_end(self, run: _Run, key: str, loaded: settings.Loaded):
        # the "already shown" ledger is reset at the session's close too
        run.act("reset_repetition", lambda: self.context.reset_repetition(workspace=run.workspace, key=key))
        def close(gate: fsio.Gate) -> Any:
            return session.close_with_debt(gate, key, now=run.now)
        run.locked("close", close)
        if "close" in run.skipped:  # busy lock: close now, work the debt out at the next opening
            gate = fsio.Gate(run.event.vault, workspace=run.workspace, caller=fsio.HOOK)
            run.act("close_unsettled", lambda: session.close_with_debt(gate, key, now=run.now, settle=False),
                    optional=False)
        return SILENT, (), None


def _turn_digest(turn_id: Optional[str]) -> Optional[str]:
    """What the hook state keeps of a client's turn id (never the id itself)."""
    if not isinstance(turn_id, str) or not turn_id:
        return None
    return hashlib.sha256(turn_id.encode("utf-8", "surrogatepass")).hexdigest()[:TURN_DIGEST_CHARS]


def _tool_key(event: Event) -> Optional[str]:
    """Where a shell tool's stamp is kept: the tool id; a sub-agent's under
    its own name, so that it never meets the main session's (None: a
    sub-agent tool without an id)."""
    if not event.subagent:
        return event.tool_id
    if not event.tool_id:
        return None
    return SUB_AGENT_TOOL + (event.agent or "") + ":" + event.tool_id


# ---------------------------------------------------------------------------
# reminders and warnings
# ---------------------------------------------------------------------------
def _lesson_reminders(gate: fsio.Gate, key: str, record: session.SessionRecord,
                      state: session.WorkState) -> list[tuple[str, dict[str, Any]]]:
    """The two lesson reminders, once per receipt of this session:
    a lesson but no knowledge note updated and no candidate opened in the
    session; neither a lesson nor the reason for none, with edits."""
    from engine import records  # read only
    prefix = key[:card.PREFIX_CHARS]
    since = record.first_event.date() - datetime.timedelta(days=1)
    found = records.digest(gate, session_prefix=prefix, since=since)
    if found.status != "ok":
        return []
    first = record.first_event.replace(microsecond=0)
    fresh = [r for r in found.receipts if r.created is not None and r.created >= first
             and r.path not in state.receipts_checked]
    if not fresh:
        return []
    try:
        candidates = [c for c in records.lessons(gate) if c.session_prefix == prefix
                      and c.created is not None and c.created >= first]
    except (OSError, fsio.Unreadable):
        candidates = None
    out = []
    for receipt in sorted(fresh, key=lambda r: r.created):
        state.receipts_checked.append(receipt.path)
        if receipt.lesson.strip():
            if candidates is not None and not candidates and not state.knowledge_edited:
                out.append(("events.lesson_unlinked", {"path": receipt.path}))
        elif not receipt.lesson_none_reason.strip() and state.edited:
            out.append(("events.lesson_missing", {"path": receipt.path}))
    return out


_MEMORY_CAPS = {"core": "core_cap", "rules": "rules_cap", "last_session": "last_session_cap",
                "open_topics": "open_topics_cap"}
_ARCHIVED_ROLES = ("last_session", "open_topics")


def _memory_notices(vault: str, workspace: paths.Workspace, relpaths: Iterable[str],
                    now: datetime.datetime) -> list[tuple[str, dict[str, Any]]]:
    """A memory file this session just wrote is near (``prewarn_ratio``) or
    over its cap (hygiene warning, "when written"): (catalogue
    key, parameters) of each warning."""
    written = {rel.casefold() for rel in relpaths}
    gate = fsio.Gate(vault, workspace=workspace, caller=fsio.HOOK)
    out = []
    for role, cap_key in _MEMORY_CAPS.items():
        rel = paths.ROLES[role]
        if rel.casefold() not in written:
            continue
        try:
            text = gate.read(rel).text
        except (OSError, fsio.Unreadable):
            continue
        size = len(text)
        if role == "last_session":
            size = card.size_report(card.parse(text), session.open_prefixes(workspace, now), now).measured
        cap = settings.default(cap_key)
        if size > cap:
            advice = "events.memory_over_cap_archive" if role in _ARCHIVED_ROLES else "events.memory_over_cap"
            out.append((advice, {"path": rel, "size": size, "cap": cap}))
        elif size >= cap * settings.default("prewarn_ratio"):
            out.append(("events.memory_near_cap", {"path": rel, "size": size, "cap": cap}))
    return out


# ---------------------------------------------------------------------------
# module entry points
# ---------------------------------------------------------------------------
def handle(event: Event, **options: Any) -> Result:
    """Handle one event with a default :class:`Engine` (options: its arguments)."""
    return Engine(**options).handle(event)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """``python -m engine.events --refresh|--release-query <vault>
    [--workspace <folder>]``: the background refresh, or the daily version query."""
    args = list(sys.argv[1:] if argv is None else argv)
    children = {REFRESH_FLAG: refresh_child, RELEASE_QUERY_FLAG: release_query_child}
    if len(args) not in (2, 4) or args[0] not in children or (len(args) == 4 and args[2] != "--workspace"):  # boundaries: number-ok
        return _REFRESH_EXIT["error"]
    try:
        workspace = paths.Workspace(os.path.abspath(args[3])) if len(args) == 4 else None  # boundaries: number-ok
        return children[args[0]](args[1], workspace)
    except Exception:  # noqa: BLE001 - a background run never raises
        return _REFRESH_EXIT["error"]


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "AFTER_COMPACT", "AFTER_TOOL", "BEFORE_COMPACT", "BEFORE_SHELL", "CONTEXT", "KINDS", "SESSION_END",
    "SESSION_START", "SILENT", "STOP", "TOOL_EDIT", "TOOL_OTHER", "TOOL_SHELL", "TURN_END", "USER_MESSAGE",
    "OPENING_PARTS", "Background", "ContextPort", "Deadline", "Engine", "EngineContext", "Event", "HookState",
    "LoggedError",
    "Result", "ceiling_seconds", "handle", "log_error", "main", "read_errors", "refresh_child",
    "release_query_child", "spawn_refresh", "spawn_release_query",
]
