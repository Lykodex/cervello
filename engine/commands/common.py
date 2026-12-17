"""Small helpers shared by the read-only commands (``find``, ``reindex``):
the vault argument, JSON output, notices. No business logic."""

from __future__ import annotations

import json
import os
from typing import Any, BinaryIO, Optional

from engine import lang
from engine.settings import Notice


def vault_root(vault: str, cwd: Optional[str]) -> Optional[str]:
    """Absolute vault folder (relative to the caller's working folder), or
    None when it does not exist or cannot be resolved."""
    if cwd:
        root = os.path.abspath(os.path.join(cwd, vault))
    elif os.path.isabs(vault):
        root = os.path.abspath(vault)
    else:
        return None
    return root if os.path.isdir(root) else None


def render(notice: Notice) -> dict[str, Any]:
    return {"key": notice.key, "message": lang.message(notice.key, **dict(notice.params))}


def emit(out: BinaryIO, payload: dict[str, Any]) -> None:
    out.write((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    out.flush()


def error(out: BinaryIO, command: str, notice: Notice, code: int) -> int:
    rendered = render(notice)
    emit(out, {"command": command, "status": "error", "message_key": rendered["key"],
               "message": rendered["message"], "notices": []})
    return code
