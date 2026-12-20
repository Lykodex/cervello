"""Sub-commands (layer 5): read the input, call the modules, print the result.
No business logic here.

:data:`COMMANDS` maps a sub-command name to ``run(argv, *, vault, cwd, out)``,
which returns the exit status. A command's module is imported only when the
command runs (``note`` does not load the search
index and its database module). The entry file passes the vault it
sits in; until then ``python -m engine.commands --vault <path> ...`` does.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Callable, Iterator

MODULES = {
    "note": "engine.commands.note",
    "find": "engine.commands.find",
    "reindex": "engine.commands.reindex",
    "save": "engine.commands.save",
    "record": "engine.commands.record",
    "topic": "engine.commands.topic",
    "lesson": "engine.commands.lesson",
    "digest": "engine.commands.digest",
    "archive": "engine.commands.archive",
    "upgrade": "engine.commands.upgrade",
    "resume": "engine.commands.resume",
    "revert": "engine.commands.revert",
    "health": "engine.commands.health",
    "settings": "engine.commands.settings",
}


class _Commands(Mapping):
    def __getitem__(self, name: str) -> Callable[..., int]:
        return importlib.import_module(MODULES[name]).run

    def __iter__(self) -> Iterator[str]:
        return iter(MODULES)

    def __len__(self) -> int:
        return len(MODULES)


COMMANDS: Mapping[str, Callable[..., int]] = _Commands()
