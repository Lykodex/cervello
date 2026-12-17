"""The package: content list, verification, unpacking.

A package is one ZIP archive ``<product>-<version>.zip`` with a single top
folder ``<product>-<version>/`` holding the files to install (the parts in
the content list's ``install``: engine, assets, entry file source, version
file), the release list, the install launcher (listed and checked like
every file, never copied into the vault) and the content list
``manifest.json``. Beside it
lies ``<package>.sha256``: ``"<sha256>  <package name>"`` (the form
``shasum -a 256 -c`` reads).

The checksum comes from the same place as the package: it catches damage,
not a deliberate change.

Verification is all or nothing: the checksum must match; every entry must be
a plain file or folder below the top folder (no absolute path, no drive, no
``..``, no backslash, no link, no device, no encryption); no two entries may
collide on a case-insensitive file system; the content list must name every
file with its SHA-256 and nothing else; sizes are bounded. Any failure
refuses the whole archive (:class:`Refused`). Unpacking writes only inside
the target folder, through ``fsio``.

The content list only ever gains fields: an older verifier reads a newer
package.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import unicodedata
import zipfile
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from engine import formats, fsio, naming, paths, release, settings
from engine.settings import Notice
from engine.upgrade import migrations

# content list keys
PRODUCT = "product"
VERSION = "version"
MIN_PYTHON = "min_python"
FORMATS = "formats"
MIGRATIONS = "migrations"
INSTALL = "install"
FILES = "files"

_SHA_HEX = 64  # boundaries: number-ok (hex digits of a SHA-256)


class Refused(Exception):
    """The archive is refused whole; ``notice`` says why."""

    def __init__(self, key: str, **params: Any):
        super().__init__(key)
        self.notice = Notice(key, params)


@dataclass(frozen=True)
class Package:
    """A verified package. ``files``: path below the top folder -> bytes
    (every file but the content list)."""

    version: str
    manifest: Mapping[str, Any]
    files: Mapping[str, bytes]
    sha256: str
    path: str = ""
    releases: Mapping[str, str] = field(default_factory=dict)

    @property
    def installable(self) -> dict[str, bytes]:
        """The files that go into the version folder (the ``install`` parts)."""
        parts = tuple(self.manifest.get(INSTALL) or ())
        return {p: d for p, d in self.files.items() if p.split("/", 1)[0] in parts}

    @property
    def formats(self) -> dict[str, int]:
        return dict(self.manifest.get(FORMATS) or {})

    @property
    def migrations(self) -> list[dict]:
        return list(self.manifest.get(MIGRATIONS) or [])


# ---------------------------------------------------------------------------
# building (used by tools/package.py)
# ---------------------------------------------------------------------------
def describe() -> dict[str, Any]:
    """What the running engine knows about itself for the content list."""
    return {
        MIN_PYTHON: settings.default("python_minimum"),
        FORMATS: {f.name: f.version for f in formats.ALL},
        MIGRATIONS: migrations.describe(),
        INSTALL: list(paths.PACKAGE_PARTS),
    }


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_bytes(version: str, described: Mapping[str, Any], files: Mapping[str, bytes]) -> bytes:
    """The content list for ``files`` (path below the top folder -> bytes)."""
    document = formats.stamp(formats.PACKAGE_MANIFEST, {
        PRODUCT: naming.PRODUCT,
        VERSION: version,
        MIN_PYTHON: described[MIN_PYTHON],
        FORMATS: dict(sorted(described[FORMATS].items())),
        MIGRATIONS: list(described[MIGRATIONS]),
        INSTALL: list(described[INSTALL]),
        FILES: {p: sha256_hex(files[p]) for p in sorted(files)},
    })
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def archive_bytes(version: str, files: Mapping[str, bytes], manifest: bytes) -> bytes:
    """A package archive: fixed time stamps and permissions (the same
    files give the same bytes)."""
    top = paths.package_folder_name(version)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files) + [paths.PACKAGE_MANIFEST]:
            info = zipfile.ZipInfo(top + "/" + name, date_time=(1980, 1, 1, 0, 0, 0))  # boundaries: number-ok
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, manifest if name == paths.PACKAGE_MANIFEST else files[name])
    return buffer.getvalue()


def checksum_text(package_name: str, data: bytes) -> str:
    return f"{sha256_hex(data)}  {package_name}\n"


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------
def _member_problem(name: str) -> Optional[str]:
    """Why an entry name is not acceptable, or None."""
    if not name or "\\" in name or "\x00" in name or name.startswith("/"):
        return "path"
    if any(ord(ch) < 32 for ch in name):  # boundaries: number-ok (control characters)
        return "path"
    stripped = name[:-1] if name.endswith("/") else name
    try:
        paths.normalize_relpath(stripped)
    except ValueError:
        return "path"
    for part in stripped.split("/"):
        # a drive ("C:"), an alternate data stream ("x.py:ads"), a trailing
        # space or dot (Windows drops it: "x.py " would be "x.py")
        if ":" in part or part.endswith((" ", ".")):
            return "path"
    return None


def _kind(info: zipfile.ZipInfo) -> str:
    """'dir', 'file' or 'other' (link, device, pipe...). A file type in the
    entry's mode bits counts whatever system made the archive; no type
    bits at all count by the name."""
    kind = stat.S_IFMT(info.external_attr >> 16)
    is_dir_name = info.filename.endswith("/")
    if kind == 0:
        return "dir" if is_dir_name else "file"
    if kind not in (stat.S_IFREG, stat.S_IFDIR) or (kind == stat.S_IFDIR) != is_dir_name:
        return "other"
    return "dir" if is_dir_name else "file"


def read_checksum(path: str) -> Optional[str]:
    """The SHA-256 a checksum file gives, or None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            first = handle.read(4096).decode("ascii").split()  # boundaries: number-ok
    except (OSError, UnicodeDecodeError):
        return None
    value = first[0].lower() if first else ""
    return value if len(value) == _SHA_HEX and all(c in "0123456789abcdef" for c in value) else None


def verify(archive_path: str, checksum_path: Optional[str] = None) -> Package:
    """Verify a package and return it in memory. :class:`Refused` otherwise;
    nothing is unpacked before every check has passed."""
    checksum_path = checksum_path or archive_path + paths.CHECKSUM_SUFFIX
    limit = int(settings.default("package_max_bytes"))
    try:
        size = os.path.getsize(archive_path)
        if size > limit:
            raise Refused("upgrade.package_too_large", path=archive_path)
        with open(archive_path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError:
        raise Refused("upgrade.package_unreadable", path=archive_path) from None
    expected = read_checksum(checksum_path)
    if expected is None:
        raise Refused("upgrade.checksum_missing", path=checksum_path)
    digest = sha256_hex(data)
    if digest != expected:
        raise Refused("upgrade.checksum_mismatch", path=archive_path)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise Refused("upgrade.package_unreadable", path=archive_path) from None
    with archive:
        package = _verify_archive(archive, archive_path)
    return Package(package.version, package.manifest, package.files, digest, archive_path, package.releases)


def _verify_archive(archive: zipfile.ZipFile, label: str) -> Package:
    infos = archive.infolist()
    if len(infos) > int(settings.default("package_max_files")):
        raise Refused("upgrade.package_too_large", path=label)
    tops: set[str] = set()
    seen: set[str] = set()
    files: dict[str, zipfile.ZipInfo] = {}
    total = 0
    for info in infos:
        name = info.filename
        problem = _member_problem(name)
        if problem is None and _kind(info) == "other":
            problem = "kind"
        if problem is None and info.flag_bits & 0x1:  # encrypted entry
            problem = "kind"
        if problem is not None:
            raise Refused("upgrade.package_unsafe", path=label, entry=name[:200])  # boundaries: number-ok
        folded = unicodedata.normalize("NFC", name.rstrip("/")).casefold()
        if folded in seen:
            raise Refused("upgrade.package_unsafe", path=label, entry=name[:200])  # boundaries: number-ok
        seen.add(folded)
        top, _, below = name.partition("/")
        tops.add(top)
        if info.is_dir():
            continue
        if not below:  # a file beside the top folder
            raise Refused("upgrade.package_unsafe", path=label, entry=name[:200])  # boundaries: number-ok
        total += info.file_size
        files[below] = info
    if len(tops) != 1 or total > int(settings.default("package_max_unpacked_bytes")):
        raise Refused("upgrade.package_layout", path=label)
    top = tops.pop()
    manifest_info = files.pop(paths.PACKAGE_MANIFEST, None)
    if manifest_info is None:
        raise Refused("upgrade.manifest_invalid", path=label)
    manifest = _manifest(_read(archive, manifest_info, label), label)
    version = manifest[VERSION]
    if top != paths.package_folder_name(version):
        raise Refused("upgrade.package_layout", path=label)
    listed = manifest[FILES]
    if set(listed) != set(files):
        raise Refused("upgrade.manifest_mismatch", path=label)
    contents: dict[str, bytes] = {}
    for name, info in sorted(files.items()):
        data = _read(archive, info, label)
        if sha256_hex(data) != listed[name]:
            raise Refused("upgrade.manifest_mismatch", path=label)
        contents[paths.normalize_relpath(name)] = data
    stated = contents.get(paths.VERSION_FILE)
    if stated is not None and stated.decode("utf-8", "replace").strip() != version:
        raise Refused("upgrade.manifest_invalid", path=label)
    releases: dict[str, str] = {}
    if paths.RELEASE_LIST_FILE in contents:
        try:
            releases = release.parse_release_list(contents[paths.RELEASE_LIST_FILE])
        except ValueError:
            raise Refused("upgrade.manifest_invalid", path=label) from None
    return Package(version, manifest, contents, "", label, releases)


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, label: str) -> bytes:
    """An entry's bytes, never more than it declares (CRC checked)."""
    try:
        with archive.open(info) as handle:
            data = handle.read(info.file_size + 1)
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError):
        raise Refused("upgrade.package_unreadable", path=label) from None
    if len(data) != info.file_size:
        raise Refused("upgrade.package_unreadable", path=label)
    return data


def _manifest(data: bytes, label: str) -> dict[str, Any]:
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("upgrade.manifest_invalid", path=label) from None
    bad = Refused("upgrade.manifest_invalid", path=label)
    if formats.check(formats.PACKAGE_MANIFEST, doc) not in (formats.OK, formats.NEWER):
        raise bad
    if doc.get(PRODUCT) != naming.PRODUCT or not release.is_version(doc.get(VERSION)):
        raise bad
    files, fmts, steps, install = doc.get(FILES), doc.get(FORMATS), doc.get(MIGRATIONS), doc.get(INSTALL)
    if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) and len(v) == _SHA_HEX
                                              for k, v in files.items()):
        raise bad
    if not isinstance(fmts, dict) or not all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
                                             for k, v in fmts.items()):
        raise bad
    if not isinstance(steps, list) or not all(_step_ok(s) for s in steps):
        raise bad
    if not isinstance(install, list) or not install or not all(
            isinstance(p, str) and p and "/" not in p and p not in (".", "..") for p in install):
        raise bad
    if not _python_ok(doc.get(MIN_PYTHON)):
        raise Refused("upgrade.python_too_old", needed=str(doc.get(MIN_PYTHON)),
                      running=".".join(str(n) for n in sys.version_info[:3]))  # boundaries: number-ok
    return doc


def _step_ok(step: Any) -> bool:
    return (isinstance(step, dict) and isinstance(step.get("id"), str) and step["id"]
            and "," not in step["id"] and isinstance(step.get("format"), str)
            and isinstance(step.get("from"), int) and isinstance(step.get("to"), int)
            and isinstance(step.get("reversible"), bool))


def _python_ok(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        wanted = tuple(int(part) for part in value.split("."))
    except ValueError:
        return False
    return sys.version_info[:len(wanted)] >= wanted


# ---------------------------------------------------------------------------
# unpacking (a plan's staging folder in the workspace)
# ---------------------------------------------------------------------------
def unpack(package: Package, workspace: paths.Workspace, folder: str) -> list[str]:
    """Write every file of ``package`` below ``folder`` (inside the
    workspace) through ``fsio``. Returns the written paths."""
    root = os.path.abspath(folder)
    written = []
    for name, data in sorted(package.files.items()):
        target = os.path.abspath(os.path.join(root, *paths.normalize_relpath(name).split("/")))
        if os.path.commonpath([root, target]) != root or target == root:
            raise Refused("upgrade.package_unsafe", path=package.path, entry=name)
        written.append(fsio.write_workspace_file(workspace, target, data))
    return written


def folder_matches(folder: str, files: Mapping[str, bytes]) -> bool:
    """True when ``folder`` holds exactly ``files`` (byte for byte; caches
    and hidden names aside)."""
    found: dict[str, str] = {}
    for current, dirs, names in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if d not in paths.COPY_SKIPPED and not d.startswith(".")]
        for name in names:
            if name.startswith("."):
                continue
            full = os.path.join(current, name)
            if os.path.islink(full):
                return False
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            try:
                with open(full, "rb") as handle:
                    found[unicodedata.normalize("NFC", rel)] = sha256_hex(handle.read())
            except OSError:
                return False
    return found == {k: sha256_hex(v) for k, v in files.items()}
