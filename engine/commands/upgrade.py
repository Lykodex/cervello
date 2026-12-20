"""``upgrade``, ``resume``, ``revert``: version operations.

    upgrade --check                          is there a newer stable version? (installs nothing)
    upgrade [--plan] [--package <zip> [--checksum <file>]]
    resume                                   finish a half operation
    revert [--plan]                          undo a half upgrade, or go back to the previous version

Without ``--package`` the newest stable version is fetched from the official
address (no answer from it: "unknown"). ``--human``: plain Italian
lines instead of JSON. ``--shortcut`` (alone; what the update shortcut
runs): plain lines written to the user; a half upgrade or revert is resumed
first, and when it stays half the user is told that the next double click
resumes it. Output: one JSON object
with ``status`` and the messages; exit status :data:`EXIT_CODES`. No
business logic here.
"""

from __future__ import annotations

import os
from typing import Any, BinaryIO, Optional

from engine import lang, naming, paths, release
from engine.commands import common
from engine.settings import Notice
from engine.upgrade import latest, plantext, transaction

NAME = "upgrade"
UNKNOWN = release.UNKNOWN
NEWER = release.NEWER
CURRENT = release.CURRENT

EXIT_CODES = {
    transaction.DONE: 0, transaction.SAME: 0, transaction.PLANNED: 0, transaction.NOTHING: 0,
    NEWER: 0, CURRENT: 0,
    UNKNOWN: 3,  # boundaries: number-ok
    transaction.BUSY: 4,  # boundaries: number-ok
    transaction.REFUSED: 5, transaction.ERROR: 5,  # boundaries: number-ok
    transaction.CONFLICT: 6, transaction.HALF: 6,  # boundaries: number-ok
}

HUMAN = "--human"
SHORTCUT = "--shortcut"
_FLAGS = {"--check", "--plan", HUMAN, SHORTCUT}
_VALUES = {"--package", "--checksum"}


def parse(argv: list[str], allowed: set[str]) -> Optional[dict[str, Any]]:
    options: dict[str, Any] = {}
    words = list(argv)
    while words:
        word = words.pop(0)
        if word not in allowed:
            return None
        if word in _VALUES:
            if not words:
                return None
            options[word] = words.pop(0)
        else:
            options[word] = True
    return options


def _fitted(key: str, **params: str) -> Notice:
    """A notice with only the fields its message uses."""
    fields = lang.message_fields(key)
    return Notice(key, {k: v for k, v in params.items() if k in fields})


def _payload(command: str, outcome: transaction.Outcome) -> dict[str, Any]:
    notice = outcome.notice or Notice("upgrade." + outcome.status, {})
    out: dict[str, Any] = {"command": command, "status": outcome.status, "from": outcome.source,
                           "to": outcome.target, "message_key": notice.key,
                           "message": lang.message(notice.key, **dict(notice.params)),
                           "notices": [common.render(n) for n in outcome.notices]}
    if outcome.plan is not None:
        out["plan"] = outcome.plan
    if outcome.details:
        out["details"] = dict(outcome.details)
    return out


def _emit(out: BinaryIO, payload: dict[str, Any], human: bool) -> None:
    if not human:
        common.emit(out, payload)
        return
    plan = payload.get("plan")
    lines = [payload["message"]] + (plantext.lines(payload.get("command", ""), plan) if plan else []) \
        + [n["message"] for n in payload.get("notices", [])]
    out.write(("\n".join(lines) + "\n").encode("utf-8"))
    out.flush()


def finish(out: BinaryIO, command: str, outcome: transaction.Outcome, human: bool, *,
           to_user: bool = False) -> int:
    if to_user and outcome.status == transaction.HALF:  # the user, not the model, reads it
        outcome = transaction.Outcome(outcome.status, outcome.source, outcome.target, Notice(
            "upgrade.shortcut_half", {"shortcut": paths.UPDATE_SHORTCUT, "entry": naming.ENTRY_FILE}),
            outcome.notices, outcome.plan, outcome.details)
    _emit(out, _payload(command, outcome), human)
    return EXIT_CODES.get(outcome.status, EXIT_CODES[transaction.ERROR])


def usage(out: BinaryIO, command: str) -> int:
    return common.error(out, command, Notice("upgrade.usage", {}), EXIT_CODES[transaction.ERROR])


def _check(out: BinaryIO, root: str, workspace: paths.Workspace, human: bool) -> int:
    found = latest.check(root, workspace)
    key = {NEWER: "upgrade.newer", CURRENT: "upgrade.current"}.get(found.status, "upgrade.unknown")
    notice = _fitted(key, installed=str(found.installed), latest=str(found.latest))
    notices = [Notice("upgrade.installed_withdrawn", {"version": str(found.installed)})] \
        if found.installed_withdrawn else []
    payload = {"command": NAME, "status": found.status, "installed": found.installed, "latest": found.latest,
               "message_key": key, "message": lang.message(key, **dict(notice.params)),
               "notices": [common.render(n) for n in notices]}
    _emit(out, payload, human)
    return EXIT_CODES[found.status]


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None, upgrader: Optional[transaction.Upgrader] = None) -> int:
    options = parse(argv, _FLAGS | _VALUES)
    if options is None or ("--checksum" in options and "--package" not in options) \
            or ("--check" in options and len(set(options) - {HUMAN}) > 1) \
            or (SHORTCUT in options and len(options) > 1):
        return usage(out, NAME)
    to_user = bool(options.get(SHORTCUT))
    human = bool(options.get(HUMAN)) or to_user
    root = common.vault_root(vault, cwd)
    if root is None:
        return common.error(out, NAME, Notice("commands.no_vault", {"path": vault}), EXIT_CODES[transaction.ERROR])
    workspace = workspace or paths.workspace_for(root)
    if options.get("--check"):
        return _check(out, root, workspace, human)
    upgrader = upgrader or transaction.Upgrader(root, workspace=workspace)
    if to_user:
        half = release.half_transaction(workspace)
        if half is not None and half.operation in (release.UPGRADE, release.REVERT):
            return finish(out, NAME, upgrader.resume(), human, to_user=True)
    archive = options.get("--package")
    checksum = options.get("--checksum")
    if archive is not None:
        archive = os.path.abspath(os.path.join(cwd or "", archive))
        checksum = os.path.abspath(os.path.join(cwd or "", checksum)) if checksum else None
    else:
        found = latest.check(root, workspace)
        if found.status != NEWER or found.latest is None:
            key = "upgrade.current" if found.status == CURRENT else "upgrade.unknown"
            status = transaction.SAME if found.status == CURRENT else UNKNOWN
            notice = _fitted(key, installed=str(found.installed), latest=str(found.latest))
            return finish(out, NAME, transaction.Outcome(status, found.installed, found.latest, notice), human,
                          to_user=to_user)
        try:
            archive = latest.download(found.latest, workspace)
        except latest.Unavailable:
            notice = Notice("upgrade.download_failed", {"version": found.latest})
            return finish(out, NAME, transaction.Outcome(UNKNOWN, found.installed, found.latest, notice), human,
                          to_user=to_user)
    outcome = upgrader.plan(archive, checksum) if options.get("--plan") else upgrader.apply(archive, checksum)
    return finish(out, NAME, outcome, human, to_user=to_user)
