"""``settings``: change one adjustable setting.

    settings <key> <value> [--plan] [--human]

The value is read as JSON (``false``, ``8000``); a word that is not JSON is
taken as text (``frugal``). The setting's own scope picks the file: vault
settings in the local area (they travel with the vault), machine settings in
this computer's workspace. The result says the old and the new value;
``--plan`` says them as a preview (its own wording) and writes nothing. A damaged or newer settings file is
never replaced. Exit status: 0 done or planned, 4 busy, 5 refused. No
business logic here.
"""

from __future__ import annotations

import json
from typing import Any, BinaryIO, Optional

from engine import fsio, lang, paths, settings
from engine.commands import common
from engine.settings import Notice

NAME = "settings"
PLAN = "--plan"
HUMAN = "--human"
DONE = "done"
PLANNED = "planned"
EXIT_CODES = {DONE: 0, PLANNED: 0, "busy": 4, "error": 5}  # boundaries: number-ok


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _shown(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _refused(out: BinaryIO, notice: Notice, status: str = "error") -> int:
    return common.error(out, NAME, notice, EXIT_CODES[status])


def run(argv: list[str], *, vault: str, cwd: Optional[str], out: BinaryIO,
        workspace: Optional[paths.Workspace] = None) -> int:
    flags = [a for a in argv if a in (PLAN, HUMAN)]
    words = [a for a in argv if a not in (PLAN, HUMAN)]
    if len(words) != 2 or len(flags) != len(set(flags)):  # boundaries: number-ok
        return _refused(out, Notice("commands.settings_usage", {}))
    root = common.vault_root(vault, cwd)
    if root is None:
        return _refused(out, Notice("commands.no_vault", {"path": vault}))
    ws = workspace or paths.workspace_for(root)
    key, raw = words
    if key not in settings.SETTINGS:
        return _refused(out, Notice("commands.settings_unknown", {"key": key}))
    value = _value(raw)
    try:
        change = settings.plan_change(key, value, vault_settings_path=paths.vault_layout(root).vault_settings,
                                      machine_settings_path=ws.machine_settings)
    except settings.SettingsError as exc:
        notice = exc.notice
        if notice.key == "settings.invalid_value":  # the file's wording ("the default stays") does not fit here
            notice = Notice("commands.settings_invalid", {"key": key, "value": raw})
        return _refused(out, notice)
    scope = settings.SETTINGS[key].scope
    shown_path = paths.local_relpath(paths.VAULT_SETTINGS_FILE) if scope == settings.VAULT else change.path
    status = PLANNED if PLAN in flags else DONE
    if status == DONE:
        if scope == settings.VAULT:
            result = fsio.Gate(root, workspace=ws, caller=fsio.COMMAND).write(
                shown_path, change.content.decode("utf-8"))
            if not result.ok:
                busy = result.notice is not None and result.notice.key == "fsio.busy"
                return _refused(out, result.notice or Notice("commands.settings_failed", {"path": shown_path}),
                                "busy" if busy else "error")
        else:
            try:
                fsio.write_workspace_file(ws, change.path, change.content)
            except OSError:
                return _refused(out, Notice("commands.settings_failed", {"path": shown_path}))
    message_key = "settings.changed" if status == DONE else "settings.would_change"
    message = lang.message(message_key, key=key, old=_shown(change.old), new=_shown(change.new))
    notices = [common.render(n) for n in change.notices]
    if HUMAN in flags:
        head = [lang.message("commands.settings_plan")] if status == PLANNED else []
        out.write(("\n".join(head + [message] + [n["message"] for n in notices]) + "\n").encode("utf-8"))
        out.flush()
    else:
        common.emit(out, {"command": NAME, "status": status, "key": key, "old": change.old, "new": change.new,
                          "file": shown_path, "message_key": message_key, "message": message,
                          "notices": notices})
    return EXIT_CODES[status]
