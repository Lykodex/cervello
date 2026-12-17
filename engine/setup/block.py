"""The managed instruction block (managed area).

The block lives in the shared instruction file at the vault root
(``clients.spec.SHARED_INSTRUCTION_FILE``), between two marks; what is
outside the marks belongs to the user and keeps its bytes. A client with an
instruction file of its own (Claude Code: ``CLAUDE.md``) follows this
three-state table:

=================================  =========================================
its own file                       what :func:`apply` does
=================================  =========================================
missing                            creates it with the one import line
present, imports the shared file   leaves it alone
present, does not import it        puts the same block there too
=================================  =========================================

The block's marks are HTML comments (the client strips them before the
model sees the file). The start mark carries the format version and the
fingerprint of the block's content as written: a refresh compares it with
the content now, so a block changed by hand is recognised and left alone
(``modified``); a difference in line endings only is not a change.

Writes go through ``fsio.Gate`` (lock, re-read, backup, the file's own line
endings and byte-order mark). Known limit: a file with mixed line endings is
written back with one kind (``fsio``), so "bytes outside the marks stay"
holds for files with one kind of line ending.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Optional

from engine import formats, fsio, mdfile, naming
from engine.clients import spec as clients
from engine.settings import Notice
from engine.setup import assets

# --- actions on one file --------------------------------------------------------
INSERTED = "inserted"  # no block yet: added at the end
REFRESHED = "refreshed"  # the block's content replaced
UNCHANGED = "unchanged"  # already the current block
CREATED = "created"  # the file did not exist
IMPORTS = "imports"  # the client's own file imports the shared one: left alone
REMOVED = "removed"  # removal took the block out
ABSENT = "absent"  # removal: no block (or no file)
MODIFIED = "modified"  # changed by hand: left alone (conflict)
AMBIGUOUS = "ambiguous"  # marks missing, repeated or out of order: left alone
UNCLOSED_CODE = "unclosed_code"  # the file ends inside a code block: an appended block would be code
FAILED = "failed"  # the write did not happen

PRINT_HEX = 16  # hex digits of the content fingerprint in the start mark  # boundaries: number-ok

_START = mdfile.MANAGED_START  # one definition of the marks (the index leaves the block out)
_END = mdfile.MANAGED_END


@dataclass(frozen=True)
class FileChange:
    path: str  # in-vault path
    action: str
    status: str = fsio.UNCHANGED  # fsio status of the write (UNCHANGED when nothing was written)
    notice: Optional[Notice] = None


@dataclass(frozen=True)
class Result:
    status: str  # written / unchanged / conflict / error / preview
    files: tuple[FileChange, ...] = ()
    notices: tuple[Notice, ...] = field(default_factory=tuple)

    def as_json(self) -> dict:
        return {"status": self.status,
                "files": [{"path": f.path, "action": f.action, "status": f.status} for f in self.files],
                "notices": [{"key": n.key, "params": dict(n.params)} for n in self.notices]}


# ===========================================================================
# text level (pure)
# ===========================================================================
def content_print(content: str) -> str:
    """Fingerprint of a block's content (line endings unified)."""
    return hashlib.sha256(fsio.normalize_text(content).encode("utf-8")).hexdigest()[:PRINT_HEX]


def render_content(template: Optional[str] = None) -> str:
    """The block's text without its marks (placeholders filled, no final
    line break)."""
    text = assets.block_template() if template is None else template
    return assets.render(text).strip("\n")


def start_mark(content: str) -> str:
    return (f"<!-- {naming.BLOCK_TAG}:inizio blocco formato={formats.INSTRUCTION_BLOCK.version} "
            f"impronta={content_print(content)} -->")


def end_mark() -> str:
    return f"<!-- {naming.BLOCK_TAG}:fine blocco -->"


def full_block(content: str) -> str:
    """Marks and content, no final line break."""
    return start_mark(content) + "\n" + content + "\n" + end_mark()


@dataclass(frozen=True)
class Found:
    """Where the block is in a text (``\\n`` line endings): character
    offsets of the start mark's first character and of the character after
    the end mark's line break (or the text's end)."""

    start: int
    end: int
    content: str
    recorded: Optional[str]  # fingerprint in the start mark (None: none written)


def _lines_with_offsets(text: str) -> list[tuple[int, str]]:
    out, at = [], 0
    for line in text.split("\n"):
        out.append((at, line))
        at += len(line) + 1
    return out


def find(text: str) -> tuple[Optional[Found], bool]:
    """(the block, ambiguous). Marks inside fenced code blocks do not count.
    Ambiguous: a start without an end, an end without a start, or more than
    one block."""
    starts: list[tuple[int, int, Optional[str]]] = []  # (line index, offset, recorded)
    ends: list[tuple[int, int]] = []
    lines = _lines_with_offsets(text)
    code, _open = mdfile.code_lines([line for _o, line in lines])
    for index, (offset, line) in enumerate(lines):
        if code[index]:
            continue
        match = _START.match(line)
        if match:
            starts.append((index, offset, match.group(2)))
        elif _END.match(line):
            ends.append((index, offset))
    if not starts and not ends:
        return None, False
    if len(starts) != 1 or len(ends) != 1 or ends[0][0] <= starts[0][0]:
        return None, True
    s_index, s_offset, recorded = starts[0]
    e_index, e_offset = ends[0]
    body = "\n".join(line for _o, line in lines[s_index + 1:e_index])
    end = e_offset + len(lines[e_index][1])
    if end < len(text):  # the end mark's line break belongs to the block
        end += 1
    return Found(s_offset, end, body, recorded), False


def _appended(text: str, block: str) -> str:
    if not text:
        return block + "\n"
    if text.endswith("\n"):  # one blank line before the block; removal takes it back
        return text + "\n" + block + "\n"
    return text + "\n\n" + block + "\n"


def plan_text(text: Optional[str], content: str, *, force: bool = False) -> tuple[str, Optional[str]]:
    """(action, new text) for the shared file (or a client's own file that
    gets the block). ``text`` None: the file does not exist. New text None:
    nothing to write."""
    block = full_block(content)
    if text is None:
        return CREATED, block + "\n"
    found, ambiguous = find(text)
    if ambiguous:
        return AMBIGUOUS, None
    if found is None:
        if mdfile.code_lines(text.split("\n"))[1]:
            return UNCLOSED_CODE, None  # appended after an unclosed fence it would be code: never added
        return INSERTED, _appended(text, block)
    current = fsio.normalize_text(found.content)
    if current == content and found.recorded == content_print(content):
        return UNCHANGED, None
    if not force and current != content and found.recorded != content_print(current):
        return MODIFIED, None  # the content is not what was written (no mark: never written by us)
    new = text[:found.start] + block + ("\n" if found.end < len(text) or text.endswith("\n") else "") \
        + text[found.end:]
    return REFRESHED, new


def removed_text(text: Optional[str], *, force: bool = False) -> tuple[str, Optional[str]]:
    """(action, new text) of a removal. The blank line the insertion put
    before a block at the end of the file goes with it."""
    if text is None:
        return ABSENT, None
    found, ambiguous = find(text)
    if ambiguous:
        return AMBIGUOUS, None
    if found is None:
        return ABSENT, None
    if not force and found.recorded != content_print(fsio.normalize_text(found.content)):
        return MODIFIED, None
    before, after = text[:found.start], text[found.end:]
    if not after and before.endswith("\n\n"):
        before = before[:-1]
    return REMOVED, before + after


def imports_shared(text: str, client: clients.ClientSpec) -> bool:
    """Does the client's own instruction file import the shared one? The
    import is ``@AGENTS.md`` (or ``@./AGENTS.md``) outside fenced code and
    outside inline code, on a line of its own or inside a sentence: the
    client imports it either way (official memory page: imports are parsed
    outside code spans and fenced blocks)."""
    if not client.import_line:
        return False
    target = client.import_line[1:]
    pattern = re.compile(r"(?<![\w@`])@(?:\./)?" + re.escape(target) + r"(?![\w./-])")
    lines = text.split("\n")
    code, _open = mdfile.code_lines(lines)
    for index, line in enumerate(lines):
        if code[index]:
            continue
        if pattern.search(re.sub(r"(`+).*?\1", "", line)):
            return True
    return False


# ===========================================================================
# vault level
# ===========================================================================
_CONFLICTS = (MODIFIED, AMBIGUOUS, UNCLOSED_CODE)
_NOTICES = {MODIFIED: "setup.block_modified", AMBIGUOUS: "setup.block_ambiguous",
            UNCLOSED_CODE: "setup.block_unclosed_code"}


def _read(gate: fsio.Gate, rel: str) -> tuple[Optional[str], Optional[str]]:
    """(text, fingerprint); (None, None) when the file does not exist.
    An unreadable file raises (``fsio.Unreadable``)."""
    try:
        found = gate.read(rel)
    except FileNotFoundError:
        return None, None
    return found.text, found.fingerprint


def _write(gate: fsio.Gate, rel: str, action: str, new: Optional[str], expected: Optional[str],
           preview: bool) -> FileChange:
    if action in _CONFLICTS:
        return FileChange(rel, action, fsio.CONFLICT, Notice(_NOTICES[action], {"path": rel}))
    if new is None or preview:
        return FileChange(rel, action)
    result = gate.write(rel, new, expected=expected) if expected else gate.create(rel, new)
    if result.status not in (fsio.WRITTEN, fsio.UNCHANGED):
        return FileChange(rel, FAILED, result.status,
                          result.notice or Notice("setup.block_write_failed", {"path": rel}))
    return FileChange(rel, action, result.status)


def _overall(changes: list[FileChange], preview: bool) -> str:
    if any(c.action == FAILED for c in changes):
        return fsio.ERROR
    if any(c.action in _CONFLICTS for c in changes):
        return fsio.CONFLICT
    if preview:
        return "preview"
    return fsio.WRITTEN if any(c.status == fsio.WRITTEN for c in changes) else fsio.UNCHANGED


def apply(vault: str, client: clients.ClientSpec = clients.CLAUDE_CODE, *, content: Optional[str] = None,
          force: bool = False, preview: bool = False, gate: Optional[fsio.Gate] = None) -> Result:
    """Insert or refresh the block in the shared file and follow the
    three-state table for the client's own file. ``force``: overwrite a
    block changed by hand (the user asked for it). ``preview``: nothing is
    written; the actions say what would happen."""
    gate = gate if gate is not None else fsio.Gate(vault)
    block = render_content() if content is None else content
    changes: list[FileChange] = []
    shared = clients.SHARED_INSTRUCTION_FILE
    text, print_ = _read(gate, shared)
    action, new = plan_text(text, block, force=force)
    changes.append(_write(gate, shared, action, new, print_, preview))
    own = client.own_instruction_file
    if own:
        text, print_ = _read(gate, own)
        if text is None:
            changes.append(_write(gate, own, CREATED, client.import_line + "\n", None, preview))
        elif imports_shared(text, client):
            # It imports the shared file: a block left there from before
            # (the import was added later) goes, or it would be read twice.
            action, new = removed_text(text, force=force)
            if action in (ABSENT,):
                changes.append(FileChange(own, IMPORTS))
            else:
                changes.append(_write(gate, own, action, new, print_, preview))
        else:
            action, new = plan_text(text, block, force=force)
            changes.append(_write(gate, own, action, new, print_, preview))
    notices = tuple(c.notice for c in changes if c.notice is not None)
    return Result(_overall(changes, preview), tuple(changes), notices)


def remove(vault: str, client: clients.ClientSpec = clients.CLAUDE_CODE, *, force: bool = False,
           preview: bool = False, gate: Optional[fsio.Gate] = None) -> Result:
    """Take the block out of the shared file and of the client's own file.
    Text outside the marks stays; the import line setup may have written in
    the client's own file stays too (it is one plain line of that file)."""
    gate = gate if gate is not None else fsio.Gate(vault)
    changes: list[FileChange] = []
    names = [clients.SHARED_INSTRUCTION_FILE] + ([client.own_instruction_file] if client.own_instruction_file else [])
    for rel in names:
        text, print_ = _read(gate, rel)
        action, new = removed_text(text, force=force)
        changes.append(_write(gate, rel, action, new, print_, preview))
    notices = tuple(c.notice for c in changes if c.notice is not None)
    return Result(_overall(changes, preview), tuple(changes), notices)
