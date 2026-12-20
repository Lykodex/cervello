"""``save``: the one-step save, and the shared runner of
the separate save commands (``record``, ``topic``, ``lesson add``).

::

    save --file <request file> [--preview]

The request (JSON object, see ``session.save``) comes only from a file the
agent wrote directly into the vault's input folder: no text on the command
line. The file is removed after a complete save (``done``) and after a
refusal because of a secret; after a partial or failed save, and always with
``--preview``, it stays, and running the same file again completes only the
missing steps. Other input files older than ``stale_inbox_days`` are noted
in one line.

Output: one JSON object, UTF-8: ``command``, ``status`` (``done``,
``partial``, ``conflict``, ``error``; ``preview`` with ``would_be``),
``paths`` (written), ``steps`` (each: ``step``, ``status``, ``paths``,
``repeated``, ``data``, ``notices``, ``secrets``, and ``message_key`` +
``message`` when it failed), ``message_key`` + ``message`` when the save is
not done, ``notices``, ``input_file`` (``removed``/``kept``). Exit status:
:data:`EXIT_CODES`. No business logic here.
"""

from __future__ import annotations

from typing import Any, BinaryIO, Optional

from engine import fsio, paths, session, settings
from engine.commands import common, request_file
from engine.settings import Notice

FILE_OPTION = "--file"
PREVIEW_OPTION = "--preview"
PREVIEW = "preview"
INPUT_REMOVED = "removed"
INPUT_KEPT = "kept"

# 1 and 2 are left to the interpreter (uncaught exception, its own usage
# errors), as for ``note``.
EXIT_CODES = {
    session.DONE: 0,
    session.CONFLICT: 4,  # boundaries: number-ok
    session.ERROR: 5,  # boundaries: number-ok
    session.PARTIAL: 6,  # boundaries: number-ok
}
_STEP_EXIT = {fsio.WRITTEN: 0, fsio.UNCHANGED: 0, fsio.CONFLICT: 4, fsio.ERROR: 5}  # boundaries: number-ok


def parse_file_args(argv: list[str]) -> Optional[tuple[str, bool]]:
    """(request file, preview) from ``--file <path> [--preview]``; None when malformed."""
    file, preview, index = None, False, 0
    while index < len(argv):
        token = argv[index]
        if token == PREVIEW_OPTION and not preview:
            preview, index = True, index + 1
        elif token == FILE_OPTION and file is None and index + 1 < len(argv):
            file, index = argv[index + 1], index + 2
        else:
            return None
    return (file, preview) if file else None


def _step_json(step: session.Step) -> dict[str, Any]:
    item: dict[str, Any] = {"step": step.name, "status": step.status, "paths": list(step.paths),
                            "repeated": step.repeated, "data": dict(step.data)}
    if step.notice is not None:
        rendered = common.render(step.notice)
        item["message_key"], item["message"] = rendered["key"], rendered["message"]
    item["notices"] = [common.render(n) for n in step.notices]
    item["secrets"] = [{"field": p.field, "line": p.line, "kind": p.kind, "action": p.action}
                       for p in step.secrets]
    return item


def _finish(out: BinaryIO, command: str, result: session.SaveResult, input_file: str,
            extra: tuple[Notice, ...] = ()) -> int:
    payload: dict[str, Any] = {"command": command}
    if result.preview:
        payload["status"], payload["would_be"] = PREVIEW, result.status
    else:
        payload["status"] = result.status
    payload["paths"] = list(result.paths)
    payload["steps"] = [_step_json(step) for step in result.steps]
    if result.notice is not None:
        rendered = common.render(result.notice)
        payload["message_key"], payload["message"] = rendered["key"], rendered["message"]
    payload["notices"] = [common.render(n) for n in result.notices + extra]
    payload["input_file"] = input_file
    common.emit(out, payload)
    return EXIT_CODES[result.status]


def usage_error(out: BinaryIO, command: str, usage: str) -> int:
    notice = Notice("commands.save_usage", {"usage": usage})
    return _finish(out, command, session.SaveResult(session.ERROR, notice=notice), INPUT_KEPT)


def _stale_notice(root: str, own: str) -> tuple[Notice, ...]:
    report = session.stale_inputs(root, exclude=(own,))
    if not report.count:
        return ()
    return (Notice("commands.inbox_stale", {"count": report.count, "days": settings.default("stale_inbox_days")}),)


def run_save(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO, command: str,
             parts: tuple[str, ...], usage: str, workspace: Optional[paths.Workspace] = None,
             wait_seconds: Optional[float] = None) -> int:
    """Run a save-shaped command: read the request file, call
    ``session.save`` with the parts this command accepts, remove or keep the
    file, print the result."""
    parsed = parse_file_args(argv)
    if parsed is None:
        return usage_error(out, command, usage)
    request_path, preview = parsed
    root = common.vault_root(vault, cwd)
    if root is None:
        notice = Notice("commands.no_vault", {"path": vault})
        return _finish(out, command, session.SaveResult(session.ERROR, notice=notice, preview=preview), INPUT_KEPT)
    gate = fsio.Gate(root, workspace=workspace, wait_seconds=wait_seconds)
    source = request_file.input_path(request_path, cwd)
    try:
        data, read_sha256 = request_file.load(root, source)
    except request_file.InputError as exc:  # nothing written, nothing removed
        return _finish(out, command, session.SaveResult(session.ERROR, notice=exc.notice, preview=preview),
                       INPUT_KEPT)
    rel = paths.to_vault_relpath(root, source)
    if not preview:
        session.prune_progress(gate.workspace, root)
    result = session.save(gate, data, cwd=cwd, preview=preview, parts=parts, command=command, source=rel)
    extra = _stale_notice(root, source)
    if result.key_refused or result.secret_refused:
        # The file holds a full session key or a secret: it goes too (owner
        # decision, 2026-12-09), also after a preview.
        removed, left = request_file.discard(gate, source, read_sha256,
                                             failed_key="commands.input_secret_not_removed")
        if removed:
            gone = "commands.input_key_removed" if result.key_refused else "commands.input_secret_removed"
            left += (Notice(gone, {"path": source}),)
            if not result.repeat_keyed:
                session.forget_progress(gate.workspace, result.identity)
        return _finish(out, command, result, INPUT_REMOVED if removed else INPUT_KEPT, left + extra)
    if result.ok and not preview:
        removed, left = request_file.discard(gate, source, read_sha256)
        if removed and not result.repeat_keyed:
            session.forget_progress(gate.workspace, result.identity)
        if removed:
            return _finish(out, command, result, INPUT_REMOVED, left + extra)
        extra = left + extra
    # The file stays in the vault: it keeps only the session key's prefix
    # (the progress record in the workspace keeps the key).
    if result.hide_key:
        extra = session.hide_key_in_input(gate, rel, result.hide_key) + extra
    return _finish(out, command, result, INPUT_KEPT, extra)


USAGE = "save --file <file> [--preview]"


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, wait_seconds: Optional[float] = None) -> int:
    return run_save(argv, vault=vault, cwd=cwd, out=out, command="save", parts=session.SAVE_PARTS,
                    usage=USAGE, workspace=workspace, wait_seconds=wait_seconds)
