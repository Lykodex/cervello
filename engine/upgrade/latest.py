"""The newest stable version from the official address, and its package.

Two network uses only: the version query and the package of an upgrade the
user asked for. The updater installs only a stable version of the release
list (withdrawn ones are skipped) or a local package the user names. Without
an answer from the official address the result is "unknown".
"""

from __future__ import annotations

import datetime
import os
from typing import Optional

from engine import fsio, paths, release, settings


class Unavailable(Exception):
    """The package could not be fetched."""


def check(vault: str, workspace: paths.Workspace, *, now: Optional[datetime.datetime] = None,
          fetch: Optional[release.Fetch] = None, url: Optional[str] = None) -> release.Query:
    """Ask now (the user asked) and keep the answer in the workspace (a
    failed attempt too, with the last known list)."""
    return release.check(vault, workspace, now=now or datetime.datetime.now(datetime.timezone.utc),
                         keep=lambda path, data: fsio.write_workspace_file(workspace, path, data),
                         fetch=fetch, url=url)


def download(version: str, workspace: paths.Workspace, *, fetch: Optional[release.Fetch] = None) -> str:
    """Fetch one version's package and its checksum file into the workspace;
    the path of the package. :class:`Unavailable` when it cannot be had.
    The package is verified afterwards like any other."""
    address = release.package_url(version)
    if address is None:
        raise Unavailable("no official address")
    timeout = float(settings.default("package_download_timeout_seconds"))
    get = fetch or release.fetch_url
    try:
        data = get(address, timeout)
        checksum = get(address + paths.CHECKSUM_SUFFIX, timeout)
    except release.NETWORK_ERRORS as exc:
        raise Unavailable(type(exc).__name__) from None
    if len(data) > int(settings.default("package_max_bytes")):
        raise Unavailable("package too large")
    target = os.path.join(paths.downloads_dir(workspace), paths.package_file_name(version))
    try:
        fsio.write_workspace_file(workspace, target, data)
        fsio.write_workspace_file(workspace, target + paths.CHECKSUM_SUFFIX, checksum)
    except OSError as exc:
        raise Unavailable(str(exc)) from None
    return target


def clear_downloads(workspace: paths.Workspace) -> None:
    try:
        fsio.remove_workspace_tree(workspace, paths.downloads_dir(workspace))
    except OSError:
        pass

