"""Versions, the release list, the version query and the transaction log
(layer 1; imports only layer 0).

Read side of the upgrade. It lives
below the event engine and the health report so both can ask the two
questions every indicator needs:

* :func:`half_transaction` -- is an install, upgrade or revert half done?
  (every indicator says "half").
* :func:`installed_withdrawn` -- is the installed version withdrawn?
  (the health report says so).

Nothing here writes: the builders return bytes and the upgrade writes them
through ``fsio`` (layer 1 calls no other layer 1 module). The version query
(:func:`query`) is the only network use besides a requested upgrade: only the
official address (the public repository), nothing about the vault, the user
or the computer sent, never on the opening's path (the opening starts it in
the background at most once a day and reads the kept answer at a later
opening). A network or format error, or no address, is "unknown", never
"up to date".
"""

from __future__ import annotations

import datetime
import http.client
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from engine import formats, naming, paths, settings
from engine.lang import upgrade_words
from engine.settings import Notice

# --- versions ----------------------------------------------------------------
# Semantic version, with numbered release candidates before a release: 1.0.0-rc.1 < 1.0.0.
_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.([1-9]\d*))?$")


def parse_version(text: Any) -> Optional[tuple[int, int, int, float]]:
    """(major, minor, patch, candidate) or None. A release sorts after its
    candidates (candidate = infinity)."""
    if not isinstance(text, str):
        return None
    match = _VERSION.match(text)
    if match is None:
        return None
    major, minor, patch, rc = match.groups()
    return int(major), int(minor), int(patch), (float(rc) if rc else float("inf"))


def is_version(text: Any) -> bool:
    return parse_version(text) is not None


def version_key(text: str) -> tuple[int, int, int, float]:
    """Sort key of a version. ValueError when it is not one."""
    key = parse_version(text)
    if key is None:
        raise ValueError(f"not a version: {text!r}")
    return key


def is_candidate(text: str) -> bool:
    key = parse_version(text)
    return key is not None and key[-1] != float("inf")


# --- the installed engine (managed area) -------------------------------------------
def active_version(vault: str) -> Optional[str]:
    """The version the active marker names (one line), or None when there is
    no marker or it does not hold a version."""
    try:
        with open(paths.vault_layout(vault).active_marker, "rb") as handle:
            data = handle.read(256)  # boundaries: number-ok (a version line is short)
    except OSError:
        return None
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    return text if is_version(text) else None


def engine_versions(vault: str) -> list[str]:
    """Version folders in the managed engine folder, oldest first."""
    try:
        with os.scandir(paths.vault_layout(vault).engine_dir) as entries:
            found = [e.name for e in entries if is_version(e.name) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    return sorted(found, key=version_key)


def folder_version(folder: str) -> Optional[str]:
    """The version a package or version folder says it is (its version file)."""
    try:
        with open(os.path.join(folder, paths.VERSION_FILE), "rb") as handle:
            text = handle.read(256).decode("utf-8").strip()  # boundaries: number-ok
    except (OSError, UnicodeDecodeError):
        return None
    return text if is_version(text) else None


# --- transaction log (workspace) ------------
# Field names are shared with the installer and read by the health report.
OPERATION = "operation"
FROM = "from"
TO = "to"
STEP = "step"
STARTED = "started"

INSTALL = "install"
UPGRADE = "upgrade"
REVERT = "revert"

UNKNOWN = "unknown"  # an unreadable log: still "half"


@dataclass(frozen=True)
class Transaction:
    """A half-done operation as the log says it. ``data``: the whole document
    (the upgrade keeps its own fields there)."""

    operation: str
    source: Optional[str]
    target: Optional[str]
    step: str
    started: Optional[str]
    readable: bool = True
    data: Mapping[str, Any] = field(default_factory=dict)


def read_transaction(workspace: paths.Workspace) -> Optional[Transaction]:
    """The transaction log, or None when there is none (nothing is half
    done). A log that cannot be read or understood is still a half
    operation (``readable`` False, operation and step ``unknown``)."""
    path = workspace.transaction_log
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        return Transaction(UNKNOWN, None, None, UNKNOWN, None, readable=False)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Transaction(UNKNOWN, None, None, UNKNOWN, None, readable=False)
    if not isinstance(data, dict) or formats.check(formats.TRANSACTION_LOG, data) not in (formats.OK, formats.MISSING):
        return Transaction(UNKNOWN, None, None, UNKNOWN, None, readable=False,
                           data=data if isinstance(data, dict) else {})

    def text(key: str) -> Optional[str]:
        value = data.get(key)
        return value if isinstance(value, str) else None

    return Transaction(text(OPERATION) or UNKNOWN, text(FROM), text(TO), text(STEP) or UNKNOWN,
                       text(STARTED), readable=True, data=data)


def half_transaction(workspace: paths.Workspace) -> Optional[Transaction]:
    """**Read API for the health report and the opening**: the half-done operation, or None. Any
    log on disk means "half";
    a finished operation removes it."""
    return read_transaction(workspace)


def half_notice(half: Transaction) -> Notice:
    """The line every indicator shows for a half operation, with the
    way out that fits its kind: an installation is finished by running the
    installation again, an upgrade or revert by resume or revert. The
    operation is named in Italian."""
    if half.operation == INSTALL:
        return Notice("events.install_half", {"entry": naming.ENTRY_FILE})
    return Notice("events.upgrade_half", {"operation": upgrade_words.operation_label(half.operation)})


def transaction_bytes(document: Mapping[str, Any]) -> bytes:
    """The log's bytes, version field first (the upgrade writes them)."""
    return _json_bytes(formats.stamp(formats.TRANSACTION_LOG, document))


# --- release list -----------------------------------------------
STABLE = "stable"
WITHDRAWN = "withdrawn"
RELEASE_STATES = (STABLE, WITHDRAWN)
RELEASES_KEY = "releases"
VERSION_KEY = "version"
STATE_KEY = "status"


def parse_release_list(data: bytes) -> dict[str, str]:
    """``{version: stable|withdrawn}`` from the release list file.
    ValueError for a document that is not a release list (an entry with an
    unknown state or a bad version is an error too: the list is ours)."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("release list is not JSON") from exc
    if formats.check(formats.RELEASE_LIST, doc) not in (formats.OK, formats.NEWER):
        raise ValueError("not a release list")
    return _entries(doc.get(RELEASES_KEY))


def _entries(entries: Any) -> dict[str, str]:
    if not isinstance(entries, list):
        raise ValueError("release list has no entries")
    out: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("release list entry is not an object")
        version, state = entry.get(VERSION_KEY), entry.get(STATE_KEY)
        if not is_version(version) or state not in RELEASE_STATES:
            raise ValueError("release list entry is not valid")
        out[version] = state
    return out


def release_list_bytes(releases: Mapping[str, str]) -> bytes:
    """A release list document (oldest first)."""
    return _json_bytes(formats.stamp(formats.RELEASE_LIST, {RELEASES_KEY: _listed(releases)}))


def _listed(releases: Mapping[str, str]) -> list[dict[str, str]]:
    return [{VERSION_KEY: v, STATE_KEY: s} for v, s in sorted(releases.items(), key=lambda i: version_key(i[0]))]


def latest_stable(releases: Mapping[str, str]) -> Optional[str]:
    """Newest stable version that is not a candidate (withdrawn ones are
    skipped; the updater never installs them)."""
    stable = [v for v, s in releases.items() if s == STABLE and not is_candidate(v)]
    return max(stable, key=version_key) if stable else None


# --- version query ----------------------------------------------------
NEWER = "newer"
CURRENT = "current"


TAG_PREFIX = "v"  # a release's tag on the public repository: v<version>

# Environment switch: set (not "0"), the system makes no network request at
# all (the test run sets it; nothing reaches the official address).
OFFLINE_SWITCH = naming.env_var("OFFLINE")


def network_allowed(environ: Optional[Mapping[str, str]] = None) -> bool:
    """False when the offline switch is set in ``environ`` (default: this process)."""
    value = (os.environ if environ is None else environ).get(OFFLINE_SWITCH, "")
    return value.strip() in ("", "0")


def release_list_url() -> Optional[str]:
    """Official address of the release list: the file on the public
    repository's release branch. None without a repository."""
    return naming.raw_file_url(paths.RELEASE_LIST_FILE)


def package_url(version: str) -> Optional[str]:
    """Official address of one version's package, attached to its release
    (its checksum file is the same address plus the checksum suffix). None
    without a repository."""
    page = naming.release_page_url()
    if not page:
        return None
    return page + "/download/" + TAG_PREFIX + version + "/" + paths.package_file_name(version)


Fetch = Callable[[str, float], bytes]
# What a fetch may raise when the network or the server fails: a broken
# connection, a bad status line, a body cut short. All mean "no answer".
NETWORK_ERRORS = (OSError, http.client.HTTPException)


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another https address (the hosting
    service sends a package download on to its file host)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # urllib's method name
        if not str(newurl).lower().startswith("https://"):
            raise urllib.error.HTTPError(str(newurl), code, "redirect away from https refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request_for(url: str) -> urllib.request.Request:
    """The request sent: the fixed address and a generic client name only;
    nothing about the vault, the user or the computer."""
    return urllib.request.Request(url, headers={"User-Agent": naming.PRODUCT})


def fetch_url(url: str, timeout: float) -> bytes:
    """Plain HTTPS GET of :func:`request_for`; a redirect is followed only
    to https. OSError on failure, and when the offline switch is set."""
    if not network_allowed():
        raise OSError("network use is switched off")
    if not url.lower().startswith("https://"):
        raise OSError("only https addresses are used")
    opener = urllib.request.build_opener(HttpsOnlyRedirect)
    with opener.open(request_for(url), timeout=timeout) as response:  # noqa: S310 - https only
        return response.read(int(settings.default("package_max_bytes")) + 1)


@dataclass(frozen=True)
class Query:
    """Result of a version query: NEWER, CURRENT or UNKNOWN."""

    status: str
    installed: Optional[str]
    latest: Optional[str] = None
    installed_withdrawn: Optional[bool] = None  # None: not known
    checked: Optional[str] = None
    releases: Mapping[str, str] = field(default_factory=dict)


def query(installed: Optional[str], *, now: datetime.datetime, fetch: Optional[Fetch] = None,
          url: Optional[str] = None, known: Optional[Mapping[str, str]] = None) -> tuple[Query, Optional[bytes]]:
    """Ask the official address for the release list. Returns the result and
    the bytes to keep in the workspace: the attempt is kept even when it
    fails (at most one query a day, failed or not), with the last list that
    was known (``known``). A network or format error is UNKNOWN ("unknown",
    never "current"). No address: UNKNOWN and nothing to keep."""
    stamp = now.isoformat(timespec="seconds")
    address = url if url is not None else release_list_url()
    if not address:
        return Query(UNKNOWN, installed, checked=stamp), None
    try:
        data = (fetch or fetch_url)(address, float(settings.default("update_check_timeout_seconds")))
        releases = parse_release_list(data)
        result = _judge(installed, releases, stamp)
    except NETWORK_ERRORS + (ValueError,):  # bad JSON or not a release list: no answer either
        releases = dict(known or {})
        result = Query(UNKNOWN, installed, checked=stamp,
                       installed_withdrawn=_judge(installed, releases, stamp).installed_withdrawn)
    cache = _json_bytes(formats.stamp(formats.RELEASE_QUERY, {
        "checked": stamp, "status": result.status, RELEASES_KEY: _listed(releases)}))
    return result, cache


def _judge(installed: Optional[str], releases: Mapping[str, str], stamp: Optional[str]) -> Query:
    latest = latest_stable(releases)
    withdrawn = None if installed is None or installed not in releases else releases[installed] == WITHDRAWN
    if latest is None or installed is None or not is_version(installed):
        return Query(UNKNOWN, installed, latest, withdrawn, stamp, dict(releases))
    status = NEWER if version_key(latest) > version_key(installed) else CURRENT
    return Query(status, installed, latest, withdrawn, stamp, dict(releases))


def read_query(workspace: paths.Workspace, installed: Optional[str]) -> Optional[Query]:
    """The last query kept in the workspace, judged against ``installed``;
    None when there is none or it cannot be read. A kept failed attempt is
    UNKNOWN (with what the last list said about the installed version)."""
    try:
        with open(paths.release_query_file(workspace), "rb") as handle:
            doc = json.loads(handle.read().decode("utf-8"))
        if formats.check(formats.RELEASE_QUERY, doc) != formats.OK:
            return None
        releases = _entries(doc.get(RELEASES_KEY))
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return None
    checked = doc.get("checked") if isinstance(doc.get("checked"), str) else None
    judged = _judge(installed, releases, checked)
    if doc.get("status") == UNKNOWN:
        return Query(UNKNOWN, installed, None, judged.installed_withdrawn, checked, releases)
    return judged


def query_due(workspace: paths.Workspace, *, now: datetime.datetime, enabled: bool) -> bool:
    """The automatic query runs at most once in ``update_check_interval_hours``,
    only when switched on (machine setting ``update_check``) and only with an
    official address."""
    if not enabled or release_list_url() is None:
        return False
    try:
        mtime = os.stat(paths.release_query_file(workspace)).st_mtime
    except OSError:
        return True
    last = datetime.datetime.fromtimestamp(mtime, datetime.timezone.utc)
    return now - last >= datetime.timedelta(hours=settings.default("update_check_interval_hours"))


def check(vault: str, workspace: paths.Workspace, *, now: datetime.datetime,
          keep: Callable[[str, bytes], Any], fetch: Optional[Fetch] = None,
          url: Optional[str] = None) -> Query:
    """Ask now and keep the answer in the workspace through ``keep(path,
    bytes)`` (this layer does not write; the caller passes the writer). A
    failed attempt is kept too, with the last known list; a failure to keep
    it is ignored. Used by the requested check and the daily background one."""
    installed = active_version(vault)
    known = read_query(workspace, installed)
    result, cache = query(installed, now=now, fetch=fetch, url=url,
                          known=known.releases if known is not None else None)
    if cache is not None:
        try:
            keep(paths.release_query_file(workspace), cache)
        except OSError:
            pass
    return result


def installed_withdrawn(workspace: paths.Workspace, installed: Optional[str]) -> Optional[bool]:
    """**Read API for the health report**: True when the
    last known release list marks the installed version withdrawn, False
    when it lists it as stable, None when not known."""
    known = read_query(workspace, installed)
    return None if known is None else known.installed_withdrawn


def _json_bytes(document: Mapping[str, Any]) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=False) + "\n").encode("utf-8")
