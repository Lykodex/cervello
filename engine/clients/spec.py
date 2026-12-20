"""Client *data* for Claude Code, Antigravity and Codex. No behaviour: translating events and
shaping answers is
``clients.adapters`` (layer 5).

Layer 0; imports ``settings`` for the numeric limits (numbers live there).
Each value cites its source. ``None`` means "not known beforehand"; such fields are
filled from the client's official documentation when the adapter is written
and listed in :data:`OPEN_POINTS`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping, Optional

from engine import settings

# --- units in which a client measures its output limit ---------------------
UTF16_UNITS = "utf16_units"
UTF8_BYTES = "utf8_bytes"
CHARS = "chars"
TOKENS = "tokens"
UNITS = (UTF16_UNITS, UTF8_BYTES, CHARS, TOKENS)

# --- normalised event kinds --------------------
SESSION_START = "session_start"
USER_MESSAGE = "user_message"
BEFORE_SHELL = "before_shell"
AFTER_TOOL = "after_tool"
TURN_END = "turn_end"
BEFORE_COMPACT = "before_compact"
AFTER_COMPACT = "after_compact"
SESSION_END = "session_end"
EVENT_KINDS = (
    SESSION_START,
    USER_MESSAGE,
    BEFORE_SHELL,
    AFTER_TOOL,
    TURN_END,
    BEFORE_COMPACT,
    AFTER_COMPACT,
    SESSION_END,
)

# --- how a client's hook registry file holds handlers -----------------------
EVENTS_SHAPE = "events"
NAMED_SHAPE = "named"

# --- how context reaches the model -----------------------------------------
ADDITIONAL_CONTEXT = "additional_context"
INJECT_STEPS = "inject_steps"

FULL = "full"
SUPPORTED = "supported"
EXPERIMENTAL = "experimental"


def measure(text: str, unit: str, *, chars_per_token: float | None = None) -> int:
    """Length of ``text`` in ``unit``.

    UTF-16 code units: astral characters (most emoji) count 2, ZWJ sequences
    count every member. Tokens need an explicit conservative ratio (not yet measured), so there
    is no default for it.
    """
    if unit == UTF16_UNITS:
        return len(text.encode("utf-16-le")) // 2
    if unit == UTF8_BYTES:
        return len(text.encode("utf-8"))
    if unit == CHARS:
        return len(text)
    if unit == TOKENS:
        if not chars_per_token or chars_per_token <= 0:
            raise ValueError("token estimate needs a positive chars_per_token ratio")
        return math.ceil(len(text) / chars_per_token)
    raise ValueError(f"unknown unit {unit!r}")


@dataclass(frozen=True)
class OutputLimit:
    value: int
    unit: str
    per: str  # what one limit covers: "string", "handler", "step"
    inclusive: bool
    measured: bool  # confirmed in a live session
    note: str = ""
    # tokens only: the conservative characters-per-token ratio the limit is
    # measured with (not yet measured); None for the other units
    chars_per_token: Optional[float] = None


@dataclass(frozen=True)
class ClientSpec:
    id: str
    status: str
    # normalised kind -> client event name; None = no such event / unknown
    events: Mapping[str, str | None]
    context_delivery: str
    output_limit: OutputLimit
    multiple_handlers: str  # how several handlers on one event behave
    opening_handlers: int  # handlers (= separate outputs) used at opening
    has_compact_event: bool
    compact_trace: str | None  # where compaction is seen without an event
    hook_registry_file: str | None  # relative to the vault, "/" separated
    skills_dir: str  # relative to the vault, "/" separated
    minimal_response: str | None  # smallest valid hook answer on stdout
    session_logs: str | None  # where the client keeps local session logs
    subagent_marker: str | None  # how a sub-agent invocation is recognised
    trust_step: str
    # The client's own instruction file at the vault root when it is not the
    # shared one (Claude Code reads CLAUDE.md), and the
    # line that imports the shared file from it. None: the client reads the
    # shared file itself.
    own_instruction_file: str | None = None
    import_line: str | None = None
    # what the client keeps or cannot take.
    # ``message_only_new``: everything given stays in the history, so the
    # message context is given only when it holds sections the model has not
    # seen (the key line comes only with it); ``repetition_always``: the
    # repetition guard cannot be turned off; ``after_tool_context``: the
    # after-tool event's answer can carry context (otherwise a warning waits
    # for the next message); ``stop_hides_answer``: when the turn-end hook
    # sends the agent back to work, the client shows only the new turn's last
    # message, so the answer given before the reminder leaves the user's
    # screen (the reminder asks the agent to write it again, briefly).
    message_only_new: bool = False
    repetition_always: bool = False
    after_tool_context: bool = True
    stop_hides_answer: bool = False


# The shared instruction file at the vault root: the managed
# block lives here, between two marks.
SHARED_INSTRUCTION_FILE = "AGENTS.md"


@dataclass(frozen=True)
class Registration:
    """One hook handler the installer (and the development registration)
    writes into the client's registry: the client event, its matcher (None:
    every occurrence), the opening part it gives (``events.Event.part``;
    None: not an opening handler), the settings key of its time-out and
    whether the handler carries the client's output limit
    (``HookProtocol.context_limit_field``; Codex)."""

    event: str
    matcher: Optional[str] = None
    part: Optional[int] = None
    timeout_key: str = "hook_timeout_seconds"
    context_limit: bool = False


@dataclass(frozen=True)
class HookProtocol:
    """How a client calls a command hook and reads its answer (client data,
    no behaviour; the adapter in ``clients.adapters`` uses it).

    * ``registrations``: the handlers to register, in order.
    * ``input``: meaning -> field of the input JSON on standard input.
    * ``aliases``: more client events -> the normalised kind they map to
      (besides ``ClientSpec.events``).
    * ``opening_sources``: values of the opening's source field;
      ``compact_source``: the one that means "after a compaction".
    * ``edit_tools``: tool name -> input fields that hold the written path;
      ``shell_tools``: tool name -> input field of the command text.
    * ``artificial_prompts``: (prefix, origin, origin when ``report_mark`` is
      in the text) of prompts the client itself submits (background task
      notifications); ``report_mark`` tells a sub-agent report apart.
    * ``user_prompt_tags``: leading tags the client puts into a prompt the
      user typed or pasted (not an unknown form).
    * ``context_events``: events whose answer may carry extra context;
      ``answer``: the field names of the answer JSON.
    """

    registrations: tuple[Registration, ...]
    input: Mapping[str, str]
    aliases: Mapping[str, str]
    opening_sources: tuple[str, ...]
    compact_source: str
    edit_tools: Mapping[str, tuple[str, ...]]
    shell_tools: Mapping[str, str]
    artificial_prompts: tuple[tuple[str, str, str], ...]
    report_mark: str
    user_prompt_tags: tuple[str, ...]
    context_events: tuple[str, ...]
    answer: Mapping[str, str]
    exit_ok: int = 0  # the exit status of every answer (2 would block, others show an error)
    # How the registry file holds handlers: ``EVENTS_SHAPE`` = {"hooks": {event:
    # [matcher groups]}} (Claude Code); ``NAMED_SHAPE`` = {name: {event: [...]}}
    # with matcher groups only for ``tool_events`` and plain handler lists
    # otherwise (Antigravity); our handlers go under the product's name
    # (``naming.PRODUCT``, read by setup: this layer does not import it).
    registry_shape: str = EVENTS_SHAPE
    tool_events: tuple[str, ...] = ()
    # client event -> its smallest valid answer when it is not
    # ``ClientSpec.minimal_response`` (a field the client requires)
    minimal_by_event: Mapping[str, str] = field(default_factory=dict)
    # the handler field that raises the client's output limit for that handler
    # (written with ``ClientSpec.output_limit.value``); None: the client has none
    context_limit_field: Optional[str] = None
    # user inputs that are the client's own commands, not a user turn
    # (Antigravity's /compact): no message context, no turn-end reminder
    client_commands: tuple[str, ...] = ()
    # the start of a prompt (leading blanks and letter case ignored) the
    # client app makes by itself in a session of its own (Codex's suggested
    # next message): no context, nothing counted, and the rest of that turn
    # (its turn end included) is silent too (``events.Event.client_request``)
    client_request_marks: tuple[str, ...] = ()
    # opening sources whose session already holds the parent's history, the
    # opening included (Codex's fork): no event, the opening is not given again
    inherited_sources: tuple[str, ...] = ()


CLAUDE_CODE = ClientSpec(
    id="claude-code",
    status=FULL,
    events={
        SESSION_START: "SessionStart",
        USER_MESSAGE: "UserPromptSubmit",
        BEFORE_SHELL: "PreToolUse",
        AFTER_TOOL: "PostToolUse",
        TURN_END: "Stop",
        BEFORE_COMPACT: "PreCompact",
        # opening event re-runs with source=compact; "PostCompact" exists but
        # takes no extra context (official hook reference, 2026-12-09), so it is not used
        AFTER_COMPACT: None,
        SESSION_END: "SessionEnd",
    },
    context_delivery=ADDITIONAL_CONTEXT,
    output_limit=OutputLimit(
        settings.default("claude_code_output_limit"), UTF16_UNITS, "string", True, True,
        "longer output goes to a file; the model gets its path and a 2,000-unit preview",
    ),
    multiple_handlers="separate outputs, each measured alone, order not fixed",
    opening_handlers=2,
    has_compact_event=True,
    compact_trace=None,
    hook_registry_file=".claude/settings.local.json",
    skills_dir=".claude/skills",
    minimal_response="",
    session_logs="~/.claude/projects/<folder derived from cwd>/<session>.jsonl; filter by the cwd field",
    subagent_marker="agent_id field (a sub-agent or in-process teammate); agent_type alone also comes with "
                    "--agent in the main session; no opening or message event for sub-agents",
    trust_step="folder trust",
    # official memory page (code.claude.com/docs/en/memory, read 2026-12-09):
    # "CLAUDE.md files can import additional files using @path/to/import"
    own_instruction_file="CLAUDE.md",
    import_line="@" + SHARED_INSTRUCTION_FILE,
)

# Claude Code hook protocol. Source: the official hook reference
# (code.claude.com/docs/en/hooks, read 2026-12-09) and the cleaned live
# samples in tests/clients/claude_code/ (Claude Code 2.1.339).
CLAUDE_CODE_HOOKS = HookProtocol(
    registrations=(
        Registration("SessionStart", part=1),  # two handlers, two outputs
        Registration("SessionStart", part=2),
        Registration("UserPromptSubmit"),
        Registration("PreToolUse", "Bash|PowerShell"),
        Registration("PostToolUse", "Edit|Write|NotebookEdit|Bash|PowerShell"),
        Registration("PostToolUseFailure", "Bash|PowerShell"),  # a command that failed may still have written
        Registration("Stop"),
        Registration("PreCompact"),
        Registration("SessionEnd", timeout_key="session_end_hook_timeout_seconds"),
    ),
    input={
        "event": "hook_event_name", "session_id": "session_id", "cwd": "cwd", "source": "source",
        "prompt": "prompt", "tool_name": "tool_name", "tool_input": "tool_input", "tool_id": "tool_use_id",
        "stop_continuation": "stop_hook_active", "agent_id": "agent_id",
        "permission_mode": "permission_mode",
    },
    aliases={"PostToolUseFailure": AFTER_TOOL},
    opening_sources=("startup", "resume", "clear", "compact", "fork"),
    compact_source="compact",
    edit_tools={"Edit": ("file_path",), "Write": ("file_path",), "NotebookEdit": ("notebook_path",)},
    shell_tools={"Bash": "command", "PowerShell": "command"},
    # background command, Monitor event and background sub-agent: all arrive as
    # a prompt that starts with this tag (live samples); a report carries <result>
    artificial_prompts=(("<task-notification>", "notification", "subagent_report"),),
    report_mark="<result>",
    user_prompt_tags=("pasted_content",),
    # not Stop: extra context there keeps the conversation going (a stop that
    # the stop_hook_active guard would not cover); the turn end stops only by decision
    context_events=("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure"),
    answer={
        "specific": "hookSpecificOutput", "event": "hookEventName", "context": "additionalContext",
        "decision": "decision", "block": "block", "reason": "reason", "user_line": "systemMessage",
    },
)

# client id -> hook protocol (the clients whose adapter exists)

ANTIGRAVITY = ClientSpec(
    id="antigravity",
    status=SUPPORTED,
    events={
        # comes with the first user message, before the first model call; once per new
        # conversation: a resumed one (--conversation) gets none
        SESSION_START: "SessionStart",
        USER_MESSAGE: "PreInvocation",  # only while invocationNum == 0
        BEFORE_SHELL: "PreToolUse",  # the shell tool only (its time stamp is kept)
        AFTER_TOOL: "PostToolUse",
        TURN_END: "Stop",  # only when fullyIdle
        BEFORE_COMPACT: None,
        AFTER_COMPACT: None,  # no event; the transcript's CHECKPOINT step
        SESSION_END: None,
    },
    context_delivery=INJECT_STEPS,
    output_limit=OutputLimit(
        settings.default("antigravity_step_limit"), UTF8_BYTES, "step", True, True,
        "undocumented; ~48 KiB measured, the tail is cut and a note added",
    ),
    multiple_handlers="each output is its own step, never merged",
    opening_handlers=2,
    has_compact_event=False,
    compact_trace="transcript at transcriptPath: latest step with source SYSTEM and type CHECKPOINT",
    hook_registry_file=".agents/hooks.json",
    skills_dir=".agents/skills",
    # the answer when the event is not known (unreadable input, the entry
    # file's first stage): PreToolUse requires "decision" and "allow" defers to
    # the next hook or the default policy; Stop takes any value but
    # "continue" as a stop; the other events ignore it. A known event gets
    # its own (``HookProtocol.minimal_by_event``, "{}" for the others).
    minimal_response='{"decision": "allow"}',
    session_logs="transcriptPath from the hook input (JSONL)",
    subagent_marker="rootConversationId differs from conversationId; lastUserInput empty",
    trust_step="folder trust (the app asks; a headless run does not)",
    message_only_new=True,
    repetition_always=True,
    after_tool_context=False,  # PostToolUse answers {} only (official hook page)
    stop_hides_answer=True,  # seen in the desktop app: only the last message of the new turn stays
)

# Antigravity hook protocol. Source: the official hook page
# (antigravity.google/docs/hooks, read 2026-12-10) and the cleaned live
# samples in tests/clients/antigravity/ (agy 1.5.28).
ANTIGRAVITY_HOOKS = HookProtocol(
    registrations=(
        Registration("SessionStart", part=1),  # two handlers, two steps
        Registration("SessionStart", part=2),
        Registration("PreInvocation"),
        Registration("PreToolUse", "run_command"),
        Registration("PostToolUse", "write_file|edit_file|run_command"),
        Registration("Stop"),
    ),
    input={
        "event": "hookEventName", "session_id": "conversationId", "root_id": "rootConversationId",
        "cwd": "cwd", "prompt": "lastUserInput", "invocation": "invocationNum", "transcript": "transcriptPath",
        "tool_call": "toolCall", "tool_name": "name", "tool_input": "args", "tool_id": "id",
        "stop_continuation": "continuationActive", "idle": "fullyIdle",
    },
    aliases={},
    opening_sources=(),
    compact_source="",
    # active tool names (official hook page); the path argument as captured live
    edit_tools={"write_file": ("Path",), "edit_file": ("Path",)},
    shell_tools={"run_command": "CommandLine"},
    artificial_prompts=(),
    report_mark="",
    user_prompt_tags=(),
    context_events=("SessionStart", "PreInvocation"),
    answer={
        "inject": "injectSteps", "system": "systemMessage", "decision": "decision", "continue": "continue",
        "reason": "reason", "allow": "allow",
        # the transcript (JSONL, one step a line): the compaction step and the user's input step
        "step_index": "step_index", "step_source": "source", "step_type": "type",
        "checkpoint_source": "SYSTEM", "checkpoint_type": "CHECKPOINT", "input_type": "USER_INPUT",
    },
    registry_shape=NAMED_SHAPE,
    tool_events=("PreToolUse", "PostToolUse"),
    # "{}": what the hooks gave without an error (agy 1.5.26, 1.5.28); "decision" is required in a
    # PreToolUse answer (official hook page)
    minimal_by_event={"PreToolUse": '{"decision": "allow"}', "SessionStart": "{}", "PreInvocation": "{}",
                      "PostInvocation": "{}", "PostToolUse": "{}", "Stop": "{}"},
    # a command the client runs itself, not a user turn (no context, no turn-end reminder)
    client_commands=("/compact",),
)

# Codex. Source: the official hook reference (developers.openai.com/codex/hooks,
# served at learn.chatgpt.com/docs/hooks, read 2026-12-10), config and skills
# pages; tried live on 2026-12-17 (codex-cli 0.178.0-alpha.5 headless, Codex
# Desktop 0.178.0-alpha.5): the samples in tests/clients/codex/ follow the
# documented fields, the live inputs matched them.
CODEX = ClientSpec(
    id="codex",
    status=SUPPORTED,
    events={
        SESSION_START: "SessionStart",  # runs in the desktop app too once the hooks are approved (2026-12-17)
        USER_MESSAGE: "UserPromptSubmit",
        BEFORE_SHELL: "PreToolUse",
        AFTER_TOOL: "PostToolUse",
        TURN_END: "Stop",  # answer: JSON or nothing, never plain text; a stop's reason opens a new turn
        BEFORE_COMPACT: "PreCompact",
        # after a root session compacts, SessionStart runs again with source=compact;
        # PostCompact takes no extra context, so it is not used
        AFTER_COMPACT: None,
        SESSION_END: "SessionEnd",  # main thread only; default time-out 1 s, at most 3
    },
    context_delivery=ADDITIONAL_CONTEXT,
    output_limit=OutputLimit(
        settings.default("codex_output_limit"), TOKENS, "handler", True, True,
        "token threshold per handler, raised in the registration (additionalContextLimit, default about "
        "2,500); longer output is spilled to a file and the model gets a preview. Measured live (2026-12-17): "
        "Codex counts this limit as UTF-8 bytes / 4, so one token per character never undercounts",
        chars_per_token=settings.default("codex_chars_per_token"),
    ),
    multiple_handlers="concurrent, order not fixed",
    opening_handlers=1,  # one handler, both opening outputs in one string, each under its own title
    has_compact_event=True,
    compact_trace=None,
    hook_registry_file=".codex/hooks.json",  # loaded only in a trusted project
    skills_dir=".agents/skills",
    minimal_response="",  # exit 0 with no output is success for every event
    session_logs="transcript_path from the hook input (may be null; its format is not a stable interface)",
    subagent_marker="agent_id and agent_type on the sub-agent's tool events and on SubagentStart/Stop "
                    "(seen live); no SessionStart or UserPromptSubmit runs for a sub-agent; its hooks carry "
                    "the parent's session_id; by default it inherits the parent's history, opening included",
    trust_step="project trust (the project's .codex/ layers load only in a trusted project) and approval of "
               "each hook (desktop app: Settings -> Hooks; terminal: /hooks). A hook not approved, or "
               "changed since its approval, does not run and nothing says so (seen live)",
)

# Codex's own settings the system reads (official config reference,
# learn.chatgpt.com/docs/config-file, read 2026-12-17; shapes seen live).
# The project's settings file: loaded only in a trusted project; its
# [sandbox_workspace_write] writable_roots replaces the user's list for that
# project (not merged; seen live) and applies only in workspace-write mode.
CODEX_PROJECT_CONFIG = ".codex/config.toml"
CODEX_SANDBOX_TABLE = "sandbox_workspace_write"
CODEX_WRITABLE_KEY = "writable_roots"
# The user's settings: $CODEX_HOME/config.toml, ~/.codex/config.toml by default.
CODEX_HOME_ENV = "CODEX_HOME"
CODEX_HOME_DEFAULT = ".codex"  # below the home folder
CODEX_USER_CONFIG = "config.toml"
# A hook's approval, as Codex keeps it in the user's settings:
# [hooks.state."<hooks.json absolute path>:<event in snake case>:<group>:<handler>"]
# trusted_hash = "sha256:..." (seen live; the hash itself is not documented)
CODEX_HOOK_STATE = ("hooks", "state")
CODEX_TRUST_FIELD = "trusted_hash"

# Codex hook protocol. Shell commands come as
# tool Bash (tool_input.command); file edits as tool apply_patch whose
# tool_input.command holds the patch (paths on its file lines; the patch
# grammar is in Codex's own repository, codex-rs/apply-patch/src/parser.rs).
CODEX_HOOKS = HookProtocol(
    registrations=(
        Registration("SessionStart", context_limit=True),  # one handler, one output
        Registration("UserPromptSubmit", context_limit=True),
        Registration("PreToolUse", "Bash"),
        Registration("PostToolUse", "Bash|apply_patch", context_limit=True),
        Registration("Stop"),
        Registration("PreCompact"),
        Registration("SessionEnd", timeout_key="session_end_hook_timeout_seconds"),
    ),
    input={
        "event": "hook_event_name", "session_id": "session_id", "cwd": "cwd", "source": "source",
        "prompt": "prompt", "tool_name": "tool_name", "tool_input": "tool_input", "tool_id": "tool_use_id",
        "stop_continuation": "stop_hook_active", "agent_id": "agent_id", "agent_type": "agent_type",
        "turn_id": "turn_id",
    },
    aliases={},
    opening_sources=("startup", "resume", "clear", "compact", "fork"),
    compact_source="compact",
    # a fork carries the parent's history (forked_from_id in its session log;
    # seen live 2026-12-17 with codex exec fork: the parent's opening is there)
    inherited_sources=("fork",),
    edit_tools={"apply_patch": ("command",)},  # the field holds a patch, not a path
    shell_tools={"Bash": "command"},
    artificial_prompts=(),
    # the desktop app forks the session after each turn to suggest the next
    # user message; its prompt begins "This is an app-generated request for a
    # suggested next user message…" (seen live 2026-12-17; no documented field).
    # Only the prompt's start counts: a user may write these words too.
    client_request_marks=("This is an app-generated request",),
    report_mark="",
    user_prompt_tags=(),
    # PreToolUse takes context too, but the engine gives none there; Stop's
    # reason is a continuation prompt, not context
    context_events=("SessionStart", "UserPromptSubmit", "PostToolUse"),
    answer={
        "specific": "hookSpecificOutput", "event": "hookEventName", "context": "additionalContext",
        "decision": "decision", "block": "block", "reason": "reason", "user_line": "systemMessage",
    },
    context_limit_field="additionalContextLimit",
)

CLIENTS: Mapping[str, ClientSpec] = {c.id: c for c in (CLAUDE_CODE, ANTIGRAVITY, CODEX)}

# client id -> hook protocol (the clients whose adapter exists)
HOOKS: Mapping[str, HookProtocol] = {CLAUDE_CODE.id: CLAUDE_CODE_HOOKS, ANTIGRAVITY.id: ANTIGRAVITY_HOOKS,
                                     CODEX.id: CODEX_HOOKS}

# Values that were not known beforehand; to be filled from official client
# documentation.
OPEN_POINTS: tuple[str, ...] = (
    "antigravity: the shell command's after-tool input was not captured live (the owner's deny rule refused "
    "every command); its sample is built from the live before-tool input and the documented fields",
    "codex: whether PostToolUse runs for a failed command; the session logs' format (only the hook input's "
    "transcript_path is documented, it may be null); the prefix of the app's own requests (suggested next "
    "message) is not a documented field and may change",
    "claude-code: the prompt form of a session-scoped scheduled task (cron, /loop) and of a message from "
    "another session was not captured live (a scheduled task does not fire in a headless run); such a "
    "prompt counts as the user's own",
)


def get(client_id: str) -> ClientSpec:
    """Client data by id (KeyError if unknown)."""
    return CLIENTS[client_id]


def fits(client: ClientSpec, text: str, *, chars_per_token: float | None = None) -> bool:
    """Whether ``text`` fits the client's output limit in the client's unit
    (tokens: the client's conservative ratio unless one is given)."""
    limit = client.output_limit
    size = measure(text, limit.unit, chars_per_token=chars_per_token or limit.chars_per_token)
    return size <= limit.value if limit.inclusive else size < limit.value

# --- installation data -----------------
# The entry file's sub-command the hooks call (``event``).
ENTRY_EVENT_WORD = "event"
# Every settings file of a client in the vault that may hold hook handlers:
# the installer looks there for another system's handlers on the events it
# uses and writes only into ``hook_registry_file``.
# Claude Code: project settings and local project settings (official
# settings page, code.claude.com/docs/en/settings, read 2026-12-09).
HOOK_SETTINGS_FILES: Mapping[str, tuple[str, ...]] = {
    "claude-code": (".claude/settings.json", ".claude/settings.local.json"),
    # Codex: the project's hooks.json and inline [hooks] in its config.toml
    # (official hook and config pages, read 2026-12-10)
    "codex": (".codex/hooks.json", ".codex/config.toml"),
    # Antigravity: the workspace file only (official hook page; the global
    # ~/.gemini file is the user's own settings, never read)
    "antigravity": (".agents/hooks.json",),
}

# Claude Code's permission modes (the hook input's ``permission_mode``, on the
# message event) in which no command asks for permission: the agent is told
# once per session, so the installation does not ask whether the system's
# commands may run on their own (owner's decision, 2026-12-20).
CLAUDE_CODE_NO_PROMPT_MODES: tuple[str, ...] = ("auto", "bypassPermissions")

# Environment variables that tell which client runs the installer (its
# agent's shell): a hook process of agy gets ANTIGRAVITY_CONVERSATION_ID
# (agy 1.5.28); Claude Code sets CLAUDECODE.
CLIENT_ENVIRONMENT: Mapping[str, tuple[str, ...]] = {
    "claude-code": ("CLAUDECODE",),
    "antigravity": ("ANTIGRAVITY_CONVERSATION_ID",),
}
