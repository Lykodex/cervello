"""``python -m engine.commands --vault <vault> <command> ...``

The entry file's route for every engine command (it passes its own vault).
Output is the command's JSON.

While an install, upgrade or revert is half done (every indicator says "half") one notice is
added to the result of
the commands that do not speak of it themselves; their status and exit
code do not change (a command that needs the write lock still answers busy
while the upgrade holds it).

Role names an older version used (``renames``) are moved before any
command but the version operations runs, when nothing is half done; the
command's result then says so in one more notice. A busy lock leaves it to
a later run.
"""

from __future__ import annotations

import io
import json
import os
import sys
from typing import BinaryIO, Optional

from engine import fsio, lang, paths, release, renames
from engine.commands import COMMANDS, common, note
from engine.settings import Notice

# Commands that report the half operation themselves.
SPEAKS_OF_IT = frozenset({"upgrade", "resume", "revert", "health"})
# Commands before which role renames never run (they change versions).
VERSION_COMMANDS = frozenset({"upgrade", "resume", "revert"})


def rename_roles(vault: str, cwd: Optional[str]) -> Optional[Notice]:
    """Move the role names an older version used (nothing when an
    operation is half done or the lock is busy). The line that says what
    moved, or None."""
    root = common.vault_root(vault, cwd)
    if root is None or not renames.needed(root):
        return None
    workspace = paths.workspace_for(root)
    if release.half_transaction(workspace) is not None:
        return None
    try:
        return renames.apply(fsio.Gate(root, workspace=workspace)).notice()
    except (fsio.Busy, OSError):
        return None


def with_notice(data: bytes, notice: Notice) -> bytes:
    """``data`` with one more notice: JSON output gains an entry in
    ``notices``; any other output gains a line."""
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        notices = payload.get("notices")
        payload["notices"] = (notices if isinstance(notices, list) else []) + [common.render(notice)]
        return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    line = lang.message(notice.key, **dict(notice.params))
    return data + (b"" if not data or data.endswith(b"\n") else b"\n") + (line + "\n").encode("utf-8")


def with_half_notice(data: bytes, vault: str, cwd: Optional[str]) -> bytes:
    """``data`` with the half-operation notice added, or unchanged when
    nothing is half done. JSON output gains an entry in ``notices``; any
    other output gains a line."""
    root = common.vault_root(vault, cwd)
    half = release.half_transaction(paths.workspace_for(root)) if root is not None else None
    if half is None:
        return data
    return with_notice(data, release.half_notice(half))


def main(argv: list[str] | None = None, out: Optional[BinaryIO] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out = out if out is not None else sys.stdout.buffer
    if len(args) < 3 or args[0] != "--vault" or args[2] not in COMMANDS:  # boundaries: number-ok
        return note.usage_error(out)
    _option, vault, name, *rest = args
    try:
        cwd = os.getcwd()
    except OSError:  # the working folder was removed: unknown, counts as outside
        cwd = None
    renamed = rename_roles(vault, cwd) if name not in VERSION_COMMANDS else None
    if name in SPEAKS_OF_IT and renamed is None:
        return COMMANDS[name](rest, vault=vault, cwd=cwd, out=out)
    buffer = io.BytesIO()
    code = COMMANDS[name](rest, vault=vault, cwd=cwd, out=buffer)
    data = buffer.getvalue() if name in SPEAKS_OF_IT else with_half_notice(buffer.getvalue(), vault, cwd)
    out.write(with_notice(data, renamed) if renamed is not None else data)
    out.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
