"""The request file of a writing command.

A writing command takes its JSON request only from a file the agent wrote
directly into the vault's input folder. :func:`load` refuses any other place,
reads the file (UTF-8, mark tolerated) and returns the JSON object; nothing
is written. :func:`discard` removes it through the write gate after a
successful write, and after a refusal because of a secret (owner decision,
2026-12-09); otherwise the command keeps it. Part of the command layer
(reading the input is the commands' job).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from typing import Any, Optional

from engine import fsio, paths
from engine.settings import Notice


class InputError(Exception):
    """The input file cannot be used; ``notice`` says why."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


def input_path(path: str, cwd: Optional[str]) -> str:
    """Absolute path of a ``--file`` argument (relative to the caller's
    working folder, as a shell would). A relative path with no known working
    folder stays relative; :func:`load` refuses it."""
    if os.path.isabs(path):
        return os.path.abspath(path)
    return os.path.abspath(os.path.join(cwd, path)) if cwd else path


def load(vault: str, path: str) -> tuple[dict[str, Any], str]:
    """The JSON object of an input file and the SHA-256 of the bytes read
    (for :func:`discard`). :class:`InputError` when the file is
    not directly in the input folder (or is reached through a link), does not
    exist, is not UTF-8 JSON or is not an object. Writes nothing."""
    if (not os.path.isabs(path) or not paths.in_inbox(vault, path)
            or paths.link_in_path(vault, path) is not None):
        raise InputError(Notice("commands.input_outside", {"path": path}))
    try:
        regular = stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        raise InputError(Notice("commands.input_missing", {"path": path})) from None
    except OSError:
        regular = False
    if not regular:
        raise InputError(Notice("commands.input_unreadable", {"path": path}))
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
        text = fsio.decode(raw, path).text
    except FileNotFoundError:
        raise InputError(Notice("commands.input_missing", {"path": path})) from None
    except (OSError, fsio.Unreadable):
        raise InputError(Notice("commands.input_unreadable", {"path": path})) from None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise InputError(Notice("commands.input_unreadable", {"path": path})) from None
    if not isinstance(data, dict):
        raise InputError(Notice("commands.input_not_object", {"path": path}))
    return data, hashlib.sha256(raw).hexdigest()


def discard(gate: fsio.Gate, path: str, read_sha256: str, *,
            failed_key: str = "commands.input_discard_failed") -> tuple[bool, tuple[Notice, ...]]:
    """Remove a consumed input file through the gate (no link passed), unless
    its bytes changed since they were read (then it is a new request: kept).
    Returns (removed, notices): settled write records and, when the file
    stayed, why (``failed_key`` for a removal that did not work)."""
    result = gate.remove(path, expected_sha256=read_sha256)
    if result.status in (fsio.WRITTEN, fsio.UNCHANGED):
        return True, result.notices
    if result.status == fsio.CONFLICT and result.notice is not None and result.notice.key == "fsio.conflict_changed":
        return False, result.notices + (Notice("commands.input_changed", {"path": path}),)
    return False, result.notices + (Notice(failed_key, {"path": path}),)
