"""``python -m engine.setup``: the installer's command (see
:mod:`engine.setup.cli`).

Runs on old interpreters too (3.9 syntax; only modules that load there):
when this Python is older than the minimum it looks for a newer one
(:mod:`engine.setup.python`) and starts again on it; with none it stops with
a clear Italian error.
"""

from __future__ import annotations

import os
import sys

from engine import lang, naming, paths
from engine.setup import python as finder

HANDOFF = naming.env_var("SETUP_HANDOFF")
ERROR_EXIT = 5  # boundaries: number-ok (engine.setup.install.EXIT_CODES["error"])
RESTART = "import sys; sys.path.insert(0, {root!r}); from engine.setup.__main__ import main; sys.exit(main(sys.argv[1:]))"


def _say(key, **params):
    sys.stderr.write(lang.message(key, **params) + "\n")
    sys.stderr.flush()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not finder.new_enough(finder.running_version()):
        found_text = finder.version_text(finder.running_version())
        minimum = settings_minimum()
        if os.environ.get(HANDOFF) is None:
            found = finder.find(skip=(sys.executable,))
            if found is not None:
                path, version = found
                _say("setup.python_restart", found=found_text, path=path, version=finder.version_text(version))
                os.environ[HANDOFF] = path  # recorded as found, links not resolved
                code = RESTART.format(root=paths.package_root())
                try:
                    os.execv(path, [path, "-I", "-c", code] + args)
                except OSError:
                    pass
        _say("setup.python_too_old", found=found_text, minimum=minimum)
        return ERROR_EXIT
    found_path = os.environ.pop(HANDOFF, None)
    from engine.setup import cli
    return cli.main(args, interpreter=found_path or None)


def settings_minimum():
    from engine import settings
    return settings.default("python_minimum")


if __name__ == "__main__":
    sys.exit(main())
