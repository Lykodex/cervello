"""Context (layer 3; ``context``).

Everything the hooks give the model is built here and leaves through the
**output guard** (:func:`guard`):

* :func:`opening` -> two outputs: (1) identity and rules, (2) where we left
  off. Each carries its own header and session key line and stands alone.
* :func:`message` -> the session key line and the message context: the
  sections the automatic search finds, each inside a data frame, with the
  repetition guard and the ambiguous follow-up. A message that asks where
  the work was left gets :func:`where_were_we` instead.
* :func:`where_were_we` -> the second output's content on request.
* :func:`guard` -> the last check of any string for the model (reminders and
  warnings of the event engine too).

**Budget**: every output is counted whole (header,
warnings, content) in characters; the opening budget is the setting
``opening_budget`` capped at 9,500. An output that does not fit is built
again with its parts shortened at item boundaries in priority order; it is
never cut from the end. A shortened part says how much of it is shown and
which file holds the rest.

**Guard**: the built string is measured in the
client's own unit (``clients.spec``); above the client's limit the output is
built again with a smaller budget (``guard_rebuild_rounds`` times), then, as
a last resort, cut from the end at item boundaries. A visible line inside
the limit says so and names the files to open. Every rebuild and cut is
counted in the workspace (``paths.Workspace.guard_counter``) for the health
report, unless the call is a dry run.

**One computation**: the health report calls the same
functions with ``dry_run=True`` (nothing is written) and gets the same text.

**Speed**: the opening path reads the memory files directly and
never loads the search index; ``search`` and ``index`` are imported only on
the message path.

**Which card the opening shows** is one function, :func:`choose_card`.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from engine import formats, fsio, lang, mdfile, paths, records, session, settings
from engine.clients import spec as clients
from engine.lang import context_words, vault_words
from engine.memory import card as cards
from engine.memory import rules as rules_mod
from engine.memory import topics as topics_mod
from engine.settings import Notice

# --- output kinds (also the guard counter's keys) ---------------------------
IDENTITY = "identity"  # opening output 1
RESUME = "resume"  # opening output 2
MESSAGE = "message"  # message context
WHERE = "where"  # "where were we" path
OTHER = "other"  # any other string (reminders, warnings of the event engine)
KINDS = (IDENTITY, RESUME, MESSAGE, WHERE, OTHER)

# --- data frame -----------------------------------------
LINE_KEY_HEX = 16  # hex digits of a ledger line key  # boundaries: number-ok
FRAME_OPEN = "⟦"
FRAME_CLOSE = "⟧"
# Our frame characters and their look-alikes become plain brackets.
_FRAME_LOOKALIKES = ("⟦〚⟪【〖⦃⦗❲⁅〘〔", "⟧〛⟫】〗⦄⦘❳⁆〙〕")
_FRAME_TABLE = str.maketrans({**{ch: "[" for ch in _FRAME_LOOKALIKES[0]},
                              **{ch: "]" for ch in _FRAME_LOOKALIKES[1]}})
NEUTRAL_ANGLE = "‹"  # replaces "<" of a tag that looks like a client's frame tag
# Tag names that look like a client's own frame or role markers. Besides these,
# every tag name with "-", "_" or ":" counts (``system-reminder``,
# ``user-prompt-submit-hook``, ``command-name``...). Plain HTML stays.
FRAME_WORDS = frozenset({
    "system", "user", "assistant", "human", "ai", "tool", "tools", "function", "functions",
    "instruction", "instructions", "context", "prompt", "message", "messages", "invoke",
    "parameter", "result", "results", "document", "documents", "source", "admin", "developer",
})
# "<" and the characters that look like it (full width, small, CJK and math
# angle brackets), then a tag name (any letters, full-width included).
_TAG = re.compile(r"[<＜﹤〈⟨〈❮](?=[ \t]*[/／]?[ \t]*([^\W\d_][\w:.\-：＿－]*))")

_HEADING_TIME = "%Y-%m-%d %H:%M"
_COMMENT_LINE = re.compile(r"^[ \t]*<!--.*-->[ \t]*$")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
_HEADING_LINE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_HEADING_LEVEL = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]|$)")
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)  # an unclosed comment runs to the end
# A setext underline or a thematic break: a line of only "=", or of "-", "*" or "_".
_RULE_LINE = re.compile(r"^ {0,3}(?:=+|-+|(?:[-*_][ \t]*){3,})[ \t]*$")
_ATX_TITLE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_PATH_JOIN = ", "


# ===========================================================================
# the vault seen by the context
# ===========================================================================
@dataclass
class VaultContext:
    """One vault as the context reads it: root, workspace, effective
    settings and a read-only use of the write gate (reads take no lock).
    The search index is opened only when the message path needs it."""

    root: str
    workspace: paths.Workspace
    settings: settings.Loaded
    gate: fsio.Gate
    languages: Optional[Sequence[Any]] = None
    _index: Any = None

    @classmethod
    def open(cls, vault: str, *, workspace: Optional[paths.Workspace] = None,
             loaded: Optional[settings.Loaded] = None, languages: Optional[Sequence[Any]] = None,
             index: Any = None) -> "VaultContext":
        root = os.path.abspath(vault)
        ws = workspace if workspace is not None else paths.workspace_for(root)
        values = loaded if loaded is not None else settings.load_for(root, ws)
        gate = fsio.Gate(root, workspace=ws, caller=fsio.HOOK)
        return cls(root, ws, values, gate, languages, index)

    def index(self) -> Any:
        """The search index (``engine.index.Index``), opened on first use.
        Refreshing it is the event engine's job."""
        if self._index is None:
            from engine import index as index_mod  # message path only
            self._index = index_mod.Index(self.root, workspace=self.workspace, loaded=self.settings,
                                          languages=self.languages)
        return self._index

    def value(self, key: str) -> Any:
        return self.settings.values[key]


# ===========================================================================
# results
# ===========================================================================
@dataclass(frozen=True)
class GuardResult:
    """The guarded string and how it got there. ``size`` and ``limit`` are
    in ``unit`` (the client's). ``rebuilt``: rounds built again with a
    smaller budget; ``cut``: cut at item boundaries as the last resort."""

    text: str
    size: int
    limit: int
    unit: str
    rebuilt: int = 0
    cut: bool = False

    @property
    def fits(self) -> bool:
        return self.size <= self.limit

    @property
    def touched(self) -> bool:
        return bool(self.rebuilt or self.cut)


@dataclass(frozen=True)
class Shown:
    """How much of one file an output shows (health report, "which file, how much of it").
    ``what``: items, rules, lines or people
    (person cards; ``path`` is then their folder)."""

    path: str
    shown: int
    total: int
    what: str = "items"
    complete: bool = True


@dataclass(frozen=True)
class Output:
    """One string for the model. ``text`` is what goes out (empty: nothing
    to give); ``warnings``: the rendered warning lines it holds;
    ``guard``: the guard's record; ``shown``: how much of which file;
    ``ledger``: the message path's updated repetition ledger (save it with
    :func:`save_ledger`); ``new_content``: the message context holds
    sections the model has not seen in this session."""

    kind: str
    text: str
    guard: GuardResult
    warnings: tuple[str, ...] = ()
    shown: tuple[Shown, ...] = ()
    ledger: Optional["Ledger"] = None
    new_content: bool = False
    seen: tuple[tuple[str, str], ...] = ()  # (file, line key) of the file text really given


# ===========================================================================
# small helpers
# ===========================================================================
def _client(client: Any) -> clients.ClientSpec:
    return client if isinstance(client, clients.ClientSpec) else clients.get(client)


def measure(text: str, client: Any) -> int:
    """``text`` in the client's unit. Tokens (Codex, ratio not yet measured) are counted
    with the client's conservative characters-per-token ratio
    (``OutputLimit.chars_per_token``)."""
    limit = _client(client).output_limit
    return clients.measure(text, limit.unit, chars_per_token=limit.chars_per_token)


def _fits(size: int, client: clients.ClientSpec) -> bool:
    limit = client.output_limit
    return size <= limit.value if limit.inclusive else size < limit.value


def neutralize(text: str) -> str:
    """Vault text made unable to pose as a frame: our own frame characters
    and their look-alikes (``〚〛``, ``⟪⟫``, ``【】``...) become brackets, and
    the ``<`` (or a look-alike: ``＜``, ``﹤``, ``〈``, ``⟨``...) of any tag
    that looks like a client's frame or role tag (full-width letters read as
    plain ones) becomes ``‹``."""
    text = text.translate(_FRAME_TABLE)

    def repl(match: re.Match) -> str:
        name = unicodedata.normalize("NFKC", match.group(1)).lower()  # full-width letters too
        looks = any(ch in name for ch in "-_:") or name in FRAME_WORDS
        return NEUTRAL_ANGLE if looks else match.group(0)

    return _TAG.sub(repl, text)


def _now(now: Optional[datetime.datetime]) -> datetime.datetime:
    return cards.aware(now)


def _budget(vc: VaultContext) -> int:
    """The opening budget: the setting, never above 9,500."""
    return max(0, min(int(vc.value("opening_budget")), settings.OPENING_BUDGET_CAP))


def _mode(vc: VaultContext, mode: Optional[str]) -> str:
    return mode if mode is not None else vc.value("mode")


def _render(notice: Notice) -> str:
    return lang.message(notice.key, **dict(notice.params))


def _key_line(session_key: Optional[str]) -> str:
    if session_key:
        return lang.message("context.session_key", key=session_key)
    return lang.message("context.no_session_key")


def _read(vc: VaultContext, role: str) -> tuple[Optional[str], Optional[Notice]]:
    """Text of a memory file (None when missing) and a notice when it
    exists but cannot be read."""
    rel = paths.ROLES[role]
    try:
        return vc.gate.read(rel).text, None
    except FileNotFoundError:
        return None, None
    except (fsio.Unreadable, OSError, ValueError):
        return None, Notice("context.file_unreadable", {"path": rel})


# ===========================================================================
# items: the units a part is shortened by
# ===========================================================================
Item = tuple[str, str]  # (separator before it, text)


def items_of(text: str) -> list[Item]:
    """Split text into items: paragraphs, top-level list items (with their
    indented lines), headings, fenced code blocks (never split). The
    separator is ``"\\n\\n"`` where the source has a blank line before the
    item, else ``"\\n"``."""
    out: list[Item] = []
    current: list[str] = []
    blank_before = False
    fence: Optional[str] = None
    pending_blank = False

    def flush() -> None:
        nonlocal current
        if current:
            out.append(("\n\n" if blank_before else "\n", "\n".join(current)))
            current = []

    for line in text.split("\n"):
        if fence is not None:
            current.append(line)
            if line.strip().startswith(fence):
                fence = None
            continue
        if not line.strip():
            if current:
                flush()
                pending_blank = True
            elif out:
                pending_blank = True
            continue
        fence_match = _FENCE.match(line)
        starts = (not current or _LIST_ITEM.match(line) is not None or _HEADING_LINE.match(line) is not None
                  or _HEADING_LINE.match(current[0]) is not None)
        if fence_match and current and _LIST_ITEM.match(current[0]) is None:
            starts = True
        if starts:
            flush()
            blank_before = pending_blank
            pending_blank = False
        current.append(line)
        if fence_match:
            fence = fence_match.group(1)[0] * len(fence_match.group(1))
    flush()
    return out


def _join(items: Sequence[Item]) -> str:
    return "".join((sep if i else "") + text for i, (sep, text) in enumerate(items))


def _cost(items: Sequence[Item]) -> int:
    return len(_join(items))


def _without_comments(text: str) -> str:
    return "\n".join(line for line in text.split("\n") if not _COMMENT_LINE.match(line))


# ===========================================================================
# drafts: what the guard rebuilds and, as the last resort, cuts
# ===========================================================================
@dataclass
class Block:
    text: str
    sep: str = "\n"
    path: Optional[str] = None  # file whose content this is (for the guard line)
    protected: bool = False  # header and key line: never cut
    content: bool = True  # False: a part's label or note line (not the file's text)


@dataclass
class Draft:
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    shown: list[Shown] = field(default_factory=list)
    shortened: list[str] = field(default_factory=list)  # paths of shortened parts
    ledger: Optional["Ledger"] = None
    new_content: bool = False

    def text(self) -> str:
        return "".join((b.sep if i else "") + b.text for i, b in enumerate(self.blocks))


@dataclass
class _Part:
    """A rendered part of an output: label line, items, note line."""

    path: str
    blocks: list[Block]
    shown: Shown

    @property
    def size(self) -> int:
        return len("".join((b.sep if i else "") + b.text for i, b in enumerate(self.blocks)))

    @property
    def shortened(self) -> bool:
        return not self.shown.complete


def _markdown_level(text: str) -> int:
    """Heading level of an item (0: not a heading)."""
    match = _HEADING_LEVEL.match(text)
    return len(match.group(1)) if match and "\n" not in text else 0


def _item_level(text: str) -> int:
    """Heading level of an item; the topics' group lines ("In corso:") are
    headings of their topic lines."""
    if text in (lang.message("context.topics_running"), lang.message("context.topics_waiting")):
        return 1
    return _markdown_level(text)


def _part(label: str, path: str, items: Sequence[Item], budget: int, *,
          note: Callable[[int, int], str], what: str = "items",
          level: Callable[[str], int] = _item_level) -> Optional[_Part]:
    """The part whole when ``label`` + items fit ``budget``; else shortened
    at item boundaries with the "how much + path" note. None when not even
    the label and the note fit.

    Shortening (trial-round fix, 2026-12-09): headings are structure, not
    items. The items (paragraphs, list items with their sub-items, code
    blocks) are taken in file order; one that does not fit is skipped and a
    later, smaller one may still enter. An item brings its headings with it;
    a heading none of whose items enters is left out. The note counts items
    only: shown = items in the text, total = items in the file."""
    levels = [level(text) for _sep, text in items]
    total = sum(1 for lv in levels if not lv)
    content = _join(items)
    if len(label) + 1 + len(content) <= budget:
        blocks = [Block(label, "\n", path, content=False)] + \
                 [Block(t, s if i else "\n", path) for i, (s, t) in enumerate(items)]
        return _Part(path, blocks, Shown(path, total, total, what, True))
    note_room = len(note(total, total)) + 1
    room = budget - len(label) - note_room
    if room < 0:
        return None
    chains: list[tuple[int, ...]] = []
    stack: list[int] = []
    for index, lv in enumerate(levels):
        if lv:
            while stack and levels[stack[-1]] >= lv:
                stack.pop()
            chains.append(tuple(stack))
            stack.append(index)
        else:
            chains.append(tuple(stack))
    chosen: set[int] = set()
    used = 0
    for index, lv in enumerate(levels):
        if lv:
            continue
        needed = [h for h in chains[index] if h not in chosen] + [index]
        add = sum(len(items[i][1]) + len(items[i][0]) for i in needed)  # an upper bound of the joined size
        if used + add <= room:
            chosen.update(needed)
            used += add
    order = sorted(chosen)
    blocks = [Block(label, "\n", path, content=False)]
    for position, index in enumerate(order):
        sep, text = items[index]
        blocks.append(Block(text, sep if position else "\n", path))
    shown = sum(1 for i in order if not levels[i])
    blocks.append(Block(note(shown, total), "\n", path, content=False))
    return _Part(path, blocks, Shown(path, shown, total, what, False))


def _shortened_note(path: str) -> Callable[[int, int], str]:
    return lambda shown, total: lang.message("context.shortened", shown=shown, total=total, path=path)


# ===========================================================================
# warnings (a small fixed share per output)
# ===========================================================================
def warning_lines(notices: Iterable[Notice], *, max_lines: int, max_chars: int) -> list[str]:
    """Rendered warning lines within the share: at most ``max_lines`` lines
    and ``max_chars`` characters (newlines between lines counted). What does
    not fit becomes one line: how many more, and to look at the health
    report."""
    rendered: list[str] = []
    for notice in notices:
        line = neutralize(lang.message("context.warning_line", text=_render(notice)))
        if line not in rendered:
            rendered.append(line)
    lines: list[str] = []
    for index, line in enumerate(rendered):
        rest = len(rendered) - index - 1
        candidate = lines + [line]
        if rest:
            candidate = candidate + [lang.message("context.warnings_more", count=rest)]
        if len(candidate) <= max_lines and len("\n".join(candidate)) <= max_chars:
            lines.append(line)
            continue
        more = lang.message("context.warnings_more", count=len(rendered) - len(lines))
        if len(lines) + 1 <= max_lines and len("\n".join(lines + [more])) <= max_chars:
            lines.append(more)
        break
    return lines


def _warning_share(vc: VaultContext) -> tuple[int, int]:
    return vc.value("warning_max_lines"), vc.value("warning_max_chars")


def _assemble(header: list[Block], warning_notices: Sequence[Notice], vc: VaultContext,
              budget: int, layout: Callable[[int], list[_Part]]) -> Draft:
    """Header, warnings and parts within ``budget`` characters. The parts
    shortened by ``layout`` add their own warning; since that warning takes
    room, the layout runs again until the shortened set settles."""
    max_lines, max_chars = _warning_share(vc)
    shortened: list[str] = []
    parts: list[_Part] = []
    lines: list[str] = []
    while True:  # ends: each round adds a part to ``shortened``, and parts are few
        notices = list(warning_notices) + [Notice("context.warn_shortened", {"path": p}) for p in shortened]
        lines = warning_lines(notices, max_lines=max_lines, max_chars=max_chars)
        fixed = header + [Block(line, "\n", None, True) for line in lines]
        used = len("".join((b.sep if i else "") + b.text for i, b in enumerate(fixed)))
        parts = layout(budget - used)
        now_short = [p.path for p in parts if p.shortened]
        missing = [p for p in now_short if p not in shortened]
        if not missing:
            break
        shortened += missing
    blocks = header + [Block(line, "\n", None, True) for line in lines]
    for part in parts:
        part.blocks[0].sep = "\n\n"
        blocks += part.blocks
    return Draft(blocks, lines, [p.shown for p in parts], [p.path for p in parts if p.shortened])


# ===========================================================================
# the opening card (owner decision, 2026-12-09 14:38)
# ===========================================================================
def choose_card(doc: cards.Document, now: Optional[datetime.datetime] = None) -> Optional[cards.Card]:
    """The card the opening shows: the **uppermost dated card** of
    ``Sessioni.md`` (a new session's card goes on top; an updated card
    keeps its place). A future-dated card is never the one: when the top
    card is future-dated, the first card below it that is not. The one place
    where this choice is made."""
    return cards.top_card(doc, now)


def own_card(doc: cards.Document, session_key: Optional[str],
             chosen: Optional[cards.Card]) -> Optional[cards.Card]:
    """After compaction: this session's own card, when it is not already
    the chosen one (given once, never twice)."""
    if not session_key:
        return None
    try:
        prefix = session.prefix_of(session_key)
    except ValueError:
        return None
    mine = cards.card_for(doc, prefix)
    if mine is None or (chosen is not None and mine.start == chosen.start):
        return None
    return mine


# ===========================================================================
# the opening
# ===========================================================================
@dataclass
class _Memory:
    """The memory files the openings use, read once per call."""

    core: Optional[str] = None
    rules: Optional[rules_mod.RuleFile] = None
    cards: Optional[cards.Document] = None
    topics: Optional[topics_mod.TopicsFile] = None
    diary: Optional[str] = None
    lessons: int = 0
    people: list[str] = field(default_factory=list)  # person card lines
    knowledge: Optional[list[Item]] = None  # knowledge map lines
    receipt: Optional[records.Receipt] = None
    identity_notices: list[Notice] = field(default_factory=list)
    resume_notices: list[Notice] = field(default_factory=list)


# The early warning of a memory file (80 % of its cap) is not given at the
# opening (owner decision, 2026-12-17; 0.12.8): under its cap archiving moves
# nothing, so the user has nothing to do. It stays where the file is written
# and in the health report; the opening warns once the cap is passed, with
# the step to take.
_OPENING_SKIPS = frozenset({"card.file_near_cap", "card.file_near_cap_open"})


def _load_memory(vc: VaultContext, now: datetime.datetime, session_key: Optional[str],
                 *, identity: bool = True, resume: bool = True) -> _Memory:
    mem = _Memory()
    if identity:
        mem.core, problem = _read(vc, "core")
        if problem:
            mem.identity_notices.append(problem)
        elif mem.core is not None:
            cap = vc.value("core_cap")
            size = len(mem.core)
            # over the cap only: the early warning is not for the opening
            # (owner decision, 2026-12-17; 0.12.8): see _OPENING_SKIPS
            if size > cap:
                mem.identity_notices.append(Notice("context.core_over_cap",
                                                   {"path": paths.ROLES["core"], "size": size, "cap": cap}))
        text, problem = _read(vc, "rules")
        if problem:
            mem.identity_notices.append(problem)
        elif text is not None:
            mem.rules = rules_mod.parse(text)
            mem.identity_notices += _rules_size_notices(mem.rules)
    if resume:
        text, problem = _read(vc, "last_session")
        if problem:
            mem.resume_notices.append(problem)
        elif text is not None:
            mem.cards = cards.parse(text)
            open_prefixes = set(session.open_prefixes(vc.workspace, now))
            if session_key:
                try:
                    open_prefixes.add(session.prefix_of(session_key))
                except ValueError:
                    pass
            mem.resume_notices += [n for n in cards.warnings(mem.cards, open_prefixes, now)
                                   if n.key not in _OPENING_SKIPS]
        text, problem = _read(vc, "open_topics")
        if problem:
            mem.resume_notices.append(problem)
        elif text is not None:
            mem.topics = topics_mod.parse(text)
            if topics_mod.size_level(len(text)) == topics_mod.SIZE_OVER:
                mem.resume_notices.append(Notice("topics.over_cap", {"path": paths.ROLES["open_topics"],
                                                                     "size": len(text),
                                                                     "cap": vc.value("open_topics_cap")}))
        mem.diary, problem = _read(vc, "diary")
        if problem:
            mem.resume_notices.append(problem)
        try:
            mem.lessons = records.open_lesson_count(vc.gate)
        except (fsio.Unreadable, OSError, ValueError):
            mem.lessons = 0
        try:
            mem.people = person_cards(vc)
        except (fsio.Unreadable, OSError, ValueError):
            mem.people = []
        try:
            mem.knowledge = knowledge_map(vc)
        except (fsio.Unreadable, OSError, ValueError):
            mem.knowledge = None
        try:
            found = records.digest(vc.gate, limit=1)
            mem.receipt = found.receipts[0] if found.receipts and found.receipts[0].readable else None
        except (fsio.Unreadable, OSError, ValueError):
            mem.receipt = None
    return mem


def _rules_size_notices(rule_file: rules_mod.RuleFile) -> list[Notice]:
    """Hygiene of ``Regole.md`` at the opening: "shorten" above the cap;
    pinned rules above their share. No early warning at the opening (owner
    decision, 2026-12-17; 0.12.8)."""
    size = rules_mod.measure(rule_file)
    rel = paths.ROLES["rules"]
    out = []
    if size.level == rules_mod.SIZE_OVER:
        out.append(Notice("rules.over_cap", {"path": rel, "size": size.chars, "cap": size.cap}))
    if size.pinned_over:
        out.append(Notice("rules.pinned_over", {"path": rel, "size": size.pinned_chars, "limit": size.pinned_limit}))
    return out


def _identity_layout(vc: VaultContext, mem: _Memory) -> Callable[[int], list[_Part]]:
    """Identity first, rules second. Each has its cap as its
    share; the share a file leaves unused goes to the other; the identity's
    share never shrinks because of the rules."""
    core_rel, rules_rel = paths.ROLES["core"], paths.ROLES["rules"]
    core_text = (mem.core or "").strip("\n")
    rules_text = mem.rules.text.strip("\n") if mem.rules is not None else ""
    core_cap, rules_cap = vc.value("core_cap"), vc.value("rules_cap")
    core_label = lang.message("context.part_core", path=core_rel)
    rules_label = lang.message("context.part_rules", path=rules_rel)
    core_items = items_of(neutralize(core_text)) if core_text else []

    def layout(room: int) -> list[_Part]:
        parts: list[_Part] = []
        present = [x for x in (core_text, rules_text) if x]
        room -= len("\n\n") * len(present)
        if core_text:
            share = core_cap + max(0, rules_cap - len(rules_text))
            share += len(core_label) + 1  # the label is the part's, not the file's
            part = _part(core_label, core_rel, core_items, min(share, room), note=_shortened_note(core_rel))
            if part is not None:
                parts.append(part)
                room -= part.size
        if rules_text and mem.rules is not None:
            part = _rules_part(mem.rules, rules_label, rules_rel, room)
            if part is not None:
                parts.append(part)
        return parts

    return layout


def _rules_note(path: str, selection: rules_mod.Selection) -> str:
    return lang.message("context.rules_shortened", shown=selection.rules_shown, total=selection.rules_total,
                        pinned_shown=selection.pinned_shown, pinned_total=selection.pinned_total,
                        reasons=selection.reasons_dropped, path=path)


def _rules_part(rule_file: rules_mod.RuleFile, label: str, path: str, room: int) -> Optional[_Part]:
    """``Regole.md`` within ``room``: whole, or ``rules.select`` (pinned
    first and whole, then file order, reasons before items) with its note."""
    text = rule_file.text.strip("\n")
    hint = [Block(lang.message("context.rules_pointers"), "\n", path, content=False)] if rule_file.pointers else []
    hint_size = sum(len(b.text) + len(b.sep) for b in hint)
    if len(label) + 1 + len(text) + hint_size <= room:
        items = items_of(neutralize(text))
        blocks = [Block(label, "\n", path, content=False)] + \
                 [Block(t, s if i else "\n", path) for i, (s, t) in enumerate(items)] + hint
        total = len(rule_file.entries)
        return _Part(path, blocks, Shown(path, total, total, "rules", True))
    widest = rules_mod.Selection("", False, len(rule_file.entries), len(rule_file.entries),
                                 len(rule_file.entries), len(rule_file.entries), len(rule_file.entries))
    budget = room - len(label) - 1 - len(_rules_note(path, widest)) - 1 - hint_size
    if budget < 0:
        return None
    selection = rules_mod.select(rule_file, budget)
    while True:
        items = items_of(neutralize(selection.text.strip("\n")))
        if _cost(items) <= budget or budget <= 0:
            break
        budget -= _cost(items) - budget  # neutralising never lengthens; kept for safety
        selection = rules_mod.select(rule_file, max(0, budget))
    blocks = [Block(label, "\n", path, content=False)] + \
             [Block(t, s if i else "\n", path) for i, (s, t) in enumerate(items)]
    blocks.append(Block(_rules_note(path, selection), "\n", path, content=False))
    blocks += hint
    return _Part(path, blocks, Shown(path, selection.rules_shown, selection.rules_total, "rules", False))


def identity_is_empty(text: str) -> bool:
    """True while ``Core.md`` says nothing about the user: no property with
    a value, and apart from the starter note's own headings (ATX or setext),
    blank lines, rules and HTML comments no text. The one place where this
    is decided: the opening's "get to know the user" line follows it. A line saying the
    user would rather not answer is text, so the question is asked once."""
    text = text.lstrip("\ufeff")
    doc = mdfile.parse(text)
    if doc.front is not None and any(value for value in doc.front.fields.values()):
        return False  # a property with a value says something about the user
    template = {lang.fold(title) for title in context_words.CORE_TEMPLATE_HEADINGS}
    lines = _HTML_COMMENT.sub("", text[doc.body_start:]).split("\n")
    for index, line in enumerate(lines):
        if not line.strip() or _RULE_LINE.match(line):
            continue
        atx = _ATX_TITLE.match(line)
        if atx:
            title = atx.group(1) or ""
        elif index + 1 < len(lines) and _RULE_LINE.match(lines[index + 1]) and lines[index + 1].strip()[0] in "=-":
            title = line  # the text of a setext heading
        else:
            return False
        if title.strip() and lang.fold(title.strip()) not in template:
            return False  # a heading of the user's own says something too
    return True


def _identity_draft(vc: VaultContext, mem: _Memory, session_key: Optional[str],
                    warnings: Sequence[Notice], budget: int) -> Draft:
    header = [Block(lang.message("context.identity_title"), "\n", None, True),
              Block(_key_line(session_key), "\n", None, True)]
    if mem.core is not None and identity_is_empty(mem.core):
        # Not a warning: it must never fall into the warnings' "more" line.
        header.append(Block(lang.message("context.core_empty", path=paths.ROLES["core"]), "\n", None, True))
    return _assemble(header, list(warnings) + mem.identity_notices, vc, budget, _identity_layout(vc, mem))


def _topic_items(topic_file: topics_mod.TopicsFile, today: datetime.date) -> list[Item]:
    briefs = topics_mod.short_view(topic_file, today)
    items: list[Item] = []
    for state, title_key in ((topics_mod.ACTIVE, "context.topics_running"),
                             (topics_mod.WAITING, "context.topics_waiting")):
        mine = [b for b in briefs if b.state == state]
        if not mine:
            continue
        items.append(("\n", lang.message(title_key)))
        for brief in mine:
            if brief.next_step:
                line = lang.message("context.topic_step", title=brief.title, step=brief.next_step)
            else:
                line = lang.message("context.topic_no_step", title=brief.title)
            if brief.stale:
                line = lang.message("context.topic_stale", line=line)
            items.append(("\n", "- " + neutralize(line)))
    # Lines carried from archived cards are no topics: one count line, last,
    # so it never takes the place of a topic line when room runs short.
    count = len(topics_mod.carried(topic_file.text))
    if count:
        items.append(("\n", lang.message("context.topics_carried", count=count)))
    return items


def _newest_diary_entry(text: str, now: datetime.datetime) -> Optional[str]:
    """The newest dated entry of ``Diario.md``, not a future one."""
    doc = mdfile.parse(text)
    best = None
    for record in doc.records:
        if record.date is None or record.is_future(now):
            continue
        key = (record.date, record.time or datetime.time.min)
        if best is None or key > best[0]:
            best = (key, record)
    if best is None:
        return None
    record = best[1]
    return text[record.start:record.end].strip("\n")


def _card_items(card: cards.Card) -> list[Item]:
    return items_of(neutralize(_without_comments(card.text).strip("\n")))


# ===========================================================================
# person cards and knowledge map
# ===========================================================================
_AUTO_VISIBLE = (vault_words.VISIBILITY_PUBLIC, vault_words.VISIBILITY_INTERNAL)
_DATED_ITEM = re.compile(r"^[ \t]*[-*+][ \t]+(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})[ \t]*[:·—–-][ \t]*(?P<text>.+)$")
_MARKDOWN_NAMES = (".md", ".markdown")


def _folded_relpath(relpath: str) -> str:
    return unicodedata.normalize("NFC", relpath).casefold()


def _excluded_folders(vc: VaultContext) -> list[str]:
    """The user's excluded folders as folded in-vault paths (the index's
    reading; an entry naming nothing inside the vault names nothing here)."""
    out = []
    for entry in vc.value("excluded_folders"):
        text = entry.strip()
        if os.path.isabs(text):
            try:
                text = paths.to_vault_relpath(vc.root, text)
            except ValueError:
                continue
        parts = [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]
        if parts and ".." not in parts:
            out.append(_folded_relpath("/".join(parts)))
    return out


def file_open_to_opening(vc: VaultContext, relpath: str) -> bool:
    """May the opening read the vault file ``relpath``? The index's folder
    rules on every folder of the path (hidden, skip list, receipts and
    archive folders, the user's excluded folders, sensitive folders), a
    hidden file name, and no link on the way (a link is not followed here at
    all: when in doubt, leave it out). A consistency test holds this to the
    index's own rule."""
    parts = relpath.split("/")
    if parts[-1].startswith("."):
        return False
    skip = {lang.fold(name) for name in vc.value("index_skip_folders")}
    roles = {_folded_relpath(paths.ROLES["receipts_dir"]), _folded_relpath(paths.ROLES["archive_dir"])}
    excluded = _excluded_folders(vc)
    for depth, name in enumerate(parts[:-1]):
        key = _folded_relpath("/".join(parts[:depth + 1]))
        if name.startswith(".") or lang.fold(name) in skip or key in roles:
            return False
        if any(key == cut or key.startswith(cut + "/") for cut in excluded):
            return False
        if lang.is_sensitive_folder(name, vc.value("sensitive_folders_add"), vc.value("sensitive_folders_remove")):
            return False
    try:
        target = paths.from_vault_relpath(vc.root, relpath)
    except ValueError:
        return False
    return paths.link_in_path(vc.root, target) is None


def _readable_note(vc: VaultContext, relpath: str, st: Any = None) -> Optional[mdfile.Document]:
    """The note when the opening may show it: a local file (a cloud file
    not on this machine is never opened), public or internal, live. None
    otherwise (private notes say nothing)."""
    try:
        target = paths.from_vault_relpath(vc.root, relpath)
        st = st if st is not None else os.lstat(target)
    except (OSError, ValueError):
        return None
    if fsio.is_dataless(st):
        return None
    try:
        text = vc.gate.read(relpath).text
    except FileNotFoundError:
        return None
    stem = os.path.splitext(relpath.rsplit("/", 1)[-1])[0]
    doc = mdfile.parse(text, fallback_title=stem)
    visibility, _suspect = mdfile.classify_visibility(doc)
    if visibility not in _AUTO_VISIBLE:
        return None
    state, _conflict = mdfile.classify_state(doc, relpath, visibility)
    if state != vault_words.STATUS_LIVE:
        return None
    return doc


def _latest_declaration(doc: mdfile.Document) -> Optional[tuple[str, str]]:
    """(date, text) of the newest dated line under the declarations heading."""
    wanted = lang.fold(vault_words.PERSON_DECLARATIONS)
    inside, best = False, None
    fence = False
    for line in doc.text[doc.body_start:].split("\n"):
        if _FENCE.match(line):
            fence = not fence
            continue
        if fence:
            continue
        heading = mdfile.heading_text(line)
        if heading is not None:
            inside = lang.fold(heading.strip()) == wanted
            continue
        match = _DATED_ITEM.match(line) if inside else None
        if match:
            try:
                day = datetime.date(int(match["y"]), int(match["m"]), int(match["d"]))
            except ValueError:
                continue
            if best is None or day > best[0]:
                best = (day, match["text"].strip())
    return (best[0].isoformat(), best[1]) if best else None


def _person_line(doc: mdfile.Document, relpath: str, limit: int) -> str:
    aliases = [a for a in doc.aliases if a and a != doc.title]
    line = lang.message("context.person_line", name=doc.title, path=relpath)
    if aliases:
        line = lang.message("context.person_aliases", line=line, aliases=_PATH_JOIN.join(aliases))
    latest = _latest_declaration(doc)
    if latest:
        line = lang.message("context.person_latest", line=line, date=latest[0], text=latest[1])
    line = neutralize(" ".join(line.split()))
    if len(line) > limit:
        line = line[:max(0, limit - 1)].rstrip() + "…"
    return line


def person_cards(vc: VaultContext) -> list[str]:
    """Short cards of the person notes (at most five): the
    notes directly in the people folder that carry the person mark, newest
    change first. Only notes the opening may show (folder rules, no link,
    on this machine, public or internal, live); at most
    ``opening_people_scan_max`` files are read."""
    folder_rel = paths.ROLES["people_dir"]
    if not file_open_to_opening(vc, folder_rel + "/" + "x.md"):
        return []
    folder = paths.from_vault_relpath(vc.root, folder_rel)
    candidates = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith(".") or not name.lower().endswith(_MARKDOWN_NAMES) or mdfile.is_conflict_copy(name):
                    continue
                st = entry.stat(follow_symlinks=False)
                if not entry.is_file(follow_symlinks=False):
                    continue
                candidates.append((st.st_mtime_ns, unicodedata.normalize("NFC", name), st))
    except OSError:
        return []
    candidates.sort(key=lambda item: (-item[0], item[1]))
    lines: list[str] = []
    limit = vc.value("person_card_max_chars")
    # The window counts only notes the opening may show: private notes never
    # take a card's place, so their presence leaves no trace (audit 7).
    shown_notes = 0
    for _mtime, name, st in candidates[:vc.value("opening_people_read_max")]:
        if shown_notes >= vc.value("opening_people_scan_max"):
            break
        rel = folder_rel + "/" + name
        try:
            doc = _readable_note(vc, rel, st)
        except (fsio.Unreadable, OSError, ValueError):
            continue
        if doc is None:
            continue
        shown_notes += 1
        if not mdfile.is_person_note(doc):
            continue
        lines.append(_person_line(doc, rel, limit))
        if len(lines) >= vc.value("opening_people_max"):
            break
    return lines


def knowledge_map(vc: VaultContext) -> Optional[list[Item]]:
    """The knowledge map: the list lines of the knowledge index
    (``paths.ROLES["knowledge_index"]``, one line per knowledge note), in file order. None when
    the file is missing or the
    opening may not show it."""
    rel = paths.ROLES["knowledge_index"]
    if not file_open_to_opening(vc, rel):
        return None
    doc = _readable_note(vc, rel)
    if doc is None:
        return None
    folder = rel.rsplit("/", 1)[0]
    items: list[Item] = []
    fence = False
    for line in doc.text[doc.body_start:].split("\n"):
        if _FENCE.match(line):
            fence = not fence
            continue
        if fence or not _LIST_ITEM.match(line) or line.startswith((" ", "\t")):
            continue
        # A line whose link leads to a note the opening may not show (private,
        # in doubt, archived, sensitive or hidden folder, unreadable, missing)
        # is left out: the map never reveals such a note.
        if all(_link_open(vc, link, folder) for link in mdfile.parse(line).links):
            items.append(("\n", neutralize(line.rstrip())))
    return items or None


def _link_open(vc: VaultContext, link: Any, folder: str) -> bool:
    """May the opening show a line that links to ``link``? Web addresses
    yes; a vault link only when its target note exists and the opening may
    show it. Targets are tried as written from the vault root and from the
    index's folder, with ``.md`` added when there is no suffix; a link that
    reaches nothing counts as closed (it may name a note elsewhere)."""
    if link.kind == "url":
        return True
    target = link.target.strip().lstrip("/")
    if not target:
        return True  # a heading of the index itself
    names = [target] if target.lower().endswith(_MARKDOWN_NAMES) else [target + ".md", target]
    for base in ("", folder):
        for name in names:
            rel = f"{base}/{name}" if base else name
            try:
                rel = paths.normalize_relpath(rel)
                full = paths.from_vault_relpath(vc.root, rel)
            except ValueError:
                return False
            if not os.path.isfile(full):
                continue
            if not file_open_to_opening(vc, rel):
                return False
            try:
                return _readable_note(vc, rel) is not None
            except (fsio.Unreadable, OSError, ValueError):
                return False
    return False


def _framed(label: str, path: str, lines: Sequence[str], room: int, *, file_lines: bool,
            note: Optional[Callable[[int, int], str]] = None, what: str = "lines") -> Optional[_Part]:
    """A part whose lines come from vault notes, inside the data frame
    (vault text is data, not instructions). Whole lines in
    order while they fit ``room``; the note says how many when shortened.
    None when not one line fits."""
    where = neutralize(path)
    opening_line = FRAME_OPEN + lang.message("context.frame_open", path=where, where="") + FRAME_CLOSE
    closing_line = FRAME_OPEN + lang.message("context.frame_close", path=where) + FRAME_CLOSE
    total = len(lines)
    note_room = len(note(total, total)) + 1 if note is not None else 0
    used = len(label) + 1 + len(opening_line) + 1 + len(closing_line)
    chosen: list[str] = []
    for line in lines:
        if used + 1 + len(line) + note_room > room:
            break
        chosen.append(line)
        used += 1 + len(line)
    if not chosen:
        return None
    blocks = [Block(label, "\n", None, content=False), Block(opening_line, "\n", None, content=False)]
    blocks += [Block(line, "\n", path if file_lines else None, content=file_lines) for line in chosen]
    blocks.append(Block(closing_line, "\n", None, content=False))
    complete = len(chosen) == total
    if not complete and note is not None:
        blocks.append(Block(note(len(chosen), total), "\n", None, content=False))
    # The health report says how much of each part entered,
    # the person cards too: their ``Shown`` carries the folder even when the
    # lines are not one file's text.
    return _Part(path if file_lines else "", blocks, Shown(path, len(chosen), total, what, complete))


def _resume_layout(vc: VaultContext, mem: _Memory, now: datetime.datetime, session_key: Optional[str],
                   compacted: bool) -> Callable[[int], list[_Part]]:
    """Card, (own card after compaction), topics, diary: each its own share
    of the room; what a share leaves unused goes back to the shortened parts
    in priority order; then, if room is left, the open lesson count and the
    last receipt."""
    card_rel = paths.ROLES["last_session"]
    topics_rel = paths.ROLES["open_topics"]
    diary_rel = paths.ROLES["diary"]
    sources: list[tuple[str, str, list[Item], float]] = []  # label, path, items, share
    chosen = choose_card(mem.cards, now) if mem.cards is not None else None
    mine = own_card(mem.cards, session_key, chosen) if (compacted and mem.cards is not None) else None
    own_items = _card_items(mine) if mine is not None else []
    if chosen is not None:
        sources.append((lang.message("context.part_card", path=card_rel), card_rel, _card_items(chosen),
                        vc.value("resume_card_share")))
    topic_items = _topic_items(mem.topics, now.date()) if mem.topics is not None else []
    if topic_items:
        sources.append((lang.message("context.part_topics", path=topics_rel), topics_rel, topic_items,
                        vc.value("resume_topics_share")))
    entry = _newest_diary_entry(mem.diary, now) if mem.diary else None
    if entry:
        sources.append((lang.message("context.part_diary", path=diary_rel), diary_rel,
                        items_of(neutralize(entry)), vc.value("resume_diary_share")))
    lessons_line = lang.message("context.lessons_open", count=mem.lessons,
                                path=paths.ROLES["lesson_candidates"]) if mem.lessons else None
    receipt_line = None
    if mem.receipt is not None:
        when = mem.receipt.created.strftime(_HEADING_TIME) if mem.receipt.created else "?"
        receipt_line = neutralize(lang.message("context.last_receipt", when=when,
                                               label=mem.receipt.label or mem.receipt.path,
                                               path=mem.receipt.path))
    map_rel = paths.ROLES["knowledge_index"]

    def layout(room: int) -> list[_Part]:
        own: Optional[_Part] = None
        if mine is not None:  # after compaction: up to the card cap, inside this output's room
            label = lang.message("context.part_own_card", path=card_rel)
            note = _shortened_note(card_rel)
            cap = vc.value("card_cap") + len(label) + 1 + len(note(len(own_items), len(own_items))) + 1
            own = _part(label, card_rel, own_items, min(room - len("\n\n"), cap), note=note)
            if own is not None:
                room -= own.size + len("\n\n")
        room = max(0, room - len("\n\n") * len(sources))
        needs = [len(label) + 1 + _cost(items) for label, _p, items, _s in sources]
        alloc = [min(need, int(room * share)) for need, (_l, _p, _i, share) in zip(needs, sources)]
        spare = room - sum(alloc)
        for index, need in enumerate(needs):  # unused shares go to the shortened parts, in order
            give = min(max(0, need - alloc[index]), spare)
            alloc[index] += give
            spare -= give
        rendered = [_part(label, path, items, size, note=_shortened_note(path))
                    for (label, path, items, _share), size in zip(sources, alloc)]
        # room a shortened part could not use (whole items only) is offered again
        spare = room - sum(p.size for p in rendered if p is not None)
        for index, part in enumerate(rendered):
            if part is not None and part.shortened and spare > 0:
                label, path, items, _share = sources[index]
                better = _part(label, path, items, part.size + spare, note=_shortened_note(path))
                if better is not None and better.size >= part.size:
                    spare -= better.size - part.size
                    rendered[index] = better
        parts: list[_Part] = []
        for index, part in enumerate(rendered):
            if part is not None:
                parts.append(part)
            if index == 0 and chosen is not None and own is not None:
                parts.append(own)  # this session's card right after the chosen one
        if own is not None and own not in parts:
            parts.insert(0, own)
        # If room is left (in this order): open lesson count,
        # person cards (at most five), knowledge map, last receipt. Each is a
        # part of its own; a part enters only whole lines.
        gap = len("\n\n")

        def line_part(line: Optional[str]) -> None:
            nonlocal spare
            if line and gap + len(line) <= spare:
                parts.append(_Part("", [Block(line, "\n")], Shown("", 1, 1, "lines", True)))
                spare -= gap + len(line)

        line_part(lessons_line)
        if mem.people:
            part = _framed(lang.message("context.part_people", path=paths.ROLES["people_dir"]),
                           paths.ROLES["people_dir"], mem.people, spare - gap, file_lines=False, what="people")
            if part is not None:
                parts.append(part)
                spare -= gap + part.size
        if mem.knowledge:
            room_for_map = min(spare - gap, vc.value("opening_map_max_chars"))
            part = _framed(lang.message("context.part_knowledge", path=map_rel), map_rel,
                           [text for _sep, text in mem.knowledge], room_for_map, file_lines=True,
                           note=_shortened_note(map_rel))
            if part is not None:
                parts.append(part)
                spare -= gap + part.size
        line_part(receipt_line)
        return parts

    return layout


def _resume_draft(vc: VaultContext, mem: _Memory, now: datetime.datetime, session_key: Optional[str],
                  warnings: Sequence[Notice], budget: int, *, title: str, compacted: bool) -> Draft:
    header = [Block(lang.message(title, when=now.strftime(_HEADING_TIME)), "\n", None, True),
              Block(_key_line(session_key), "\n", None, True)]
    draft = _assemble(header, list(warnings) + mem.resume_notices, vc, budget,
                      _resume_layout(vc, mem, now, session_key, compacted))
    draft.shown = [s for s in draft.shown if s.path]  # the extras line is not a file
    draft.shortened = [p for p in draft.shortened if p]
    return draft


def opening(vc: VaultContext, *, client: Any, session_key: Optional[str],
            now: Optional[datetime.datetime] = None, mode: Optional[str] = None,
            warnings: Sequence[Notice] = (), resume_warnings: Sequence[Notice] = (),
            compacted: bool = False, dry_run: bool = False, part: Optional[int] = None) -> tuple[Output, Output]:
    """The two opening outputs: (identity and rules, where we
    left off). ``part`` (1 or 2): build only that output, the other one is
    empty and not counted (a client with one handler per output, Claude
    Code: each handler builds its own). ``warnings`` go to the first, ``resume_warnings`` to the
    second (the event engine's: hook errors, half upgrade, new version,
    index or sync trouble, save debt); the memory files' own warnings are
    added here. ``compacted``: the opening after a compaction; this
    session's own card is added to the second output unless it already is
    the chosen card. ``mode`` defaults to the setting (full, frugal,
    silent). Never searches (no "related note" before the user writes).
    ``dry_run``: nothing is written (health report, same computation)."""
    moment = _now(now)
    chosen_mode = _mode(vc, mode)
    target = None if dry_run else vc.workspace
    if chosen_mode == settings.MODE_SILENT:
        return (_empty(IDENTITY, client, target), _empty(RESUME, client, target))
    budget = _budget(vc)
    resume_budget = budget if chosen_mode == settings.MODE_FULL else min(
        budget, vc.value("frugal_second_output_budget"))
    if part not in (None, 1, 2):
        raise ValueError("opening part is 1, 2 or None")
    mem = _load_memory(vc, moment, session_key, identity=part != 2, resume=part != 1)
    if part == 2:
        first = _empty(IDENTITY, client, None)
    else:
        first = _finish(IDENTITY, lambda b: _identity_draft(vc, mem, session_key, warnings, b), budget, client,
                        target)
    if part == 1:
        second = _empty(RESUME, client, None)
    else:
        second = _finish(RESUME, lambda b: _resume_draft(vc, mem, moment, session_key, resume_warnings, b,
                                                         title="context.resume_title", compacted=compacted),
                         resume_budget, client, target)
    if not dry_run and session_key and part != 1:
        # The repetition ledger is written by the handler that does the
        # opening's work (handler 2, or the single handler): handler 1 writes
        # nothing (parallel handlers never write one shared file).
        # Handler 2 computes output 1 again, without writing, to know what it gave.
        given = first
        if part == 2:
            identity = _load_memory(vc, moment, session_key, resume=False)
            given = _finish(IDENTITY, lambda b: _identity_draft(vc, identity, session_key, warnings, b), budget,
                            client, None)
        record_opening(vc.workspace, session_key, (given, second))
    return first, second


def where_were_we(vc: VaultContext, *, client: Any, session_key: Optional[str],
                  now: Optional[datetime.datetime] = None, mode: Optional[str] = None,
                  dry_run: bool = False, ledger: Optional["Ledger"] = None) -> Output:
    """"Where were we": the second output's content
    (card, open topics, diary) with the key line, in one string within the
    second output's budget. Identity and rules are not repeated."""
    moment = _now(now)
    chosen_mode = _mode(vc, mode)
    target = None if dry_run else vc.workspace
    if chosen_mode == settings.MODE_SILENT:
        return _empty(WHERE, client, target, ledger)
    budget = _budget(vc)
    if chosen_mode != settings.MODE_FULL:
        budget = min(budget, vc.value("frugal_second_output_budget"))
    mem = _load_memory(vc, moment, session_key, identity=False)
    out = _finish(WHERE, lambda b: _resume_draft(vc, mem, moment, session_key, (), b,
                                                 title="context.where_title", compacted=False),
                  budget, client, target)
    return replace(out, ledger=ledger)


def is_where_question(text: str) -> bool:
    """Does the message ask where the work was left (any search language)?"""
    folded = lang.fold(text)
    return any(p.search(folded) for unit in lang.SEARCH_LANGUAGES for p in unit.where_left_patterns())


def where_topic(text: str) -> str:
    """What a "where were we" message says besides asking where: the folded
    message without the where-left phrases and the dates ("dove eravamo
    rimasti ieri?" -> nothing; "a che punto siamo con la migrazione?" ->
    "con la migrazione"). Empty when nothing is left but punctuation."""
    rest = lang.fold(text)
    for unit in lang.SEARCH_LANGUAGES:
        for pattern in unit.where_left_patterns() + unit.date_patterns():
            rest = pattern.sub(" ", rest)
    rest = " ".join(rest.split())
    return rest if any(ch.isalnum() for ch in rest) else ""


def dates_in(text: str) -> list[re.Match]:
    """Dates written in a message, in any search language."""
    folded = lang.fold(text)
    return [m for unit in lang.SEARCH_LANGUAGES for p in unit.date_patterns() for m in p.finditer(folded)]


# ===========================================================================
# the message context
# ===========================================================================
@dataclass(frozen=True)
class Ledger:
    """What the message context showed in one session (repetition guard)
    and the last topic's sources (ambiguous follow-up). ``shown``: section
    id (path and line) -> digest of the delivered text. ``topic``: when the
    last sections were given and their files' fingerprints. No message
    text is kept (the conversation is stored nowhere)."""

    key: str = ""
    shown: Mapping[str, str] = field(default_factory=dict)
    topic_at: Optional[str] = None
    topic: tuple[tuple[str, str], ...] = ()  # (path, file fingerprint)
    lines: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # opening: file -> line keys given

    def as_json(self) -> dict[str, Any]:
        return formats.stamp(formats.CONTEXT_LEDGER, {
            "key": self.key, "shown": dict(self.shown), "topic_at": self.topic_at,
            "topic": [list(pair) for pair in self.topic],
            "lines": {path: list(keys) for path, keys in self.lines.items()}})


def load_ledger(workspace: paths.Workspace, session_key: Optional[str]) -> Ledger:
    """This session's ledger; empty when missing, unreadable, of another
    format or another key (never raises)."""
    if not session_key:
        return Ledger()
    try:
        with open(workspace.context_ledger(session_key), "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return Ledger(session_key)
    if formats.check(formats.CONTEXT_LEDGER, data) != formats.OK or data.get("key") != session_key:
        return Ledger(session_key)
    shown = data.get("shown")
    topic = data.get("topic")
    if not isinstance(shown, dict) or not isinstance(topic, list):
        return Ledger(session_key)
    pairs = tuple((str(p[0]), str(p[1])) for p in topic if isinstance(p, list) and len(p) == 2)
    at = data.get("topic_at")
    raw_lines = data.get("lines", {})  # optional: ledgers written by older versions have none
    lines = {str(path): tuple(str(k) for k in keys) for path, keys in raw_lines.items()
             if isinstance(keys, list)} if isinstance(raw_lines, dict) else {}
    return Ledger(session_key, {str(k): str(v) for k, v in shown.items()},
                  at if isinstance(at, str) else None, pairs, lines)


def save_ledger(workspace: paths.Workspace, ledger: Ledger) -> bool:
    """Write the ledger to the workspace (atomic; no vault lock). False when
    it has no key or cannot be written (the next message may repeat a
    section; nothing is lost)."""
    if not ledger.key:
        return False
    data = (json.dumps(ledger.as_json(), ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    try:
        fsio.write_workspace_file(workspace, workspace.context_ledger(ledger.key), data)
    except (OSError, ValueError):
        return False
    return True


def reset_ledger(workspace: paths.Workspace, session_key: Optional[str]) -> None:
    """Forget what was shown: at compaction and at the session's close. Never raises."""
    if not session_key:
        return
    try:
        fsio.remove_workspace_file(workspace, workspace.context_ledger(session_key))
    except (OSError, ValueError):
        pass


def line_key(line: str) -> str:
    """The identity of one line of a memory file or note, the same for the
    opening and the search: the stripped, neutralised line, hashed (short:
    the ledger stays small)."""
    return _digest(neutralize(line.strip()))[:LINE_KEY_HEX]


def _covered(ledger: Ledger, hit: Any) -> bool:
    """Was every line of this search piece given by the opening (unchanged)?
    A piece with a line the opening left out (a trimmed rule, a dropped
    reason) or a changed line is given."""
    given = ledger.lines.get(hit.path)
    if not given:
        return False
    keys = set(given)
    lines = [line for line in hit.text.split("\n") if line.strip()]
    return bool(lines) and all(line_key(line) in keys for line in lines)


def record_opening(workspace: paths.Workspace, session_key: Optional[str], outputs: Iterable[Output]) -> bool:
    """Add the file lines the opening outputs really gave to the session's
    ledger (owner decision, 2026-12-09, trial round). False without a key or
    when it cannot be written."""
    if not session_key:
        return False
    ledger = load_ledger(workspace, session_key)
    lines = {path: list(keys) for path, keys in ledger.lines.items()}
    for out in outputs:
        for path, key in out.seen:
            bucket = lines.setdefault(path, [])
            if key not in bucket:
                bucket.append(key)
    return save_ledger(workspace, replace(ledger, lines={p: tuple(k) for p, k in lines.items()}))


def _section_id(path: str, line: int) -> str:
    return f"{path}\n{line}"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _frame(hit: Any) -> str:
    where = "".join(" › " + h for h in tuple(hit.parents) + ((hit.heading,) if hit.heading else ()))
    path = neutralize(hit.path)
    opening_line = FRAME_OPEN + lang.message("context.frame_open", path=path, where=neutralize(where)) + FRAME_CLOSE
    closing_line = FRAME_OPEN + lang.message("context.frame_close", path=path) + FRAME_CLOSE
    return opening_line + "\n" + neutralize(hit.text.strip("\n")) + "\n" + closing_line


def _file_fingerprint(vc: VaultContext, path: str) -> Optional[str]:
    try:
        return vc.gate.read(path).fingerprint
    except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
        return None


def _follow_up(vc: VaultContext, ledger: Ledger, now: datetime.datetime) -> list[str]:
    """Ambiguous follow-up: within ``ambiguous_followup_minutes``
    of the last message that was given sections, the sources then given that
    have not changed since (file fingerprint) are used again."""
    if not ledger.topic_at or not ledger.topic:
        return []
    try:
        then = datetime.datetime.fromisoformat(ledger.topic_at)
    except ValueError:
        return []
    gap = now - then
    if gap < datetime.timedelta(0) or gap > datetime.timedelta(minutes=vc.value("ambiguous_followup_minutes")):
        return []
    return [path for path, fp in ledger.topic if _file_fingerprint(vc, path) == fp]


def _message_draft(vc: VaultContext, text: str, session_key: Optional[str], now: datetime.datetime,
                   ledger: Ledger, chosen_mode: str, budget: int, found: Any = None,
                   guard_always: bool = False) -> Draft:
    """``found``: a search result already made (a "where were we" question
    about a topic, :func:`message`); otherwise ``text`` is searched.
    ``guard_always``: the client keeps everything given: the repetition guard is on whatever the setting."""
    from engine import search  # message path only

    blocks = [Block(_key_line(session_key), "\n", None, True)]
    draft = Draft(blocks, ledger=ledger)
    if chosen_mode != settings.MODE_FULL:
        return draft  # frugal: no message context, the key line only
    result = found if found is not None else search.auto_search(vc.index(), text)
    if result.status == search.TOO_SHORT:
        return draft
    if result.status == search.WEAK and result.notice is not None:
        draft.blocks.append(Block(_render(result.notice), "\n"))
        return draft
    if result.status != search.FOUND:
        reused = _follow_up(vc, ledger, now)
        if reused:
            draft.blocks.append(Block(neutralize(lang.message("context.followup", sources=_PATH_JOIN.join(reused))),
                                      "\n"))
            draft.ledger = replace(ledger, topic_at=now.isoformat())
        return draft
    guard_on = guard_always or vc.value("repetition_guard")
    shown = dict(ledger.shown)
    seen: list[str] = []
    given: list[str] = []  # sources the model has: framed now, or earlier and unchanged
    frames: list[tuple[str, Any]] = []
    for hit in result.hits:
        sid, digest = _section_id(hit.path, hit.line), _digest(hit.text)
        if guard_on and (shown.get(sid) == digest or _covered(ledger, hit)):
            label = hit.path + ("".join(" › " + h for h in (hit.heading,) if h))
            if label not in seen:
                seen.append(label)
            given.append(hit.path)
            continue
        frames.append((digest, hit))
    used = len(draft.text())
    left_out = 0
    for digest, hit in frames:
        block = Block(_frame(hit), "\n", hit.path)
        if used + 1 + len(block.text) <= budget:
            draft.blocks.append(block)
            used += 1 + len(block.text)
            shown[_section_id(hit.path, hit.line)] = digest
            given.append(hit.path)
            draft.new_content = True
        else:
            left_out += 1
    for key, values in (("context.already_shown", seen), ("context.more_sections", left_out)):
        if not values:
            continue
        line = neutralize(lang.message(key, sources=_PATH_JOIN.join(values))) if key == "context.already_shown" \
            else lang.message(key, count=values)
        if used + 1 + len(line) <= budget:
            draft.blocks.append(Block(line, "\n"))
            used += 1 + len(line)
    # the follow-up may name only what the model really has (not what the budget left out)
    topic = tuple((p, fp) for p in dict.fromkeys(given) if (fp := _file_fingerprint(vc, p)) is not None)
    draft.ledger = replace(ledger, shown=shown, topic_at=now.isoformat(), topic=topic)
    return draft


def message(vc: VaultContext, text: str, *, client: Any, session_key: Optional[str],
            now: Optional[datetime.datetime] = None, ledger: Optional[Ledger] = None,
            mode: Optional[str] = None, dry_run: bool = False) -> Output:
    """Context for one user message: the session key
    line, then the sections the automatic search finds (data frame, source
    path; at most ``message_budget`` characters). Too short a message is not
    searched. Sections shown in this session and unchanged are not shown
    again (setting ``repetition_guard``): one line names them. An ambiguous
    follow-up reuses the last sources. A "where were we" message gets
    :func:`where_were_we`. ``ledger``: from :func:`load_ledger`; the updated
    one is ``Output.ledger`` (the caller saves it). Silent mode: nothing."""
    moment = _now(now)
    chosen_mode = _mode(vc, mode)
    target = None if dry_run else vc.workspace
    current = ledger if ledger is not None else Ledger(session_key or "")
    if chosen_mode == settings.MODE_SILENT:
        return _empty(MESSAGE, client, target, current)
    budget = vc.value("message_budget")
    spec = _client(client)
    always = spec.repetition_always
    if is_where_question(text):
        # "Where were we with X?": when X finds sections, the message context
        # answers it (the opening already gave where we left off); otherwise,
        # and for the plain question, the second output's content.
        topic = where_topic(text)
        found = None
        if topic and chosen_mode == settings.MODE_FULL:
            from engine import search  # message path only
            result = search.auto_search(vc.index(), topic)
            found = result if result.status == search.FOUND else None
        if found is None:
            return where_were_we(vc, client=client, session_key=session_key, now=moment, mode=chosen_mode,
                                 dry_run=dry_run, ledger=current)
        out = _finish(MESSAGE, lambda b: _message_draft(vc, topic, session_key, moment, current, chosen_mode, b,
                                                        found=found, guard_always=always), budget, client, target)
    else:
        out = _finish(MESSAGE, lambda b: _message_draft(vc, text, session_key, moment, current, chosen_mode, b,
                                                        guard_always=always), budget, client, target)
    if spec.message_only_new and not out.new_content:
        # what is given stays in the history, so a
        # message context without new sections (the key line, "already
        # shown", a weak match, a follow-up) is not given at all
        return replace(out, text="", shown=(), seen=())
    return out


# ===========================================================================
# the output guard
# ===========================================================================
def _guard_line(paths_: Sequence[str]) -> str:
    clean = [neutralize(p) for p in dict.fromkeys(p for p in paths_ if p)]
    if clean:
        return lang.message("context.guard_cut", paths=_PATH_JOIN.join(clean))
    return lang.message("context.guard_cut_plain")


def _finish(kind: str, build: Callable[[int], Draft], budget: int, client: Any,
            workspace: Optional[paths.Workspace]) -> Output:
    """Build, measure in the client's unit, build again with a smaller
    budget while it does not fit, cut at item boundaries as the last resort,
    then the final :func:`guard`."""
    spec = _client(client)
    limit = spec.output_limit.value
    draft = build(budget)
    text = draft.text()
    size = measure(text, spec)
    rounds = 0
    # Rebuild rounds. Until a draft fits, the next budget
    # is proportional to the measured units (the guard line included), so a
    # text of two units per character is not shrunk twice over; once one
    # fits, the rounds left search between the fitting and the failing budget
    # and keep the largest that fits.
    fitting: Optional[tuple[Draft, str, int]] = None
    low, high = 0, budget
    last_budget, last_size = budget, size
    while rounds < settings.default("guard_rebuild_rounds"):
        if (fitting is None and _fits(size, spec)) or (fitting is not None and high - low <= 1):
            break
        rounds += 1
        line = _guard_line(draft.shortened or [b.path for b in draft.blocks if b.path])
        if fitting is None:
            room = limit - measure(line, spec) - 1
            current = min(high - 1, int(last_budget * room / max(last_size, 1)))
        else:
            current = (low + high) // 2
        current = max(0, current)
        candidate = build(current)
        line = _guard_line(candidate.shortened or [b.path for b in candidate.blocks if b.path])
        candidate_text = candidate.text() + "\n" + line
        candidate_size = measure(candidate_text, spec)
        if _fits(candidate_size, spec):
            fitting, low = (candidate, candidate_text, candidate_size), current
        else:
            high, last_budget, last_size = current, current, candidate_size
            draft, text, size = candidate, candidate_text, candidate_size
        if current == 0:
            break
    if fitting is not None:
        draft, text, size = fitting
    cut = False
    if rounds and not _fits(size, spec):
        cut = True
        removed: list[str] = []
        blocks = list(draft.blocks)
        while True:
            candidates = [i for i, b in enumerate(blocks) if not b.protected]
            line = _guard_line(draft.shortened + removed)
            text = "".join((b.sep if i else "") + b.text for i, b in enumerate(blocks)) + "\n" + line
            if _fits(measure(text, spec), spec) or not candidates:
                break
            gone = blocks.pop(candidates[-1])
            if gone.path:
                removed.append(gone.path)
        draft.blocks = blocks
    result = guard(text, spec, workspace=workspace, kind=kind, rebuilt=rounds, cut=cut)
    seen = tuple(dict.fromkeys((b.path, line_key(line)) for b in draft.blocks if b.path and b.content
                               for line in b.text.split("\n") if line.strip()))
    if result.text != text:  # the plain guard cut it further: keep only lines still there
        kept = {line_key(line) for line in result.text.split("\n")}
        seen = tuple(pair for pair in seen if pair[1] in kept)
    return Output(kind, result.text, result, tuple(draft.warnings), tuple(draft.shown), draft.ledger,
                  draft.new_content, seen)


def _empty(kind: str, client: Any, workspace: Optional[paths.Workspace],
           ledger: Optional[Ledger] = None) -> Output:
    result = guard("", client, workspace=workspace, kind=kind)
    return Output(kind, result.text, result, ledger=ledger)


def guard(text: str, client: Any, *, workspace: Optional[paths.Workspace] = None, kind: str = OTHER,
          rebuilt: int = 0, cut: bool = False) -> GuardResult:
    """The last check of every string for the model.
    Measured in the client's unit against the client's limit. A string the
    caller could not build smaller is cut here from the end at item
    boundaries (paragraphs, list items, headings), and a visible line
    inside the limit says so. ``rebuilt``/``cut``: what the caller already
    did. Any rebuild or cut is counted in ``workspace`` (none: not counted)."""
    spec = _client(client)
    size = measure(text, spec)
    if not _fits(size, spec):
        cut = True
        items = items_of(text)
        line = lang.message("context.guard_cut_plain")
        while True:
            text = _join(items) + ("\n" if items else "") + line
            size = measure(text, spec)
            if _fits(size, spec) or not items:
                break
            items.pop()
        if not _fits(size, spec):  # not even the line fits: the empty string does
            text, size = "", 0
    result = GuardResult(text, size, spec.output_limit.value, spec.output_limit.unit, rebuilt, cut)
    if workspace is not None and result.touched:
        _count(workspace, kind, result)
    return result


# --- guard counter ------------------------------------
def guard_counts(workspace: paths.Workspace) -> dict[str, Any]:
    """The counter as the health report reads it: ``rebuilt``, ``cut``,
    ``kinds`` (per output kind), ``last`` (UTC time of the last event).
    Zeroes when missing or unreadable."""
    counts = read_guard_counts(workspace)
    return counts if counts is not None else _no_guard_counts()


def _no_guard_counts() -> dict[str, Any]:
    return {"rebuilt": 0, "cut": 0, "kinds": {}, "last": None}


def read_guard_counts(workspace: paths.Workspace) -> Optional[dict[str, Any]]:
    """As :func:`guard_counts`, but None when the counter exists and cannot
    be read (the health report says "unknown" then, not zero)."""
    empty = _no_guard_counts()
    try:
        with open(workspace.guard_counter, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return empty
    except (OSError, ValueError):
        return None
    if formats.check(formats.GUARD_COUNTER, data) != formats.OK:
        return None
    out = dict(empty)
    for key in ("rebuilt", "cut"):
        value = data.get(key)
        out[key] = value if isinstance(value, int) and not isinstance(value, bool) else 0
    kinds = data.get("kinds")
    out["kinds"] = kinds if isinstance(kinds, dict) else {}
    out["last"] = data.get("last") if isinstance(data.get("last"), str) else None
    return out


def _count(workspace: paths.Workspace, kind: str, result: GuardResult) -> None:
    """Add one event to the counter. Best effort: two hooks at the same
    instant may lose one count (known limit); a failure never stops the
    output."""
    counts = guard_counts(workspace)
    kinds = {k: dict(v) for k, v in counts["kinds"].items() if isinstance(v, dict)}
    mine = kinds.setdefault(kind, {"rebuilt": 0, "cut": 0})
    if result.rebuilt:
        counts["rebuilt"] += 1
        mine["rebuilt"] = int(mine.get("rebuilt", 0)) + 1
    if result.cut:
        counts["cut"] += 1
        mine["cut"] = int(mine.get("cut", 0)) + 1
    document = formats.stamp(formats.GUARD_COUNTER, {
        "rebuilt": counts["rebuilt"], "cut": counts["cut"], "kinds": kinds,
        "last": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
    try:
        fsio.write_workspace_file(workspace, workspace.guard_counter,
                                  (json.dumps(document, sort_keys=True) + "\n").encode("utf-8"))
    except (OSError, ValueError):
        pass
