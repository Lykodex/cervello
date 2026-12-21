"""``note``: protected note reading and writing.

Sub-commands (names chosen by the author)::

    note read <path>
    note edit --file <request file> [--preview]
    note new  --file <request file> [--preview]
    note move --file <request file> [--preview]

``read`` takes only the note path. The writing sub-commands take their JSON
request only from a file in the vault's input folder: no text
on the command line. After a successful write (written or unchanged), and
after a refusal because the request carries a secret, the file is removed
through the write gate; otherwise, and always with ``--preview``, it stays.

Output: one JSON object on standard output, UTF-8. ``status`` is one of
``written``, ``unchanged``, ``conflict``, ``error`` (``ok`` for a read,
``preview`` for a preview, whose ``would_be`` holds one of the four). For a
conflict or an error ``message_key`` and the Italian ``message`` say what to
do. Exit status: :data:`EXIT_CODES`.

``move`` (``engine.notemove``) moves notes and fixes the links to them;
its result lists ``moves`` (``from``, ``to``, ``status``: moved, already,
planned) and ``links`` (``path``, ``count``), plus ``pointers`` when
project pointers of ``Regole.md`` followed a moved rule file. After a
write of a note, the note length limit may add a notice
(``engine.memory.notelimit``).
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from typing import Any, BinaryIO, Optional

from engine import fsio, lang, notemove, notes, paths
from engine.memory import notelimit, rules
from engine.commands import request_file
from engine.settings import Notice

READ, EDIT, NEW, MOVE = "read", notes.EDIT, notes.NEW, "move"
PREVIEW = "preview"
FILE_OPTION = "--file"
PREVIEW_OPTION = "--preview"

# Exit status per result. 1 and 2 are left to the interpreter (uncaught
# exception, its own usage errors), so they never look like an engine result.
EXIT_CODES = {
    notes.OK: 0,
    notes.WRITTEN: 0,
    notes.UNCHANGED: 3,  # boundaries: number-ok
    notes.CONFLICT: 4,  # boundaries: number-ok
    notes.ERROR: 5,  # boundaries: number-ok
}

INPUT_REMOVED = "removed"
INPUT_KEPT = "kept"


def _render(notice: Notice) -> dict[str, Any]:
    return {"key": notice.key, "message": lang.message(notice.key, **dict(notice.params))}


def _emit(out: BinaryIO, payload: dict[str, Any]) -> None:
    out.write((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    out.flush()


def _payload(command: str, outcome: notes.Outcome) -> dict[str, Any]:
    payload: dict[str, Any] = {"command": command}
    if outcome.preview:
        payload["status"] = PREVIEW
        payload["would_be"] = outcome.status
    else:
        payload["status"] = outcome.status
    payload["path"] = outcome.relpath
    payload["fingerprint"] = outcome.fingerprint
    if outcome.notice is not None:
        rendered = _render(outcome.notice)
        payload["message_key"] = rendered["key"]
        payload["message"] = rendered["message"]
    if outcome.text is not None:
        payload["text"] = outcome.text
        payload["line_ending"] = outcome.line_ending
        payload["bom"] = outcome.bom
    if outcome.repeated is not None:
        payload["repeated"] = dict(outcome.repeated)
    if outcome.secrets:
        payload["secrets"] = [{"field": p.field, "line": p.line, "kind": p.kind, "action": p.action}
                              for p in outcome.secrets]
    payload["notices"] = [_render(n) for n in outcome.notices]
    return payload


def _finish(out: BinaryIO, command: str, outcome: notes.Outcome, extra: Optional[dict[str, Any]] = None) -> int:
    payload = _payload(command, outcome)
    if extra:
        payload.update(extra)
    _emit(out, payload)
    return EXIT_CODES[outcome.status]


def usage_error(out: BinaryIO, command: str = "") -> int:
    """Print the usage error result; returns its exit status."""
    return _finish(out, command, notes.Outcome(notes.ERROR, notice=Notice("commands.note_usage", {})))


def _parse(argv: list[str]) -> Optional[tuple[str, Optional[str], Optional[str], bool]]:
    """(sub-command, note path, request file, preview) or None when malformed."""
    if not argv:
        return None
    command, rest = argv[0], argv[1:]
    if command == READ:
        return (READ, rest[0], None, False) if len(rest) == 1 and not rest[0].startswith("--") else None
    if command not in (EDIT, NEW, MOVE):
        return None
    file, preview, index = None, False, 0
    while index < len(rest):
        token = rest[index]
        if token == PREVIEW_OPTION and not preview:
            preview = True
            index += 1
        elif token == FILE_OPTION and file is None and index + 1 < len(rest):
            file = rest[index + 1]
            index += 2
        else:
            return None
    return (command, None, file, preview) if file else None


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    """Run ``note`` with ``argv`` (after the command name) on ``vault``.
    ``cwd`` is the caller's working folder (None: unknown, counts as outside
    the vault). Returns the exit status."""
    parsed = _parse(argv)
    command = argv[0] if argv and argv[0] in (READ, EDIT, NEW, MOVE) else ""
    if parsed is None:
        return usage_error(out, command)
    command, note_path, request_path, preview = parsed
    if cwd:
        root = os.path.abspath(os.path.join(cwd, vault))
    elif os.path.isabs(vault):
        root = os.path.abspath(vault)
    else:  # a relative vault and no working folder: nothing to resolve it against
        root = ""
    if not root or not os.path.isdir(root):
        missing = Notice("commands.no_vault", {"path": vault})
        return _finish(out, command, notes.Outcome(notes.ERROR, notice=missing))
    gate = fsio.Gate(root, workspace=workspace, wait_seconds=wait_seconds)
    if command == READ:
        return _finish(out, command, notes.read_note(gate, note_path))

    source = request_file.input_path(request_path, cwd)
    kept = {"input_file": INPUT_KEPT}
    if command == MOVE:
        return _move(out, gate, source, preview)
    try:
        data, read_sha256 = request_file.load(root, source)
        request = notes.parse_edit(data) if command == EDIT else notes.parse_new(data)
    except (request_file.InputError, notes.RequestError) as exc:
        return _finish(out, command, notes.Outcome(notes.ERROR, notice=exc.notice, preview=preview), kept)
    if command == EDIT:
        outcome = notes.edit_note(gate, request, cwd=cwd, preview=preview)
    else:
        outcome = notes.new_note(gate, request, cwd=cwd, preview=preview)
    if outcome.status == notes.WRITTEN and outcome.relpath and not preview:
        # a rule file edited by hand is written; the rule warnings go with it
        # (warn, do not refuse; notes cannot call memory.rules)
        outcome = replace(outcome, notices=outcome.notices + rules.edit_notices(gate, outcome.relpath)
                          + notelimit.after_write(gate, outcome.relpath))
    if preview:
        return _finish(out, command, outcome, kept)
    if outcome.ok:
        removed, left = request_file.discard(gate, source, read_sha256)
    elif any(place.action == notes.REFUSED for place in outcome.secrets):
        # Refused because of a secret: the request file holding it goes too
        # (owner decision, 2026-12-09); every other failure keeps it.
        removed, left = request_file.discard(gate, source, read_sha256,
                                             failed_key="commands.input_secret_not_removed")
        if removed:
            left += (Notice("commands.input_secret_removed", {"path": source}),)
    else:
        return _finish(out, command, outcome, kept)
    if left:
        outcome = replace(outcome, notices=outcome.notices + left)
    return _finish(out, command, outcome, {"input_file": INPUT_REMOVED} if removed else kept)


def _move(out: BinaryIO, gate: fsio.Gate, source: str, preview: bool) -> int:
    """``note move``: the input file rules of the other writing commands."""
    kept = {"input_file": INPUT_KEPT}
    try:
        data, read_sha256 = request_file.load(gate.root, source)
        request = notemove.parse_move(data)
    except request_file.InputError as exc:
        return _finish(out, MOVE, notes.Outcome(notes.ERROR, notice=exc.notice, preview=preview), kept)
    except notemove.MoveError as exc:
        return _finish(out, MOVE, notes.Outcome(notes.ERROR, notice=exc.notice, preview=preview), kept)
    moved = notemove.move_notes(gate, request, preview=preview)
    extra: dict[str, Any] = {
        "moves": [{"from": a, "to": b, "status": s} for a, b, s in moved.moves],
        "links": [{"path": p, "count": n} for p, n in moved.links],
    }
    notices = moved.notices
    if moved.done and not preview:
        pointers = rules.retarget_pointers(gate, moved.done)
        if pointers:
            extra["pointers"] = list(pointers)
        notices += notelimit.after_move(gate, moved.done)
    outcome = notes.Outcome(moved.status, notice=moved.notice, notices=notices, preview=preview)
    if preview or not moved.ok:
        return _finish(out, MOVE, outcome, dict(extra, **kept))
    removed, left = request_file.discard(gate, source, read_sha256)
    if left:
        outcome = replace(outcome, notices=outcome.notices + left)
    extra["input_file"] = INPUT_REMOVED if removed else INPUT_KEPT
    return _finish(out, MOVE, outcome, extra)
