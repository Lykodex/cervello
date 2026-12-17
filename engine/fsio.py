"""The lower layer of the single write gate (layer 1).

Everything that writes to a vault goes through :class:`Gate`. This module owns, in one place:

* **reading and encoding** (reading rules): bytes are UTF-8,
  a byte-order mark is tolerated, line endings (LF, CRLF, lone CR, mixed) are
  recognised and the text is normalised to ``\\n`` without the mark. A file
  that is not UTF-8 or holds a NUL byte raises :class:`Unreadable` with its
  name and reason; it is never reported as "deleted".
* **fingerprint**: SHA-256 of the normalised text (no mark, ``\\n`` endings),
  so a line-ending-only change is neither a change nor a conflict.
* **vault lock**: one exclusive lock
  per vault, a file in the workspace that is never deleted; ``fcntl.flock``
  on macOS/Linux, ``msvcrt.locking`` on Windows. Waiting is bounded:
  ``note_lock_wait_seconds`` for commands, ``hook_lock_try_seconds`` for hooks.
  The file is read again under the lock.
* **atomic write**: hidden temporary file in
  the same folder, content, ``fsync`` (``F_FULLFSYNC`` where available), the
  user's extended attributes (Finder tags included) and birth time copied to
  it, atomic replace, folder ``fsync``. A failed metadata copy does not fail
  the write. Existing line ending and byte-order mark are kept; new files
  are UTF-8 without mark, ``\\n``.
* **no links**: the writer passes through no symbolic link or reparse point
  below the vault root (``fsio.link_in_path``); reads follow links only while
  they stay inside the vault (product owner, 2026-12-08).
* **backups and retention** in the workspace, before an existing file changes.
* **intent records**: written before every vault write and removed after it.
  Any record left behind by an interrupted write is settled on the next locked
  write (completed, rolled back, diverged or set aside); none can block later
  writes.
* :func:`write_workspace_file`: atomic write for workspace files that are not
  bound to the vault lock (session records, machine settings, interpreter
  record).

Messages are catalogue keys (``engine.lang``); numbers come from ``settings``,
paths from ``paths``, format versions from ``formats``.
"""

from __future__ import annotations

import contextlib
import ctypes
import datetime
import errno
import hashlib
import json
import os
import secrets
import struct
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Iterator, Optional

from engine import formats, paths, settings
from engine.settings import Notice

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

# --- write results ------------------------------------------
WRITTEN = "written"
UNCHANGED = "unchanged"
CONFLICT = "conflict"
ERROR = "error"

# --- line-ending kinds -----------------------------------------------------
LF = "lf"
CRLF = "crlf"
CR = "cr"
MIXED = "mixed"
NONE = "none"  # no line break at all
_NEWLINE_TEXT = {LF: "\n", CRLF: "\r\n", CR: "\r"}
_NEWLINE_PRIORITY = {LF: 2, CRLF: 1, CR: 0}  # tie-break for mixed files

BOM = b"\xef\xbb\xbf"
BOM_CHAR = "\ufeff"

# --- reasons a file cannot be read ----------------------------------------
ENCODING = "encoding"
NUL = "nul"
OS_ERROR = "os"
OUTSIDE = "outside"  # a link on the way leads out of the vault (Gate.read)

# --- who waits for the lock ------------------------------------------------
COMMAND = "command"
HOOK = "hook"

# --- names this module owns (inside folders that ``paths`` names) ---------
TEMP_PREFIX = paths.TEMP_PREFIX
TEMP_SUFFIX = paths.TEMP_SUFFIX
INTENT_SUFFIX = paths.INTENT_SUFFIX
SET_ASIDE_SUFFIX = paths.SET_ASIDE_SUFFIX
BACKUP_SUFFIX = paths.BACKUP_SUFFIX

# --- intent outcomes -------------------------------------------------------
COMPLETED = "completed"  # the replace happened; record closed
ROLLED_BACK = "rolled_back"  # the replace did not happen; temp removed, record closed
DIVERGED = "diverged"  # target is neither old nor new (or unreadable); left alone
SET_ASIDE = "set_aside"  # record unreadable, invalid or newer; renamed aside
STUCK = "stuck"  # cleanup failed; reported, never blocks later writes

_POLL_SECONDS = 0.01
_O_BINARY = getattr(os, "O_BINARY", 0)
_NEW_FILE_MODE = 0o666  # the umask applies

# Test hook: called with the name of each write stage (crash tests).
_on_stage: Optional[Callable[[str], None]] = None


def _stage(name: str) -> None:
    if _on_stage is not None:
        _on_stage(name)


# ===========================================================================
# reading, encoding, fingerprint
# ===========================================================================
class Unreadable(Exception):
    """A file exists but cannot be read as text. Not the same as missing:
    a missing file raises FileNotFoundError instead."""

    def __init__(self, path: str, reason: str):
        super().__init__(f"{reason}: {path}")
        self.path = path
        self.reason = reason

    @property
    def notice(self) -> Notice:
        return Notice("fsio.unreadable_" + self.reason, {"path": self.path})


@dataclass(frozen=True)
class Decoded:
    """Normalised text plus what is needed to write it back the same way."""

    text: str  # no byte-order mark, ``\n`` line endings
    bom: bool
    newline: str  # LF, CRLF, CR, MIXED or NONE
    write_newline: str  # the ending used when this file is written back

    @property
    def fingerprint(self) -> str:
        return _digest_text(self.text)


@dataclass(frozen=True)
class TextFile(Decoded):
    path: str = ""
    size: int = 0


def decode(data: bytes, path: str = "") -> Decoded:
    """Decode file bytes; raise :class:`Unreadable` for NUL or invalid UTF-8.

    Leading marks are dropped (all of them, as :func:`normalize_text`);
    ``bom`` says whether there was one. A file written back gets one mark.
    A mixed file is written back with its most frequent ending (ties: LF,
    then CRLF, then CR).
    """
    if b"\x00" in data:
        raise Unreadable(path, NUL)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unreadable(path, ENCODING) from None
    bom = text.startswith(BOM_CHAR)
    text = text.lstrip(BOM_CHAR)  # every leading mark, as normalize_text
    crlf = text.count("\r\n")
    counts = {LF: text.count("\n") - crlf, CRLF: crlf, CR: text.count("\r") - crlf}
    present = {kind: n for kind, n in counts.items() if n}
    if not present:
        kind, write = NONE, "\n"
    elif len(present) == 1:
        kind = next(iter(present))
        write = _NEWLINE_TEXT[kind]
    else:
        kind = MIXED
        write = _NEWLINE_TEXT[max(present, key=lambda k: (present[k], _NEWLINE_PRIORITY[k]))]
    return Decoded(_unify_newlines(text), bom, kind, write)


# A cloud file whose content is not on this machine. Read from a stat result only: the
# file is never opened, so no
# download starts. One definition: the index and the opening use it.
SF_DATALESS = 0x40000000  # macOS st_flags
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_WINDOWS_NOT_LOCAL = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS


def is_dataless(st) -> bool:
    """True when the file's content is not on this machine (cloud file not
    downloaded)."""
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _WINDOWS_NOT_LOCAL)


def read_text(path: str) -> TextFile:
    """Read and decode a file. FileNotFoundError when it does not exist;
    :class:`Unreadable` when it exists but cannot be read as text."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        raise
    except OSError:
        raise Unreadable(path, OS_ERROR) from None
    d = decode(data, path)
    return TextFile(d.text, d.bom, d.newline, d.write_newline, path=path, size=len(data))


def _unify_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def normalize_text(text: str) -> str:
    """Text as it is compared and fingerprinted: no leading marks, ``\\n``.

    Every leading U+FEFF is a byte-order mark, none is text; :func:`decode`
    applies the same rule, so ``fingerprint(read_text(p).text)`` equals
    ``read_text(p).fingerprint``."""
    return _unify_newlines(text.lstrip(BOM_CHAR))


def _digest_text(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def fingerprint(text: str) -> str:
    """Fingerprint of a text: SHA-256 of the normalised text, hex.

    ValueError for text that is not valid Unicode (lone surrogates)."""
    try:
        return _digest_text(normalize_text(text))
    except UnicodeEncodeError:
        raise ValueError("text is not valid Unicode") from None


def fingerprint_bytes(data: bytes, path: str = "") -> str:
    """Fingerprint of file bytes (raises :class:`Unreadable` like decode)."""
    return decode(data, path).fingerprint


def encode(text: str, *, bom: bool = False, newline: str = "\n") -> bytes:
    """Bytes of normalised ``text`` with the given mark and line ending."""
    body = text if newline == "\n" else text.replace("\n", newline)
    return (BOM if bom else b"") + body.encode("utf-8")


def text_problem(text: object, path: str = "") -> Optional[Notice]:
    """Why ``text`` cannot be written (NUL, not valid Unicode), or None.

    Checked before any lock is taken; the text is never repaired."""
    if not isinstance(text, str):
        return Notice("fsio.text_invalid", {"path": path})
    if "\x00" in text:
        return Notice("fsio.text_nul", {"path": path})
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return Notice("fsio.text_invalid", {"path": path})
    return None


def _sha(data: Optional[bytes]) -> Optional[str]:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _read_bytes(path: str) -> Optional[bytes]:
    """Bytes of ``path``; None when it does not exist."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


# ===========================================================================
# low-level durable file operations
# ===========================================================================
def _full_fsync(fd: int) -> None:
    """Push a file to stable storage (``F_FULLFSYNC`` on macOS when available)."""
    full = getattr(fcntl, "F_FULLFSYNC", None) if fcntl is not None else None
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass
    os.fsync(fd)


def _fsync_dir(folder: str) -> None:
    """Make a rename durable. Not possible on Windows; ignored there."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _temp_path(folder: str) -> str:
    return os.path.join(folder, paths.temp_name(secrets.token_hex(8)))


def _is_our_temp(temp: str, target: str) -> bool:
    name = os.path.basename(temp)
    return (os.path.dirname(temp) == os.path.dirname(target)
            and paths.is_temp_name(name))


def _create_temp(folder: str) -> tuple[str, int]:
    while True:
        temp = _temp_path(folder)
        try:
            return temp, os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _NEW_FILE_MODE)
        except FileExistsError:
            continue


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _atomic_write_file(target: str, data: bytes) -> None:
    """Temp file in the same folder, fsync, replace, folder fsync. No lock,
    no metadata copy; for files the system owns. Raises OSError."""
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    temp, fd = _create_temp(folder)
    try:
        try:
            _write_all(fd, data)
            _full_fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            _remove_quietly(temp)
        raise
    _fsync_dir(folder)


def _inside(root: str, path: str) -> bool:
    root, path = os.path.abspath(root), os.path.abspath(path)
    try:
        return os.path.commonpath([root, path]) == root and path != root
    except ValueError:  # different drives
        return False


def write_workspace_file(workspace: paths.Workspace, path: str, data: bytes) -> str:
    """Atomically write a file of the workspace (session record, machine
    settings, interpreter record...). Not bound to the vault lock: concurrent writers of the
    same file end with
    one complete version. ValueError if ``path`` is outside the workspace;
    OSError if the write fails (the old file stays)."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data must be bytes")
    target = os.path.abspath(path)
    if not _inside(workspace.root, target):
        raise ValueError("path is not inside the workspace")
    _atomic_write_file(target, bytes(data))
    return target


def remove_workspace_file(workspace: paths.Workspace, path: str) -> bool:
    """Delete a file of the workspace (expired repeat records...). True when
    it was removed, False when it did not exist. ValueError if ``path`` is
    outside the workspace; OSError if the removal fails."""
    target = os.path.abspath(path)
    if not _inside(workspace.root, target):
        raise ValueError("path is not inside the workspace")
    try:
        os.remove(target)
    except FileNotFoundError:
        return False
    return True


# ===========================================================================
# metadata: extended attributes and birth time
# ===========================================================================
# Attributes the operating system or a cloud service owns. They are not
# copied: only the user's metadata is kept.
SYSTEM_XATTR_PREFIXES = (
    "com.apple.provenance",
    "com.apple.quarantine",
    "com.apple.decmpfs",
    "com.apple.rootless",
    "com.apple.system.",
    "com.apple.macl",
    "com.apple.lastuseddate#PS",
    "com.apple.fileprovider.",
    "com.apple.clouddocs.",
    "com.apple.icloud.",
)
FINDER_TAGS_XATTR = "com.apple.metadata:_kMDItemUserTags"

_XATTR_NOFOLLOW = 0x0001
_FSOPT_NOFOLLOW = 0x0001
_ATTR_BIT_MAP_COUNT = 5  # boundaries: number-ok (struct attrlist, sys/attr.h)
_ATTR_CMN_CRTIME = 0x00000200
_libc_handle = None


def _libc():
    global _libc_handle
    if _libc_handle is None:
        lib = ctypes.CDLL(None, use_errno=True)
        c = ctypes
        lib.listxattr.argtypes = [c.c_char_p, c.c_void_p, c.c_size_t, c.c_int]
        lib.listxattr.restype = c.c_ssize_t
        lib.getxattr.argtypes = [c.c_char_p, c.c_char_p, c.c_void_p, c.c_size_t, c.c_uint32, c.c_int]
        lib.getxattr.restype = c.c_ssize_t
        lib.setxattr.argtypes = [c.c_char_p, c.c_char_p, c.c_void_p, c.c_size_t, c.c_uint32, c.c_int]
        lib.setxattr.restype = c.c_int
        lib.removexattr.argtypes = [c.c_char_p, c.c_char_p, c.c_int]
        lib.removexattr.restype = c.c_int
        lib.getattrlist.argtypes = [c.c_char_p, c.c_void_p, c.c_void_p, c.c_size_t, c.c_ulong]
        lib.getattrlist.restype = c.c_int
        lib.setattrlist.argtypes = [c.c_char_p, c.c_void_p, c.c_void_p, c.c_size_t, c.c_ulong]
        lib.setattrlist.restype = c.c_int
        lib.flistxattr.argtypes = [c.c_int, c.c_void_p, c.c_size_t, c.c_int]
        lib.flistxattr.restype = c.c_ssize_t
        lib.fgetxattr.argtypes = [c.c_int, c.c_char_p, c.c_void_p, c.c_size_t, c.c_uint32, c.c_int]
        lib.fgetxattr.restype = c.c_ssize_t
        lib.fsetxattr.argtypes = [c.c_int, c.c_char_p, c.c_void_p, c.c_size_t, c.c_uint32, c.c_int]
        lib.fsetxattr.restype = c.c_int
        lib.fgetattrlist.argtypes = [c.c_int, c.c_void_p, c.c_void_p, c.c_size_t, c.c_ulong]
        lib.fgetattrlist.restype = c.c_int
        lib.fsetattrlist.argtypes = [c.c_int, c.c_void_p, c.c_void_p, c.c_size_t, c.c_ulong]
        lib.fsetattrlist.restype = c.c_int
        _libc_handle = lib
    return _libc_handle


def _raise_errno(path: str) -> None:
    code = ctypes.get_errno()
    raise OSError(code, os.strerror(code), path)


def _is_macos() -> bool:
    return paths.current_platform() == paths.MACOS


def _has_os_xattr() -> bool:
    return hasattr(os, "listxattr")


def _mac_xattr_call(path_fn: str, fd_fn: str, target):
    """(libc function, first argument, options) for a path (links not
    followed) or an open file descriptor."""
    lib = _libc()
    if isinstance(target, int):
        return getattr(lib, fd_fn), target, 0
    return getattr(lib, path_fn), os.fsencode(target), _XATTR_NOFOLLOW


def list_xattrs(path) -> list[str]:
    """Extended attribute names of ``path`` (symlinks not followed) or of an
    open file descriptor. Empty list where the platform has none."""
    if _is_macos():
        fn, raw, opts = _mac_xattr_call("listxattr", "flistxattr", path)
        size = fn(raw, None, 0, opts)
        if size < 0:
            _raise_errno(str(path))
        if size == 0:
            return []
        buf = ctypes.create_string_buffer(size)
        size = fn(raw, buf, size, opts)
        if size < 0:
            _raise_errno(str(path))
        return [os.fsdecode(n) for n in buf.raw[:size].split(b"\x00") if n]
    if _has_os_xattr():
        if isinstance(path, int):
            return list(os.listxattr(path))
        return list(os.listxattr(path, follow_symlinks=False))
    return []


def get_xattr(path, name: str) -> bytes:
    if _is_macos():
        fn, raw, opts = _mac_xattr_call("getxattr", "fgetxattr", path)
        key = os.fsencode(name)
        size = fn(raw, key, None, 0, 0, opts)
        if size < 0:
            _raise_errno(str(path))
        buf = ctypes.create_string_buffer(max(size, 1))
        size = fn(raw, key, buf, size, 0, opts)
        if size < 0:
            _raise_errno(str(path))
        return buf.raw[:size]
    if _has_os_xattr():
        if isinstance(path, int):
            return os.getxattr(path, name)
        return os.getxattr(path, name, follow_symlinks=False)
    raise OSError(errno.ENOTSUP, "extended attributes not supported", str(path))


def set_xattr(path, name: str, value: bytes) -> None:
    if _is_macos():
        fn, raw, opts = _mac_xattr_call("setxattr", "fsetxattr", path)
        buf = ctypes.create_string_buffer(bytes(value), len(value))
        if fn(raw, os.fsencode(name), buf, len(value), 0, opts) != 0:
            _raise_errno(str(path))
        return
    if _has_os_xattr():
        if isinstance(path, int):
            os.setxattr(path, name, value)
        else:
            os.setxattr(path, name, value, follow_symlinks=False)
        return
    raise OSError(errno.ENOTSUP, "extended attributes not supported", str(path))


def remove_xattr(path: str, name: str) -> None:
    if _is_macos():
        if _libc().removexattr(os.fsencode(path), os.fsencode(name), _XATTR_NOFOLLOW) != 0:
            _raise_errno(path)
        return
    if _has_os_xattr():
        os.removexattr(path, name, follow_symlinks=False)
        return
    raise OSError(errno.ENOTSUP, "extended attributes not supported", path)


def _user_xattr(name: str) -> bool:
    if _is_macos():
        return not name.startswith(SYSTEM_XATTR_PREFIXES)
    return name.startswith("user.")  # Linux: only the user namespace


def _attrlist() -> bytes:
    return struct.pack("=HHIIIII", _ATTR_BIT_MAP_COUNT, 0, _ATTR_CMN_CRTIME, 0, 0, 0, 0)


def _mac_attrlist_call(path_fn: str, fd_fn: str, target):
    lib = _libc()
    if isinstance(target, int):
        return getattr(lib, fd_fn), target, 0
    return getattr(lib, path_fn), os.fsencode(target), _FSOPT_NOFOLLOW


def get_birthtime(path) -> tuple[int, int]:
    """Birth time of ``path`` (or an open file descriptor) as (seconds,
    nanoseconds). macOS only."""
    if not _is_macos():
        raise OSError(errno.ENOTSUP, "birth time not supported", str(path))
    attrs = ctypes.create_string_buffer(_attrlist())
    buf = ctypes.create_string_buffer(64)
    fn, raw, opts = _mac_attrlist_call("getattrlist", "fgetattrlist", path)
    if fn(raw, attrs, buf, len(buf), opts) != 0:
        _raise_errno(str(path))
    _length, seconds, nanos = struct.unpack_from("=Iqq", buf.raw, 0)
    return seconds, nanos


def set_birthtime(path, value: tuple[int, int]) -> None:
    """Set the birth time of ``path`` (or an open file descriptor). macOS only."""
    if not _is_macos():
        raise OSError(errno.ENOTSUP, "birth time not supported", str(path))
    attrs = ctypes.create_string_buffer(_attrlist())
    data = struct.pack("=qq", *value)
    buf = ctypes.create_string_buffer(data, len(data))
    fn, raw, opts = _mac_attrlist_call("setattrlist", "fsetattrlist", path)
    if fn(raw, attrs, buf, len(data), opts) != 0:
        _raise_errno(str(path))


def copy_metadata(source, dest) -> bool:
    """Copy the user's extended attributes and the birth time of ``source``
    to ``dest`` (paths, or open file descriptors). Never raises; returns False when something was not copied
    (the write still succeeds)."""
    complete = True
    try:
        names = [n for n in list_xattrs(source) if _user_xattr(n)]
    except Exception:
        names, complete = [], False
    for name in names:
        try:
            set_xattr(dest, name, get_xattr(source, name))
        except Exception:
            complete = False
    if _is_macos():
        try:
            set_birthtime(dest, get_birthtime(source))
        except Exception:
            complete = False
    return complete


# ===========================================================================
# the note's folder, reached without following links
# ===========================================================================
# Where the platform has ``*at`` calls (macOS, Linux) every folder below the
# vault root is opened with O_NOFOLLOW through a chain of descriptors, and the
# note is read, the temporary file made, the metadata copied, the replace and
# the folder fsync done relative to that descriptor: a folder turned into a
# link after the link check cannot redirect the write. Windows has no dir_fd:
# paths are used and links are checked again right before the replace (a
# narrow window remains).
_SAFE_FOLDERS = (os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd
                 and os.rename in os.supports_dir_fd  # os.replace takes the same dir_fd
                 and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"))


class _LinkFound(Exception):
    """A link sits where the writer would pass; ``link`` is its in-vault path."""

    def __init__(self, link: str):
        super().__init__(link)
        self.link = link


class _Folder:
    """The folder of one note: a descriptor (safe mode) or a path."""

    def __init__(self, path: str, fd: Optional[int], parts: tuple[str, ...]):
        self.path, self.fd, self.parts = path, fd, parts

    @classmethod
    def open(cls, base: str, parts: tuple[str, ...], *, create: bool) -> "Optional[_Folder]":
        """Open ``base/parts...``; None when a folder is missing and ``create``
        is False. :class:`_LinkFound` for a link on the way; OSError otherwise."""
        path = os.path.join(base, *parts)
        if not _SAFE_FOLDERS:
            if not os.path.isdir(path):
                if not create:
                    return None
                os.makedirs(path, exist_ok=True)
            return cls(path, None, parts)
        flags = os.O_RDONLY | os.O_DIRECTORY
        fd = os.open(base, flags)  # the root itself may be reached through a link
        try:
            for index, part in enumerate(parts):
                try:
                    nxt = cls._open_child(fd, part)
                except FileNotFoundError:
                    if not create:
                        os.close(fd)
                        return None
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(part, dir_fd=fd)
                    nxt = cls._open_child(fd, part)
                except _LinkFound:
                    raise _LinkFound(paths.normalize_relpath("/".join(parts[: index + 1]))) from None
                os.close(fd)
                fd = nxt
        except BaseException:
            os.close(fd)
            raise
        return cls(path, fd, parts)

    @staticmethod
    def _open_child(fd: int, name: str) -> int:
        try:
            return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except FileNotFoundError:
            raise
        except OSError:
            if _is_link_at(fd, name):
                raise _LinkFound(name) from None
            raise

    def rel(self, name: str) -> str:
        return paths.normalize_relpath("/".join(self.parts + (name,)))

    def open_file(self, name: str, flags: int, mode: int = _NEW_FILE_MODE) -> int:
        """Open a file of this folder without following a link."""
        if self.fd is None:
            return os.open(os.path.join(self.path, name), flags | _O_BINARY, mode)
        try:
            return os.open(name, flags | os.O_NOFOLLOW | _O_BINARY, mode, dir_fd=self.fd)
        except FileNotFoundError:
            raise
        except OSError:
            if _is_link_at(self.fd, name):
                raise _LinkFound(self.rel(name)) from None
            raise

    def read(self, name: str) -> Optional[tuple[bytes, int]]:
        """(bytes, permission bits) of a file; None when it does not exist."""
        try:
            fd = self.open_file(name, os.O_RDONLY)
        except FileNotFoundError:
            return None
        with open(fd, "rb") as handle:  # closes fd
            return handle.read(), os.fstat(fd).st_mode & 0o7777

    def unlink(self, name: str) -> None:
        try:
            if self.fd is None:
                os.remove(os.path.join(self.path, name))
            else:
                os.unlink(name, dir_fd=self.fd)
        except FileNotFoundError:
            pass

    def replace(self, source: str, dest: str) -> None:
        if self.fd is None:
            os.replace(os.path.join(self.path, source), os.path.join(self.path, dest))
        else:
            os.replace(source, dest, src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def fsync(self) -> None:
        if self.fd is None:
            _fsync_dir(self.path)
            return
        with contextlib.suppress(OSError):
            os.fsync(self.fd)

    def close(self) -> None:
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)


def _is_link_at(fd: int, name: str) -> bool:
    try:
        return paths.is_link_stat(os.stat(name, dir_fd=fd, follow_symlinks=False))
    except OSError:
        return False


# ===========================================================================
# vault lock
# ===========================================================================
def lock_wait(caller: str = COMMAND) -> float:
    """Bounded lock wait for a caller: commands wait, hooks only try."""
    if caller == HOOK:
        return float(settings.default("hook_lock_try_seconds"))
    if caller == COMMAND:
        return float(settings.default("note_lock_wait_seconds"))
    raise ValueError("unknown caller")


class _PosixLock:
    @staticmethod
    def try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                return False
            raise

    @staticmethod
    def unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class _WindowsLock:
    @staticmethod
    def try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    @staticmethod
    def unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _lock_backend():
    return _WindowsLock if paths.current_platform() == paths.WINDOWS else _PosixLock


class Busy(Exception):
    """The vault lock was not obtained within the wait."""

    def __init__(self, wait_seconds: float):
        super().__init__(f"vault lock busy after {wait_seconds}s")
        self.wait_seconds = wait_seconds


class VaultLock:
    """Exclusive, process-wide vault write lock on ``lock_file``.

    The lock file is created when missing and never deleted. Every acquisition uses its own open
    file, so two holders in
    one process exclude each other as two processes do."""

    def __init__(self, lock_file: str):
        self.lock_file = lock_file
        self._fd: Optional[int] = None
        self._backend = _lock_backend()

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self, wait_seconds: float) -> bool:
        if self._fd is not None:
            raise RuntimeError("lock already held by this object")
        os.makedirs(os.path.dirname(self.lock_file), exist_ok=True)
        fd = os.open(self.lock_file, os.O_RDWR | os.O_CREAT | _O_BINARY, _NEW_FILE_MODE)
        deadline = time.monotonic() + max(0.0, wait_seconds)
        try:
            while True:
                if self._backend.try_lock(fd):
                    self._fd = fd
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    os.close(fd)
                    return False
                time.sleep(min(_POLL_SECONDS, remaining))
        except BaseException:
            if self._fd is None:
                os.close(fd)
            raise

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            self._backend.unlock(fd)
        finally:
            os.close(fd)


# ===========================================================================
# results
# ===========================================================================
@dataclass(frozen=True)
class Recovery:
    """How one left-over intent record was settled."""

    record: str  # intent file name
    outcome: str  # COMPLETED, ROLLED_BACK, DIVERGED, SET_ASIDE, STUCK
    relpath: str = ""
    notice: Optional[Notice] = None


@dataclass(frozen=True)
class WriteResult:
    status: str  # WRITTEN, UNCHANGED, CONFLICT, ERROR
    relpath: str
    path: str
    fingerprint: Optional[str] = None  # of the file after the call, when known
    notice: Optional[Notice] = None  # why, for CONFLICT and ERROR
    notices: tuple[Notice, ...] = ()  # informational (metadata, recovery)
    backup: Optional[str] = None
    recovered: tuple[Recovery, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, UNCHANGED)


# ===========================================================================
# backups
# ===========================================================================
def _backup_name(now: datetime.datetime) -> str:
    return paths.backup_name(now, secrets.token_hex(2))


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def list_backups(workspace: paths.Workspace, relpath: str) -> list[str]:
    """Backups of one in-vault file, newest first (paths)."""
    folder = workspace.backup_dir_for(relpath)
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    ours = sorted((n for n in names if paths.backup_time(n) is not None), reverse=True)
    return [os.path.join(folder, n) for n in ours]


def backup_overview(workspace: paths.Workspace) -> tuple[int, Optional[datetime.datetime]]:
    """All backups of the workspace, for the health report: (how many, UTC
    time of the oldest). No backup folder: (0, None). OSError when the
    backup folder exists but cannot be listed. Reads only."""
    try:
        folders = os.listdir(workspace.backups_dir)
    except FileNotFoundError:
        return 0, None
    count, oldest = 0, None
    for folder in folders:
        try:
            names = os.listdir(os.path.join(workspace.backups_dir, folder))
        except NotADirectoryError:
            continue
        for name in names:
            when = paths.backup_time(name)
            if when is None:
                continue
            count += 1
            oldest = when if oldest is None else min(oldest, when)
    return count, oldest


def make_backup(workspace: paths.Workspace, relpath: str, data: bytes,
                *, now: Optional[datetime.datetime] = None) -> str:
    """Store the previous bytes of a file in its backup folder. OSError on failure."""
    folder = workspace.backup_dir_for(relpath)
    when = now or _utcnow()
    while True:
        target = os.path.join(folder, _backup_name(when))
        if not os.path.lexists(target):
            break
    _atomic_write_file(target, data)
    return target


def prune_backups(workspace: paths.Workspace, relpath: str, *,
                  now: Optional[datetime.datetime] = None,
                  keep_count: Optional[int] = None,
                  keep_days: Optional[float] = None) -> list[str]:
    """Apply the retention rule to one file's backups: keep the newest
    ``backup_keep_count`` and none older than ``backup_keep_days``.
    Returns the removed paths; removal errors are ignored."""
    count = settings.default("backup_keep_count") if keep_count is None else keep_count
    days = settings.default("backup_keep_days") if keep_days is None else keep_days
    limit = (now or _utcnow()) - datetime.timedelta(days=days)
    removed = []
    for rank, path in enumerate(list_backups(workspace, relpath)):
        when = paths.backup_time(os.path.basename(path))
        if rank >= count or (when is not None and when < limit):
            try:
                os.remove(path)
                removed.append(path)
            except OSError:
                pass
    return removed


# ===========================================================================
# the gate
# ===========================================================================
class Gate:
    """The single write gate of one vault.

    ``caller`` picks the lock wait (COMMAND waits ``note_lock_wait_seconds``,
    HOOK tries ``hook_lock_try_seconds``); ``wait_seconds`` overrides it.
    ``workspace`` defaults to the vault's workspace in the machine area.

    Writes take the lock themselves. For a read-modify-write cycle hold it::

        with gate.locked():
            current = gate.read(rel)
            ... compute ...
            gate.write(rel, new_text, expected=current.fingerprint)
    """

    def __init__(self, vault: str, *, workspace: Optional[paths.Workspace] = None,
                 caller: str = COMMAND, wait_seconds: Optional[float] = None):
        self.root = os.path.abspath(vault)
        self.workspace = workspace if workspace is not None else paths.workspace_for(vault)
        self.wait_seconds = lock_wait(caller) if wait_seconds is None else wait_seconds
        # Lock depth per thread: re-entry is only for the thread that holds
        # the lock; another thread takes its own lock and waits like a second
        # gate would.
        self._thread = threading.local()

    # --- paths -------------------------------------------------------------
    def resolve(self, path: str) -> tuple[str, str]:
        """(stored in-vault path, file-system path) of a vault file given as
        a stored relative path or an absolute path. ValueError when invalid
        or outside the vault. The file-system path keeps the given spelling."""
        if os.path.isabs(path):
            rel = paths.to_vault_relpath(self.root, path)
            return rel, os.path.abspath(path)
        paths.from_vault_relpath(self.root, path)  # validates
        return paths.normalize_relpath(path), os.path.join(self.root, *path.split("/"))

    # --- lock --------------------------------------------------------------
    @property
    def _depth(self) -> int:
        return getattr(self._thread, "depth", 0)

    @property
    def holds_lock(self) -> bool:
        """True when the calling thread holds this gate's lock."""
        return self._depth > 0

    @contextlib.contextmanager
    def locked(self, wait_seconds: Optional[float] = None) -> Iterator[tuple[Recovery, ...]]:
        """Hold the vault lock (re-entrant for this gate in the same thread;
        another thread waits for it). Raises :class:`Busy` when the wait runs
        out and OSError when the lock file cannot be made or opened.
        Left-over intent records are settled first; the settled ones are
        yielded."""
        state = self._thread
        if self._depth:
            state.depth += 1
            try:
                yield ()
            finally:
                state.depth -= 1
            return
        wait = self.wait_seconds if wait_seconds is None else wait_seconds
        lock = VaultLock(self.workspace.lock_file)
        if not lock.acquire(wait):
            raise Busy(wait)
        state.depth = 1
        try:
            yield self._settle_intents()
        finally:
            state.depth = 0
            lock.release()

    def recover(self) -> tuple[Recovery, ...]:
        """Take the lock, settle every left-over intent record and remove the
        gate's temporary files in ``intents/`` and ``backups/`` that are older
        than ``stale_temp_hours`` (left by a killed process)."""
        with self.locked() as recovered:
            self._remove_stale_temps()
            return recovered

    def _remove_stale_temps(self) -> None:
        """Best effort; a file that cannot be listed or removed stays."""
        limit = time.time() - settings.default("stale_temp_hours") * 3600
        folders = [self.workspace.intents_dir]
        try:
            with os.scandir(self.workspace.backups_dir) as entries:
                folders += [e.path for e in entries if e.is_dir(follow_symlinks=False)]
        except OSError:
            pass
        for folder in folders:
            try:
                with os.scandir(folder) as entries:
                    stale = [e.path for e in entries
                             if paths.is_temp_name(e.name) and e.is_file(follow_symlinks=False)
                             and e.stat(follow_symlinks=False).st_mtime < limit]
            except OSError:
                continue
            for path in stale:
                with contextlib.suppress(OSError):
                    _remove_quietly(path)

    # --- reading -----------------------------------------------------------
    def read(self, path: str) -> TextFile:
        """Read a vault file (no lock needed; under :meth:`locked` this is the
        re-read). FileNotFoundError / :class:`Unreadable` as :func:`read_text`.
        Links that stay inside the vault are followed; one whose resolved
        target is outside is not (:class:`Unreadable`, reason OUTSIDE)."""
        _rel, target = self.resolve(path)
        if not paths.resolves_inside(self.root, target):
            raise Unreadable(target, OUTSIDE)
        return read_text(target)

    # --- writing -----------------------------------------------------------
    def write(self, path: str, text: str, *, expected: Optional[str] = None,
              create_only: bool = False) -> WriteResult:
        """Write ``text`` (any line ending; stored with the file's own).

        * ``expected``: fingerprint the caller read; a different current
          fingerprint (or a missing file) is a CONFLICT and nothing changes.
        * ``create_only``: never write over an existing file (same text:
          UNCHANGED; other text: CONFLICT).
        * Same text as now (line endings aside): UNCHANGED, no write, no backup.
        * Lock not obtained in time: CONFLICT (``fsio.busy``).
        """
        try:
            rel, target = self.resolve(path)
        except ValueError:
            return WriteResult(ERROR, "", str(path), notice=Notice("fsio.invalid_path", {"path": str(path)}))
        problem = text_problem(text, rel)
        if problem is not None:  # refused before any lock
            return WriteResult(ERROR, rel, target, notice=problem)
        new_text = normalize_text(text)
        recovered: tuple[Recovery, ...] = ()
        try:
            with self.locked() as recovered:
                result = self._write_locked(rel, target, new_text, expected, create_only)
        except Busy:
            return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
        except OSError:  # workspace not writable, lock file cannot be opened
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.lock_failed", {"path": rel}))
        if recovered:
            extra = tuple(r.notice for r in recovered if r.notice is not None)
            result = replace(result, recovered=recovered, notices=extra + result.notices)
        return result

    def remove(self, path: str, *, expected_sha256: Optional[str] = None) -> WriteResult:
        """Delete a vault file the system consumes (an input file of a
        command). Under the lock; no backup, no intent record
        (a removal is atomic). Like writing, it passes through no link:
        a link on the way, the file itself included, refuses it
        (``fsio.link_in_path``). WRITTEN when removed, UNCHANGED when it did
        not exist, ERROR otherwise (``fsio.remove_failed``); busy lock:
        CONFLICT (``fsio.busy``). With ``expected_sha256`` (SHA-256 of the
        raw bytes the caller read) a file whose bytes differ now is left in
        place: CONFLICT (``fsio.conflict_changed``). Not for notes: they keep
        backups. Settled left-over intent records are reported as notices."""
        try:
            rel, target = self.resolve(path)
        except ValueError:
            return WriteResult(ERROR, "", str(path), notice=Notice("fsio.invalid_path", {"path": str(path)}))
        recovered: tuple[Recovery, ...] = ()
        try:
            with self.locked() as recovered:
                result = self._remove_locked(rel, target, expected_sha256)
        except Busy:
            return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
        except OSError:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.lock_failed", {"path": rel}))
        if recovered:
            extra = tuple(r.notice for r in recovered if r.notice is not None)
            result = replace(result, recovered=recovered, notices=extra + result.notices)
        return result

    def _remove_locked(self, rel: str, target: str, expected_sha256: Optional[str]) -> WriteResult:
        def refused(link: str) -> WriteResult:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}))

        failed = WriteResult(ERROR, rel, target, notice=Notice("fsio.remove_failed", {"path": rel}))
        link = paths.link_in_path(self.root, target)
        split = paths.below_root(self.root, target)
        if link is not None or split is None:
            return refused(link or rel)
        base, below = split
        try:
            folder = _Folder.open(base, below[:-1], create=False)
        except _LinkFound as exc:
            return refused(exc.link)
        except OSError:
            return failed
        if folder is None:
            return WriteResult(UNCHANGED, rel, target)
        leaf = below[-1]
        try:
            if expected_sha256 is not None:
                got = folder.read(leaf)
                if got is None:
                    return WriteResult(UNCHANGED, rel, target)
                if _sha(got[0]) != expected_sha256:
                    return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.conflict_changed", {"path": rel}))
            if folder.fd is None:
                os.remove(os.path.join(folder.path, leaf))
            else:
                if _is_link_at(folder.fd, leaf):
                    return refused(folder.rel(leaf))
                os.unlink(leaf, dir_fd=folder.fd)
            folder.fsync()
        except _LinkFound as exc:
            return refused(exc.link)
        except FileNotFoundError:
            return WriteResult(UNCHANGED, rel, target)
        except OSError:
            return failed
        finally:
            folder.close()
        return WriteResult(WRITTEN, rel, target)

    def create(self, path: str, text: str) -> WriteResult:
        """Create a new file; never writes over an existing one."""
        return self.write(path, text, create_only=True)

    def _write_locked(self, rel: str, target: str, new_text: str,
                      expected: Optional[str], create_only: bool) -> WriteResult:
        # The writer passes through no link (product owner, 2026-12-08): a
        # symbolic link or junction anywhere below the vault root (folder or
        # the note itself, with or without a target, pointing inside or
        # outside) refuses the write. Links that lead to the root are fine.
        # The check is repeated by the descriptor chain (_Folder), so a link
        # made after it cannot redirect the write.
        def refused(link: str) -> WriteResult:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}))

        link = paths.link_in_path(self.root, target)
        split = paths.below_root(self.root, target)
        if link is not None or split is None:
            return refused(link or rel)
        base, below = split
        try:
            folder = _Folder.open(base, below[:-1], create=False)
        except _LinkFound as exc:
            return refused(exc.link)
        except OSError:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.unreadable_os", {"path": rel}))
        try:
            return self._write_in(rel, target, folder, base, below, new_text, expected, create_only)
        except _LinkFound as exc:
            return refused(exc.link)
        finally:
            if folder is not None:
                folder.close()

    def _write_in(self, rel: str, target: str, folder: "Optional[_Folder]", base: str,
                  below: tuple[str, ...], new_text: str, expected: Optional[str],
                  create_only: bool) -> WriteResult:
        leaf = below[-1]
        try:
            got = folder.read(leaf) if folder is not None else None
        except OSError:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.unreadable_os", {"path": rel}))
        old, mode = got if got is not None else (None, None)
        new_fp = _digest_text(new_text)
        if old is None:
            if expected is not None:
                return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.conflict_missing", {"path": rel}))
            bom, newline = False, "\n"
        else:
            try:
                current = decode(old, rel)
            except Unreadable as exc:
                return WriteResult(ERROR, rel, target, notice=exc.notice)
            current_fp = current.fingerprint
            if expected is not None and expected != current_fp:
                return WriteResult(CONFLICT, rel, target, current_fp,
                                   notice=Notice("fsio.conflict_changed", {"path": rel}))
            if current.text == new_text:
                return WriteResult(UNCHANGED, rel, target, current_fp)
            if create_only:
                return WriteResult(CONFLICT, rel, target, current_fp,
                                   notice=Notice("fsio.already_exists", {"path": rel}))
            bom, newline = current.bom, current.write_newline
        data = encode(new_text, bom=bom, newline=newline)

        backup = None
        if old is not None:
            try:
                backup = make_backup(self.workspace, rel, old)
            except OSError:
                return WriteResult(ERROR, rel, target, notice=Notice("fsio.backup_failed", {"path": rel}))
            _stage("backup")

        status, notices, link = self._commit(rel, target, folder, base, below, data, old, mode)
        if link is not None:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}),
                               backup=backup)
        if status == CONFLICT:
            return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.conflict_changed", {"path": rel}),
                               backup=backup)
        if status == ERROR:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.write_failed", {"path": rel}),
                               backup=backup)
        if old is not None:
            try:  # the write is done; a retention failure only warns
                prune_backups(self.workspace, rel)
            except Exception:
                notices += (Notice("fsio.prune_failed", {"path": rel}),)
        return WriteResult(WRITTEN, rel, target, new_fp, notices=notices, backup=backup)

    def _commit(self, rel: str, target: str, folder: "Optional[_Folder]", base: str,
                below: tuple[str, ...], data: bytes, old: Optional[bytes],
                mode: Optional[int]) -> tuple[str, tuple[Notice, ...], Optional[str]]:
        """Intent record, temp file, fsync, metadata, replace, folder fsync.
        Returns (status, notices, link that stopped the write or None)."""
        leaf = below[-1]
        temp_name = paths.temp_name(secrets.token_hex(8))
        temp = os.path.join(os.path.dirname(target), temp_name)
        try:
            intent = self._open_intent(rel, target, target, temp, old, data)
        except OSError:
            return ERROR, (), None
        _stage("intent")
        notices: tuple[Notice, ...] = ()
        own = folder is None
        made_temp = False

        def undo() -> None:
            if made_temp and folder is not None:
                with contextlib.suppress(OSError):
                    folder.unlink(temp_name)
            with contextlib.suppress(OSError):
                self._close_intent(intent)

        try:
            if folder is None:
                folder = _Folder.open(base, below[:-1], create=True)
            fd = folder.open_file(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            made_temp = True
            _stage("temp_created")
            try:
                _write_all(fd, data)
                _stage("temp_written")
                if mode is not None and hasattr(os, "fchmod"):
                    os.fchmod(fd, mode)
                _full_fsync(fd)
                _stage("temp_synced")
                if old is not None and not self._copy_metadata_from(folder, leaf, fd):
                    notices = (Notice("fsio.metadata_not_copied", {"path": rel}),)
            finally:
                os.close(fd)
            _stage("metadata")
            now = folder.read(leaf)
            if (None if now is None else now[0]) != old:  # changed by a writer outside the lock
                undo()
                return CONFLICT, (), None
            if folder.fd is None:  # no descriptors (Windows): check links again
                link = paths.link_in_path(self.root, target)
                if link is not None:
                    undo()
                    return ERROR, (), link
            folder.replace(temp_name, leaf)
            _stage("replaced")
            folder.fsync()
            _stage("dir_synced")
        except _LinkFound as exc:
            undo()
            return ERROR, (), exc.link
        except OSError:
            undo()
            return ERROR, (), None
        finally:
            if own and folder is not None:
                folder.close()
        with contextlib.suppress(OSError):
            self._close_intent(intent)
        _stage("intent_closed")
        return WRITTEN, notices, None

    @staticmethod
    def _copy_metadata_from(folder: "_Folder", leaf: str, dest_fd: int) -> bool:
        """Copy the note's user metadata to the open temporary file."""
        if folder.fd is None:
            return copy_metadata(os.path.join(folder.path, leaf), dest_fd)
        try:
            source = folder.open_file(leaf, os.O_RDONLY)
        except FileNotFoundError:
            return False
        try:
            return copy_metadata(source, dest_fd)
        finally:
            os.close(source)

    # --- intent records ----------------------------------------------------
    def _open_intent(self, rel: str, path_in_vault: str, real: str, temp: str,
                     old: Optional[bytes], new: bytes) -> str:
        record = formats.stamp(formats.INTENT_RECORD, {
            "relpath": rel,
            "path": path_in_vault,
            "target": real,
            "temp": temp,
            "old_sha256": _sha(old),
            "new_sha256": _sha(new),
            "created": _utcnow().isoformat(),
            "pid": os.getpid(),
        })
        path = os.path.join(self.workspace.intents_dir, paths.intent_name(secrets.token_hex(8)))
        _atomic_write_file(path, (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
        return path

    @staticmethod
    def _close_intent(path: str) -> None:
        _remove_quietly(path)

    def intent_records(self) -> list[str]:
        """Open intent records (paths), oldest name order."""
        folder = self.workspace.intents_dir
        try:
            names = os.listdir(folder)
        except FileNotFoundError:
            return []
        return [os.path.join(folder, n) for n in sorted(names)
                if paths.is_intent_name(n)]

    def _settle_intents(self) -> tuple[Recovery, ...]:
        """Under the lock no write is in flight, so every record is left over."""
        try:
            records = self.intent_records()
        except OSError:
            return ()
        return tuple(self._settle(path) for path in records)

    def _parse_intent(self, path: str) -> Optional[dict]:
        """The record when it is valid and points into this vault, else None.
        Any failure (bad JSON, deep nesting, wrong types, NUL...) is None."""
        try:
            return self._parse_intent_unsafe(path)
        except Exception:
            return None

    def _parse_intent_unsafe(self, path: str) -> Optional[dict]:
        with open(path, "rb") as handle:
            doc = json.loads(handle.read().decode("utf-8"))
        if not isinstance(doc, dict):
            return None
        if formats.check(formats.INTENT_RECORD, doc) != formats.OK:
            return None
        where, target, temp = doc.get("path"), doc.get("target"), doc.get("temp")
        old, new = doc.get("old_sha256"), doc.get("new_sha256")
        if not (isinstance(where, str) and isinstance(target, str) and isinstance(temp, str)
                and isinstance(new, str) and (old is None or isinstance(old, str))):
            return None
        if not (os.path.isabs(where) and os.path.isabs(target)) or not _is_our_temp(temp, target):
            return None
        try:
            paths.to_vault_relpath(self.root, where)
        except ValueError:
            return None  # never touch files outside this vault
        if target != where and target != os.path.realpath(where):
            return None
        if any("\x00" in value for value in (where, target, temp)):
            return None
        if not paths.resolves_inside(self.root, target):
            return None  # through a link that leads outside
        return doc

    def _set_aside(self, path: str) -> Recovery:
        name = os.path.basename(path)
        notice = Notice("fsio.intent_corrupt", {"name": name})
        try:
            os.replace(path, paths.set_aside_path(path))
            return Recovery(name, SET_ASIDE, notice=notice)
        except Exception:
            return Recovery(name, STUCK, notice=Notice("fsio.intent_stuck", {"name": name}))

    def _settle(self, path: str) -> Recovery:
        name = os.path.basename(path)
        doc = self._parse_intent(path)
        if doc is None:
            return self._set_aside(path)
        rel = doc.get("relpath") if isinstance(doc.get("relpath"), str) else ""
        target, temp = doc["target"], doc["temp"]
        try:
            current: Optional[str] = _sha(_read_bytes(target))
            readable = True
        except Exception:
            current, readable = None, False
        try:
            _remove_quietly(temp)
            if readable and current == doc["new_sha256"]:
                outcome, notice = COMPLETED, None
            elif readable and current == doc["old_sha256"]:
                outcome, notice = ROLLED_BACK, None
            else:
                outcome, notice = DIVERGED, Notice("fsio.intent_diverged", {"path": rel})
            os.remove(path)
        except Exception:  # OSError or anything unexpected
            with contextlib.suppress(Exception):
                self._set_aside(path)  # best effort; the record must not block writes
            return Recovery(name, STUCK, rel, Notice("fsio.intent_stuck", {"name": name}))
        return Recovery(name, outcome, rel, notice)



# ===========================================================================
# folders the system owns (the installed engine and the managed
# files). Same rules as the gate: under the vault
# lock, inside the vault, through no link.
# ===========================================================================
def _vault_target(gate: Gate, relpath: str) -> tuple[str, str, Optional[str]]:
    """(stored path, file-system path, link on the way or None).
    ValueError for an invalid path."""
    rel, target = gate.resolve(relpath)
    link = paths.link_in_path(gate.root, target)
    if link is None and paths.below_root(gate.root, target) is None:
        link = rel
    return rel, target, link


def write_tree(gate: Gate, relpath: str, files: "dict[str, bytes]") -> WriteResult:
    """Make the folder ``relpath`` with ``files`` (path below the folder,
    ``/`` separated -> bytes) in one step: everything is written and synced
    in a hidden temporary folder beside it, which is then renamed into place.
    The folder appears whole or not at all. An existing folder is never
    written over (CONFLICT, ``fsio.already_exists``). Under the vault lock."""
    try:
        rel, target, link = _vault_target(gate, relpath)
        names = {name: paths.normalize_relpath(name) for name in files}
    except ValueError:
        return WriteResult(ERROR, "", str(relpath), notice=Notice("fsio.invalid_path", {"path": str(relpath)}))
    if link is not None:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}))
    failed = WriteResult(ERROR, rel, target, notice=Notice("fsio.write_failed", {"path": rel}))
    try:
        with gate.locked():
            if os.path.lexists(target):
                return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.already_exists", {"path": rel}))
            parent = os.path.dirname(target)
            os.makedirs(parent, exist_ok=True)
            if paths.link_in_path(gate.root, parent) is not None:
                return WriteResult(ERROR, rel, target,
                                   notice=Notice("fsio.link_in_path", {"path": rel, "link": rel}))
            temp = _temp_path(parent)
            os.mkdir(temp)
            try:
                for name, data in files.items():
                    path = os.path.join(temp, *names[name].split("/"))
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _NEW_FILE_MODE)
                    try:
                        _write_all(fd, bytes(data))
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                for folder, _dirs, _files in os.walk(temp, topdown=False):
                    _fsync_dir(folder)
                os.rename(temp, target)
            except BaseException:
                _remove_tree_quietly(temp)
                raise
            _fsync_dir(parent)
    except Busy:
        return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
    except OSError:
        return failed
    return WriteResult(WRITTEN, rel, target)


def move(gate: Gate, source: str, dest: str) -> WriteResult:
    """Give the file or folder ``source`` of the vault the stored path
    ``dest`` in one rename (a role whose name changed). Never over an
    existing path (CONFLICT, ``fsio.already_exists``); a missing source is
    UNCHANGED; a link on either way (``source`` itself included) refuses it.
    Under the vault lock. The result's path is ``dest``."""
    try:
        src_rel, src, src_link = _vault_target(gate, source)
        rel, target, link = _vault_target(gate, dest)
    except ValueError:
        return WriteResult(ERROR, "", str(dest), notice=Notice("fsio.invalid_path", {"path": str(dest)}))
    for found, where in ((src_link, src_rel), (link, rel)):
        if found is not None:
            return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": where, "link": found}))
    try:
        with gate.locked():
            if not os.path.lexists(src):
                return WriteResult(UNCHANGED, rel, target)
            if os.path.lexists(target):
                return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.already_exists", {"path": rel}))
            parent = os.path.dirname(target)
            os.makedirs(parent, exist_ok=True)
            if "/" in rel and paths.link_in_path(gate.root, parent) is not None:  # the root itself is no link
                return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": rel}))
            os.rename(src, target)
            _fsync_dir(parent)
            if os.path.dirname(src) != parent:
                _fsync_dir(os.path.dirname(src))
    except Busy:
        return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
    except OSError:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.write_failed", {"path": rel}))
    return WriteResult(WRITTEN, rel, target)


def _remove_tree_quietly(path: str) -> None:
    with contextlib.suppress(OSError):
        _remove_tree(path)


def _remove_tree(path: str) -> None:
    """Remove a folder and what is in it; a link inside is removed itself,
    never followed."""
    for folder, dirs, files in os.walk(path, topdown=False, followlinks=False):
        for name in files:
            os.remove(os.path.join(folder, name))
        for name in dirs:
            full = os.path.join(folder, name)
            if os.path.islink(full):
                os.remove(full)
            else:
                os.rmdir(full)
    os.rmdir(path)


def remove_tree(gate: Gate, relpath: str) -> WriteResult:
    """Remove the folder ``relpath`` of the vault with everything in it (the
    managed engine folder). For folders the system owns only; notes are
    never removed this way. WRITTEN when removed, UNCHANGED when missing;
    a link on the way (the folder itself included) refuses it."""
    try:
        rel, target, link = _vault_target(gate, relpath)
    except ValueError:
        return WriteResult(ERROR, "", str(relpath), notice=Notice("fsio.invalid_path", {"path": str(relpath)}))
    if link is not None:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}))
    try:
        with gate.locked():
            if not os.path.lexists(target):
                return WriteResult(UNCHANGED, rel, target)
            if not os.path.isdir(target):
                return WriteResult(ERROR, rel, target, notice=Notice("fsio.remove_failed", {"path": rel}))
            _remove_tree(target)
            _fsync_dir(os.path.dirname(target))
    except Busy:
        return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
    except OSError:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.remove_failed", {"path": rel}))
    return WriteResult(WRITTEN, rel, target)


def remove_empty_folders(gate: Gate, relpath: str, *, keep: "tuple[str, ...]" = ()) -> list[str]:
    """Remove the folder ``relpath`` if it is empty, then each parent that
    became empty, up to the vault root (never the root itself, never a
    stored path in ``keep``). Returns the stored paths removed. Best effort,
    under the vault lock; a link on the way stops it."""
    removed: list[str] = []
    try:
        rel = paths.normalize_relpath(relpath)
    except ValueError:
        return removed
    kept = {paths.normalize_relpath(k).casefold() for k in keep}
    with gate.locked():
        while rel and rel.casefold() not in kept:
            try:
                _rel, target, link = _vault_target(gate, rel)
            except ValueError:
                break
            if link is not None or not os.path.isdir(target):
                break
            try:
                os.rmdir(target)
            except OSError:  # not empty, or cannot
                break
            _fsync_dir(os.path.dirname(target))
            removed.append(rel)
            rel = rel.rpartition("/")[0]
    return removed


def clear_workspace(workspace: paths.Workspace) -> bool:
    """Remove the workspace's content (removal: the machine area),
    keeping the vault lock file (never deleted)
    and the folder that holds it. True when something was removed. OSError
    when a removal fails."""
    root = workspace.root
    if not os.path.isdir(root) or os.path.islink(root):
        return False
    keep = os.path.abspath(workspace.lock_file)
    changed = False
    with os.scandir(root) as entries:
        items = sorted(entry.path for entry in entries)
    for path in items:
        if os.path.abspath(path) == keep:
            continue
        if os.path.isdir(path) and not os.path.islink(path):
            _remove_tree(path)
        else:
            os.remove(path)
        changed = True
    return changed


def copy_workspace(source: paths.Workspace, dest: paths.Workspace, *, skip: "tuple[str, ...]" = ()) -> list[str]:
    """Copy the files of one workspace into another (a moved vault takes
    over its old data, only with the user's consent). ``skip``: names
    of top-level entries left out (the lock, the interpreter record...).
    Existing files of ``dest`` are written over. Returns the copied paths
    relative to the workspace. OSError when a copy fails."""
    copied: list[str] = []
    if not os.path.isdir(source.root):
        return copied
    for folder, dirs, files in os.walk(source.root, followlinks=False):
        rel_folder = os.path.relpath(folder, source.root)
        if rel_folder == ".":
            dirs[:] = sorted(d for d in dirs if d not in skip)
            files = [f for f in files if f not in skip]
        for name in sorted(files):
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            rel = os.path.normpath(os.path.join(rel_folder, name))
            with open(path, "rb") as handle:
                data = handle.read()
            write_workspace_file(dest, os.path.join(dest.root, rel), data)
            copied.append(rel.replace(os.sep, "/"))
    return copied


# ===========================================================================
# upgrade side
# ===========================================================================
def remove_workspace_tree(workspace: paths.Workspace, path: str) -> bool:
    """Remove a folder of the workspace with what is in it (a plan's staging
    folder). A link inside is removed itself, never followed. True when
    something was removed, False when nothing was there. ValueError if
    ``path`` is not inside the workspace; OSError when a removal fails."""
    target = os.path.abspath(path)
    if not _inside(workspace.root, target):
        raise ValueError("path is not inside the workspace")
    if not os.path.lexists(target):
        return False
    if os.path.islink(target) or not os.path.isdir(target):
        os.remove(target)
        return True
    for folder, dirs, files in os.walk(target, topdown=False, followlinks=False):
        for name in files:
            os.remove(os.path.join(folder, name))
        for name in dirs:
            full = os.path.join(folder, name)
            if os.path.islink(full):
                os.remove(full)
            else:
                os.rmdir(full)
    os.rmdir(target)
    return True


def set_executable(gate: Gate, path: str) -> WriteResult:
    """Let a vault file the system owns be run (the update shortcut): the execute bits follow the read bits.
    Under the vault lock, through no link. WRITTEN when the mode changed,
    UNCHANGED when it was already so; ERROR otherwise."""
    try:
        rel, target = gate.resolve(path)
    except ValueError:
        return WriteResult(ERROR, "", str(path), notice=Notice("fsio.invalid_path", {"path": str(path)}))
    link = paths.link_in_path(gate.root, target)
    if link is None and paths.below_root(gate.root, target) is None:
        link = rel
    if link is not None:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.link_in_path", {"path": rel, "link": link}))
    try:
        with gate.locked():
            mode = os.lstat(target).st_mode
            wanted = mode | ((mode & 0o444) >> 2)
            if wanted == mode:
                return WriteResult(UNCHANGED, rel, target)
            os.chmod(target, wanted & 0o7777)
    except Busy:
        return WriteResult(CONFLICT, rel, target, notice=Notice("fsio.busy", {"path": rel}))
    except OSError:
        return WriteResult(ERROR, rel, target, notice=Notice("fsio.write_failed", {"path": rel}))
    return WriteResult(WRITTEN, rel, target)
