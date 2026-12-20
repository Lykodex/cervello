"""The vault's entry file.

:func:`render` fills the ``CONFIG`` line of the package's entry source
(``entry/entry.py``) with the names, the oldest Python allowed, the routes of
stage two, each client's smallest valid hook answer and the Italian
messages, all taken from the engine (one definition each). The result holds
no machine path and is the same for every vault of a version.
"""

from __future__ import annotations

import json

from engine import formats, fsio, lang, naming, paths, settings
from engine.clients import spec

CONFIG_LINE = "CONFIG = None  # filled in by setup"
EXIT_ERROR = 5  # boundaries: number-ok (the installer's "error" exit status)

# Stage two: first word -> (module whose ``main`` runs, words put before the
# rest). Any other word is an engine command (``engine.commands``).
INSTALL_WORD = "install"
UNINSTALL_WORD = "uninstall"
HEALTH_WORD = "health"
ROUTES = {
    spec.ENTRY_EVENT_WORD: ("engine.clients.adapters.hook", ()),
    INSTALL_WORD: ("engine.setup.cli", ()),
    UNINSTALL_WORD: ("engine.setup.cli", ("--uninstall",)),
}
DEFAULT_ROUTE = "engine.commands.__main__"
RESUME_WORD = "resume"
REVERT_WORD = "revert"
# Commands that run with any new-enough Python when the registered one is
# gone: the report, the repair (install again), the removal, and the
# way out of a half operation (the installation refuses to run
# while one is half, so resume and revert must work first; they say which
# Python they use).
STAND_IN_WORDS = (RESUME_WORD, REVERT_WORD)
REPAIR_WORDS = (HEALTH_WORD, INSTALL_WORD, UNINSTALL_WORD) + STAND_IN_WORDS

MESSAGES = ("python_too_old", "interpreter_missing", "engine_missing", "engine_absent", "stand_in")


def config() -> dict:
    minimum = [int(p) for p in settings.default("python_minimum").split(".")]
    return {
        "system_dir": naming.SYSTEM_DIR,
        "engine_dir": paths.ENGINE_DIR,
        "active": paths.ACTIVE_MARKER,
        "machine_dir": naming.MACHINE_DIR,
        "vaults_dir": paths.VAULTS_DIR,
        "env_home": naming.ENV_HOME,
        "env_handoff": naming.env_var("ENTRY_HANDOFF"),
        "interpreter_file": paths.INTERPRETER_FILE,
        "format_field": formats.VERSION_FIELD,
        "interpreter_format": formats.INTERPRETER_RECORD.version,
        "pycache_dir": paths.PYCACHE_DIR,
        "digest_length": paths.DIGEST_LENGTH,
        "minimum": minimum,
        "entry_file": naming.ENTRY_FILE,
        "event_word": spec.ENTRY_EVENT_WORD,
        "routes": {word: [module, list(extra)] for word, (module, extra) in ROUTES.items()},
        "default_route": DEFAULT_ROUTE,
        "repair_words": list(REPAIR_WORDS),
        "stand_in_words": list(STAND_IN_WORDS),
        "minimal": {c.id: c.minimal_response for c in spec.CLIENTS.values() if c.minimal_response is not None},
        "messages": {key: lang.MESSAGE_LANGUAGE.messages["entry." + key] for key in MESSAGES},
        "exit_error": EXIT_ERROR,
    }


def source() -> str:
    return fsio.read_text(paths.entry_source()).text


def render(text: str | None = None) -> str:
    """The entry file's text for the vault root."""
    template = source() if text is None else text
    if template.count(CONFIG_LINE) != 1:
        raise ValueError("the entry source must hold the CONFIG line exactly once")
    filled = "CONFIG = " + json.dumps(config(), ensure_ascii=True, indent=1, sort_keys=True)
    return template.replace(CONFIG_LINE, filled)
