"""Finding a Python for the installer.

The installer runs on the interpreter that started it when that one is new
enough. Otherwise it looks for one: the known installation places first, the
named commands on the search path next, the default command (the one that
may open the system's "install developer tools" window on a Mac) last. Each
candidate's version is measured by running it. The installer then starts
again on the one it found; with none it stops with a clear error.

This module and ``engine/setup/__main__.py`` run on old interpreters too
(3.9 syntax, no engine module that needs 3.11): they are the first thing an
old ``python3`` meets.
"""

from __future__ import annotations

import os
import subprocess
import sys

from engine import paths, settings

PROBE = "import sys; print('%d.%d.%d' % tuple(sys.version_info[:3]))"


def parse_version(text):
    """(major, minor[, micro]) from ``"3.11"`` or ``"3.12.4"``; None if not a version."""
    try:
        parts = tuple(int(p) for p in str(text).strip().split("."))
    except ValueError:
        return None
    return parts if len(parts) >= 2 else None


def minimum():
    return parse_version(settings.default("python_minimum"))


def running_version():
    return tuple(sys.version_info[:3])  # boundaries: number-ok (major, minor, micro)


def version_text(version):
    return ".".join(str(n) for n in version)


def new_enough(version):
    return version is not None and tuple(version[:2]) >= tuple(minimum()[:2])


def measure(path, timeout=None):
    """Version of the interpreter at ``path`` measured by running it; None
    when it does not run or says nothing usable."""
    seconds = settings.default("python_probe_seconds") if timeout is None else timeout
    try:
        done = subprocess.run([path, "-I", "-c", PROBE], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=seconds, check=False)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if done.returncode != 0:
        return None
    return parse_version(done.stdout.decode("utf-8", "replace"))


def _minors():
    low = minimum()[1]
    return range(settings.default("python_newest_minor"), low - 1, -1)


def _which(name, environ):
    found = []
    for folder in environ.get("PATH", "").split(os.pathsep):
        if not folder:
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            found.append(path)
    return found


def candidates(environ=None, platform=None):
    """Interpreter paths to try, in order (duplicates removed): known
    installation places, named commands on the search path, the default
    command last."""
    env = os.environ if environ is None else environ
    plat = paths.current_platform(platform)
    major = minimum()[0]
    out = []
    if plat == paths.MACOS:
        for minor in _minors():
            version = "%d.%d" % (major, minor)
            out.append("/Library/Frameworks/Python.framework/Versions/%s/bin/python%s" % (version, version))
            out.append("/opt/homebrew/bin/python%s" % version)
            out.append("/usr/local/bin/python%s" % version)
    elif plat == paths.WINDOWS:
        base = env.get("LOCALAPPDATA") or ""
        for minor in _minors():
            if base:
                out.append(os.path.join(base, "Programs", "Python", "Python%d%d" % (major, minor), "python.exe"))
    else:
        for minor in _minors():
            out.append("/usr/bin/python%d.%d" % (major, minor))
            out.append("/usr/local/bin/python%d.%d" % (major, minor))
    for minor in _minors():
        out.extend(_which("python%d.%d" % (major, minor), env))
    out.extend(_which("python%d" % major, env))  # the default command, last
    if plat == paths.MACOS:
        out.append("/usr/bin/python%d" % major)
    seen, unique = set(), []
    for path in out:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def find(environ=None, platform=None, probe=measure, skip=()):
    """(path, version) of the first candidate that exists and is new enough,
    or None. ``skip``: paths not to try (the running one)."""
    for path in candidates(environ, platform):
        if path in skip or not (os.path.isfile(path) and os.access(path, os.X_OK)):
            continue
        version = probe(path)
        if new_enough(version):
            return path, version
    return None
