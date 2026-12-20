"""Search index (layer 2).

The index is a cache of the vault, kept in the workspace (``paths``): an
SQLite database (standard library) whose format version is
``formats.INDEX_DB``. Nothing in it is not in the vault: when it is
missing, damaged, of another format or
built with other language rules it is rebuilt from the notes.

What enters: Markdown files (``.md``, ``.markdown``) of the
vault. Left out: hidden files and folders (the system folder and Obsidian's
are hidden), the skip list of temporary/trash/agent folders (``settings``),
folders the user excluded, sensitive folders (language unit list plus the
user's additions and removals), the receipts folder, the archive folder, and
sync conflict copies (reported). Links that stay inside the vault are
followed; links that lead out are not (counted).

Reading rules:

* byte-order mark, line endings: normalised by ``fsio.read_text``;
* a field that cannot be read: skipped, the body is indexed, the warning is
  kept (``metadata_warnings``);
* visibility field unreadable or unknown: the note is **private**; private
  notes keep only a row (path, counts), never their text or terms;
* a file that cannot be read: not "deleted"; its old entry stays but is
  never delivered, and it is reported with its reason;
* no date field: the file's change time;
* two notes with the same stable id: both kept, reported;
* a cloud file whose content is not on this machine (macOS ``SF_DATALESS``,
  Windows recall/offline attributes, read with ``lstat``/``stat`` only) is
  never opened: skipped and counted. An unchanged one keeps its entry.

Refresh: one at a time (``index.lock`` tried without waiting: a second
request returns BUSY at once). A file whose change time and size
are the stored ones is not read; when they differ the file is read and its
fingerprint decides whether it is indexed again. A refresh may get a time
budget: it commits in batches and stops when the budget is spent (PARTIAL);
the next refresh carries on where it stopped. Search asks :meth:`Index.current`
before delivering a section, so a note changed after it was indexed is not
delivered until it is refreshed.

Problems carry message keys (``index.*``, ``fsio.unreadable_*``); the
Italian text lives in ``engine.lang``.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
import sqlite3
import stat as _stat
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, NamedTuple, Optional, Sequence

from engine import formats, fsio, lang, mdfile, paths, settings
from engine.clients import spec as clients
from engine.lang import vault_words
from engine.lang.base import LanguageUnit
from engine.settings import Notice

# --- what a file is ---------------------------------------------------------
MARKDOWN_SUFFIXES = (".md", ".markdown")
SF_DATALESS = fsio.SF_DATALESS  # macOS st_flags: content not on this machine
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_OFFLINE = fsio.FILE_ATTRIBUTE_OFFLINE
FILE_ATTRIBUTE_RECALL_ON_OPEN = fsio.FILE_ATTRIBUTE_RECALL_ON_OPEN
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = fsio.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

# --- note states -----------------------------------------
LIVE = vault_words.STATUS_LIVE
ARCHIVED = vault_words.STATUS_ARCHIVED
RETIRED = vault_words.STATUS_RETIRED

PUBLIC = vault_words.VISIBILITY_PUBLIC
INTERNAL = vault_words.VISIBILITY_INTERNAL
ARCHIVE = vault_words.VISIBILITY_ARCHIVE
PRIVATE = vault_words.VISIBILITY_PRIVATE
AUTO_VISIBLE = (PUBLIC, INTERNAL)  # automatic context and search

# --- refresh results -----------------------------------------------------------
DONE = "done"
PARTIAL = "partial"
BUSY = "busy"
ERROR = "error"

# --- problems found by a walk (kept in the ``problems`` table) ---------------
P_CLOUD = "cloud"
P_CONFLICT_COPY = "conflict_copy"
P_LINK_OUTSIDE = "link_outside"
P_SENSITIVE = "sensitive_folder"
P_FOLDER_UNREADABLE = "folder_unreadable"
P_EXCLUDED_INVALID = "excluded_invalid"  # an excluded_folders entry naming nothing inside the vault

# Front matter notices that count as metadata warnings.
_META_WARNINGS = frozenset({mdfile.W_FRONT_UNCLOSED, mdfile.W_FRONT_UNREADABLE,
                            mdfile.W_FIELD_UNREADABLE, mdfile.W_LINE_UNREADABLE,
                            mdfile.W_FIELD_DUPLICATE, mdfile.W_FRONT_LOOKALIKE})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files(
    id INTEGER PRIMARY KEY,
    relpath TEXT NOT NULL UNIQUE,
    fspath TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL DEFAULT 0,
    inode INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT,
    pending INTEGER NOT NULL DEFAULT 0,
    unreadable TEXT,
    title TEXT,
    aliases TEXT NOT NULL DEFAULT '[]',
    visibility TEXT NOT NULL,
    private_suspect INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    status_conflict INTEGER NOT NULL DEFAULT 0,
    stable_id TEXT,
    note_date TEXT,
    date_source TEXT,
    warnings TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS units(
    id INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL,
    ord INTEGER NOT NULL,
    heading TEXT,
    parents TEXT NOT NULL DEFAULT '[]',
    headings TEXT NOT NULL DEFAULT '[]',
    marks TEXT NOT NULL DEFAULT '[]',
    level INTEGER NOT NULL,
    line INTEGER NOT NULL,
    text TEXT NOT NULL,
    length INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS units_file ON units(file_id);
CREATE TABLE IF NOT EXISTS postings(
    term TEXT NOT NULL,
    unit_id INTEGER NOT NULL,
    body INTEGER NOT NULL,
    heading INTEGER NOT NULL,
    PRIMARY KEY(term, unit_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_unit ON postings(unit_id);
CREATE TABLE IF NOT EXISTS title_terms(
    term TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    PRIMARY KEY(term, file_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS title_terms_file ON title_terms(file_id);
CREATE TABLE IF NOT EXISTS problems(kind TEXT NOT NULL, relpath TEXT NOT NULL);
"""

_META_FORMAT = formats.VERSION_FIELD  # meta key; the value is formats.INDEX_DB.version
_META_SIGNATURE = "language_signature"
_META_LAST_REFRESH = "last_refresh"
_META_COMPLETE = "complete"


# ===========================================================================
# language analysis (shared by indexing and searching)
# ===========================================================================
# Words used only to fingerprint the language rules: an index built with
# other stems or stop words is rebuilt.
_PROBE_WORDS = ("configurazioni", "organizzate", "running", "notes", "the", "della", "studies")


class Analyzer:
    """Search terms of a text under every search language.

    A term is ``<language code>:<stem>``: a query interpreted in one language
    is matched against the same language's terms of the notes. A word that
    is a stop word in any search language is dropped in every reading (notes
    and queries carry no language mark, so an Italian "e la" must not become
    two English words). Stems are cached per word.
    """

    def __init__(self, languages: Sequence[LanguageUnit]):
        self.languages = tuple(languages)
        stop = frozenset().union(*(unit.stopwords() for unit in self.languages))
        self._stop = {unit.code: stop for unit in self.languages}
        self._cache: dict[str, dict[str, str]] = {unit.code: {} for unit in self.languages}

    def _stem(self, unit: LanguageUnit, word: str) -> str:
        cache = self._cache[unit.code]
        stem = cache.get(word)
        if stem is None:
            stem = cache[word] = unit.stem(word)
        return stem

    def words(self, unit: LanguageUnit, text: str) -> list[str]:
        """Terms of ``text`` in one language, in order (duplicates kept)."""
        stop = self._stop[unit.code]
        prefix = unit.code + ":"
        return [prefix + self._stem(unit, word) for word in unit.tokenize(text) if word not in stop]

    def counts(self, text: str) -> dict[str, int]:
        """Every language's terms of ``text`` with their counts."""
        out: dict[str, int] = {}
        if not text:
            return out
        for unit in self.languages:
            for term in self.words(unit, text):
                out[term] = out.get(term, 0) + 1
        return out

    def interpretations(self, text: str) -> list[tuple[str, ...]]:
        """The query read in each language: distinct terms in order. Empty
        readings (only stop words) are left out."""
        out = []
        for unit in self.languages:
            terms = tuple(dict.fromkeys(self.words(unit, text)))
            if terms:
                out.append(terms)
        return out

    def signature(self) -> str:
        """Fingerprint of the language rules the terms depend on."""
        digest = hashlib.sha256()
        for unit in self.languages:
            digest.update(unit.code.encode("utf-8") + b"\0")
            digest.update("\0".join(sorted(self._stop[unit.code])).encode("utf-8") + b"\0")
            digest.update("\0".join(self._stem(unit, w) for w in _PROBE_WORDS).encode("utf-8") + b"\0")
        return digest.hexdigest()


# ===========================================================================
# what a note is (visibility, state)
# ===========================================================================
# The meaning of a note (visibility, state) is one definition in ``mdfile``
# (moved there so that the opening can read it without this
# module and its database).
_canonical = mdfile.canonical_value
classify_visibility = mdfile.classify_visibility
in_archive_folder = mdfile.in_archive_folder
classify_state = mdfile.classify_state


def _note_date(doc: mdfile.Document, mtime_ns: int) -> tuple[str, str]:
    read = mdfile.read_field(doc, mdfile.DATE_FIELDS)
    text = (read.text or "").strip() if read.readable else ""
    if text:
        try:
            return _dt.date.fromisoformat(text.split("T")[0].split(" ")[0]).isoformat(), "meta"
        except ValueError:
            pass
    when = _dt.datetime.fromtimestamp(mtime_ns / 1e9)
    return when.date().isoformat(), "mtime"


# ===========================================================================
# file-system helpers
# ===========================================================================
is_dataless = fsio.is_dataless  # one definition: the opening uses it too


def _is_hidden(name: str, st) -> bool:
    return name.startswith(".") or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_HIDDEN)


is_conflict_copy = mdfile.is_conflict_copy  # one definition


# The instruction files at the vault root (the shared one and each client's
# own): they hold the managed block and the user's instructions to the
# agent, not vault data; the index leaves them out whole (owner decision,
# 2026-12-09).
_INSTRUCTION_FILES = frozenset(name.casefold() for name in
                               [clients.SHARED_INSTRUCTION_FILE]
                               + [c.own_instruction_file for c in clients.CLIENTS.values() if c.own_instruction_file])


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _folded_path(relpath: str) -> str:
    return _nfc(relpath).casefold()


# ===========================================================================
# results
# ===========================================================================
@dataclass(frozen=True)
class FileRow:
    id: int
    relpath: str
    fspath: str  # the path below the vault as spelled on disk (NFD names stay NFD)
    stamp: tuple[int, int, int, int]  # see _stamp
    title: Optional[str]
    aliases: tuple[str, ...]
    visibility: str
    state: str
    status_conflict: bool
    note_date: Optional[str]
    pending: bool
    unreadable: Optional[str]


@dataclass(frozen=True)
class UnitRow:
    id: int
    file_id: int
    ord: int
    heading: Optional[str]
    parents: tuple[str, ...]  # headings of the enclosing sections, outermost first
    headings: tuple[str, ...]  # every section heading the piece holds or starts in
    level: int
    line: int
    length: int


@dataclass(frozen=True)
class Stats:
    """Counts and names for the health report. Private notes
    appear only by path in ``private_suspect``; never their content."""

    files: int = 0
    units: int = 0
    last_refresh: Optional[str] = None
    complete: bool = False
    cloud_skipped: tuple[str, ...] = ()
    unreadable: tuple[tuple[str, str], ...] = ()
    private_suspect: tuple[str, ...] = ()
    duplicate_ids: tuple[tuple[str, tuple[str, ...]], ...] = ()
    sensitive_folders: tuple[str, ...] = ()
    conflict_copies: tuple[str, ...] = ()
    links_outside: tuple[str, ...] = ()
    metadata_warnings: tuple[str, ...] = ()
    status_conflicts: tuple[str, ...] = ()
    pending: tuple[str, ...] = ()
    folders_unreadable: tuple[str, ...] = ()
    excluded_invalid: tuple[str, ...] = ()
    usable: bool = False  # an index was there to read (False: no index yet, or one to rebuild)

    def notices(self) -> tuple[Notice, ...]:
        out: list[Notice] = []
        if self.cloud_skipped:
            out.append(Notice("index.cloud_skipped", {"count": len(self.cloud_skipped)}))
        for path, reason in self.unreadable:
            out.append(Notice("fsio.unreadable_" + reason, {"path": path}))
        for path in self.private_suspect:
            out.append(Notice("index.private_suspect", {"path": path}))
        for ident, where in self.duplicate_ids:
            out.append(Notice("index.duplicate_id", {"id": ident, "paths": ", ".join(where)}))
        for path in self.conflict_copies:
            out.append(Notice("index.conflict_copy", {"path": path}))
        if self.links_outside:
            out.append(Notice("index.links_outside", {"count": len(self.links_outside)}))
        for path in self.metadata_warnings:
            out.append(Notice("index.metadata_warning", {"path": path}))
        for path in self.status_conflicts:
            out.append(Notice("index.status_conflict", {"path": path}))
        for path in self.sensitive_folders:
            out.append(Notice("index.sensitive_folder", {"path": path}))
        for path in self.folders_unreadable:
            out.append(Notice("index.folder_unreadable", {"path": path}))
        for entry in self.excluded_invalid:
            out.append(Notice("index.excluded_invalid", {"path": entry}))
        return tuple(out)


@dataclass(frozen=True)
class RefreshReport:
    status: str
    full: bool = False
    scanned: int = 0
    read: int = 0
    unchanged: int = 0
    removed: int = 0
    remaining: int = 0
    seconds: float = 0.0
    notice: Optional[Notice] = None


def _stamp(st) -> tuple[int, int, int, int]:
    """What identifies a file version without reading it: change time,
    size, status-change time and inode. The status-change time catches a
    rewrite that kept the change time and size (``touch -r``, ``cp -p``)."""
    return st.st_mtime_ns, st.st_size, getattr(st, "st_ctime_ns", 0), getattr(st, "st_ino", 0)


def _same_version(stored: tuple[int, int, int, int], st) -> bool:
    now = _stamp(st)
    if is_dataless(st):  # evicting a cloud file changes its status time, not its content
        return stored[:2] == now[:2]
    return stored == now


class _Stored(NamedTuple):
    id: int
    relpath: str
    mtime_ns: int
    size: int
    ctime_ns: int
    inode: int
    fingerprint: Optional[str]
    pending: int
    unreadable: Optional[str]


@dataclass
class _Walk:
    candidates: list = field(default_factory=list)  # (relpath, abspath, stat)
    problems: list = field(default_factory=list)  # (kind, relpath)


# ===========================================================================
# the index
# ===========================================================================
class Index:
    """The search index of one vault.

    ``lstat``/``stat``/``reader`` are the file-system calls (tests replace
    them to imitate cloud files and to watch what is opened).
    """

    def __init__(self, vault: str, *, workspace: Optional[paths.Workspace] = None,
                 loaded: Optional[settings.Loaded] = None,
                 languages: Optional[Sequence[LanguageUnit]] = None,
                 lstat: Callable = os.lstat, stat: Callable = os.stat,
                 reader: Callable[[str], fsio.TextFile] = fsio.read_text,
                 clock: Callable[[], float] = time.monotonic):
        self.vault = os.path.abspath(vault)
        self.workspace = workspace if workspace is not None else paths.workspace_for(self.vault)
        self.settings = loaded if loaded is not None else settings.load_for(self.vault, self.workspace)
        self.analyzer = Analyzer(lang.SEARCH_LANGUAGES if languages is None else languages)
        self._lstat, self._stat, self._reader, self._clock = lstat, stat, reader, clock
        self._fold = paths.is_case_insensitive(os.path.realpath(self.vault))
        self._read_conn: Optional[sqlite3.Connection] = None
        self._read_checked = False
        self._avg_length: Optional[float] = None
        self._unit_count: Optional[int] = None

    # --- connections -----------------------------------------------------------
    def close(self) -> None:
        if self._read_conn is not None:
            self._read_conn.close()
        self._read_conn, self._read_checked = None, False
        self._avg_length = self._unit_count = None

    def __enter__(self) -> "Index":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.workspace.index_db, isolation_level=None, timeout=1)
        conn.execute("PRAGMA secure_delete=ON")  # removed text is overwritten, not left in free pages
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _meta(self, conn: sqlite3.Connection) -> dict[str, str]:
        return dict(conn.execute("SELECT key, value FROM meta").fetchall())

    def _usable(self, meta: Mapping[str, str]) -> bool:
        try:
            version = int(meta.get(_META_FORMAT, ""))
        except ValueError:
            return False
        return formats.check(formats.INDEX_DB, {formats.VERSION_FIELD: version}) == formats.OK

    def _reader_conn(self) -> Optional[sqlite3.Connection]:
        """Connection for searching; None when there is no usable index
        (missing, damaged, other format, other language rules)."""
        if self._read_checked:
            return self._read_conn
        self._read_checked = True
        if not os.path.exists(self.workspace.index_db):
            return None
        try:
            conn = self._connect()
            meta = self._meta(conn)
        except sqlite3.Error:
            return None
        if not self._usable(meta) or meta.get(_META_SIGNATURE) != self.analyzer.signature():
            conn.close()
            return None
        self._read_conn = conn
        return conn

    def _drop(self) -> None:
        self.close()
        for path in self.workspace.index_db_files:
            fsio.remove_workspace_file(self.workspace, path)

    def _writer_conn(self) -> sqlite3.Connection:
        """Open (or rebuild) the database for a refresh."""
        signature = self.analyzer.signature()
        for attempt in range(2):
            try:
                conn = self._connect()
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "meta" in tables:
                    meta = self._meta(conn)
                    if not self._usable(meta):
                        raise sqlite3.DatabaseError("index of another format")
                conn.executescript(_SCHEMA)
                meta = self._meta(conn)
                if _META_FORMAT not in meta:
                    conn.execute("INSERT INTO meta VALUES (?, ?)", (_META_FORMAT, str(formats.INDEX_DB.version)))
                if meta.get(_META_SIGNATURE) != signature:
                    conn.executescript("DELETE FROM postings; DELETE FROM title_terms; DELETE FROM units;"
                                       "DELETE FROM files; DELETE FROM problems;")
                    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (_META_SIGNATURE, signature))
                    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (_META_COMPLETE, "0"))
                return conn
            except sqlite3.OperationalError:
                # locked, busy, disk full...: not a damaged index; never delete it for that
                with contextlib.suppress(Exception):
                    conn.close()
                raise
            except sqlite3.DatabaseError:
                if attempt:
                    raise
                with contextlib.suppress(Exception):
                    conn.close()
                self._drop()  # damaged or foreign: the vault holds everything, rebuild
        raise AssertionError("unreachable")

    # --- walking the vault -------------------------------------------------------
    def _excluded_paths(self, walk: _Walk) -> list[str]:
        """The user's excluded folders as folded in-vault paths. Absolute
        paths inside the vault and ``./`` prefixes are accepted; an entry
        that names nothing inside the vault is reported, not silently
        ignored."""
        out = []
        for entry in self.settings.values["excluded_folders"]:
            text = entry.strip()
            if os.path.isabs(text):
                try:
                    text = paths.to_vault_relpath(self.vault, text, case_insensitive=self._fold)
                except ValueError:
                    walk.problems.append((P_EXCLUDED_INVALID, _nfc(entry)))
                    continue
            parts = [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]
            if not parts or ".." in parts:
                walk.problems.append((P_EXCLUDED_INVALID, _nfc(entry)))
                continue
            out.append(_folded_path("/".join(parts)))
        return out

    def _folder_rule(self, name: str, relpath: str, excluded: list[str]) -> Optional[str]:
        """Why the folder ``relpath`` (last component ``name``) is left out:
        None, ``skip`` or P_SENSITIVE."""
        values = self.settings.values
        if name.startswith(".") or lang.fold(name) in {lang.fold(n) for n in values["index_skip_folders"]}:
            return "skip"
        key = _folded_path(relpath)
        roles = {_folded_path(paths.ROLES["receipts_dir"]), _folded_path(paths.ROLES["archive_dir"])}
        if key in roles or any(key == cut or key.startswith(cut + "/") for cut in excluded):
            return "skip"
        if lang.is_sensitive_folder(name, values["sensitive_folders_add"], values["sensitive_folders_remove"]):
            return P_SENSITIVE
        return None

    def _path_rule(self, relpath: str, excluded: list[str], *, folder: bool) -> Optional[str]:
        """The folder rules applied to every folder on ``relpath`` (the last
        component too when it is a folder). Used for a link's target: what a
        link reaches is judged by where it really is."""
        parts = relpath.split("/")
        folders = parts if folder else parts[:-1]
        if not folder and parts[-1].startswith("."):
            return "skip"
        for depth in range(len(folders)):
            rule = self._folder_rule(folders[depth], "/".join(parts[:depth + 1]), excluded)
            if rule:
                return rule
        return None

    def _walk(self) -> _Walk:
        walk = _Walk()
        excluded = self._excluded_paths(walk)
        seen: set = set()
        try:
            root_st = os.stat(self.vault)
            seen.add((root_st.st_dev, root_st.st_ino))
        except OSError:
            return walk
        # (folder, path below the vault as spelled on disk, where it really is)
        stack: list[tuple[str, str, str]] = [(self.vault, "", "")]
        while stack:
            folder, raw, real = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    names = sorted(entry.name for entry in entries)
            except OSError:
                if raw:
                    walk.problems.append((P_FOLDER_UNREADABLE, _nfc(raw)))
                continue
            subfolders: list[tuple[str, str, str]] = []
            for name in names:
                child = os.path.join(folder, name)
                child_raw = raw + "/" + name if raw else name
                child_rel = _nfc(child_raw)
                child_real = _nfc(real + "/" + name if real else name)
                try:
                    lst = self._lstat(child)
                except OSError:
                    continue
                if _is_hidden(name, lst):
                    continue
                st = lst
                link = paths.is_link_stat(lst)
                if link:
                    if not paths.resolves_inside(self.vault, child, case_insensitive=self._fold):
                        walk.problems.append((P_LINK_OUTSIDE, child_rel))
                        continue
                    try:
                        st = self._stat(child)
                        child_real = paths.to_vault_relpath(self.vault, os.path.realpath(child),
                                                            case_insensitive=self._fold)
                    except (OSError, ValueError):
                        continue
                if _stat.S_ISDIR(st.st_mode):
                    rule = (self._folder_rule(name, child_rel, excluded)
                            or self._path_rule(child_real, excluded, folder=True))
                    if rule:
                        if rule == P_SENSITIVE:
                            walk.problems.append((P_SENSITIVE, child_rel))
                        continue
                    key = (st.st_dev, st.st_ino)
                    if not st.st_ino or key not in seen:
                        seen.add(key)
                        subfolders.append((child, child_raw, child_real))
                elif _stat.S_ISREG(st.st_mode) and name.lower().endswith(MARKDOWN_SUFFIXES):
                    if not raw and name.casefold() in _INSTRUCTION_FILES:
                        continue  # the clients' instruction files are not vault data (owner decision)
                    if is_conflict_copy(name):
                        walk.problems.append((P_CONFLICT_COPY, child_rel))
                        continue
                    if link:
                        rule = self._path_rule(child_real, excluded, folder=False)
                        if rule:
                            if rule == P_SENSITIVE:
                                walk.problems.append((P_SENSITIVE, child_rel))
                            continue
                    key = (st.st_dev, st.st_ino)
                    if st.st_ino and key in seen:
                        continue
                    seen.add(key)
                    walk.candidates.append((child_rel, child_raw, st))
            stack.extend(reversed(subfolders))
        return walk

    # --- refresh -------------------------------------------------------------------
    def refresh(self, *, full: bool = False, budget_seconds: Optional[float] = None) -> RefreshReport:
        """Bring the index up to date (``full``: rebuild from nothing).

        Single flight: when another refresh runs, BUSY at once. With
        ``budget_seconds`` the refresh stops after that time (PARTIAL; the
        next one goes on). Never writes to the vault."""
        started = self._clock()
        lock = fsio.VaultLock(self.workspace.index_lock)
        try:
            if not lock.acquire(0):
                return RefreshReport(BUSY, full=full)
        except OSError:
            return RefreshReport(ERROR, full=full, notice=Notice("index.workspace_failed", {}))
        conn = None
        try:
            if full:
                self._drop()
            self.close()
            conn = self._writer_conn()
            return self._refresh(conn, full, started, budget_seconds)
        except (OSError, sqlite3.Error):
            return RefreshReport(ERROR, full=full, notice=Notice("index.workspace_failed", {}))
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
            lock.release()
            self.close()

    def _refresh(self, conn: sqlite3.Connection, full: bool, started: float,
                 budget: Optional[float]) -> RefreshReport:
        walk = self._walk()
        stored = {row.relpath: row for row in map(_Stored._make, conn.execute(
            "SELECT id, relpath, mtime_ns, size, ctime_ns, inode, fingerprint, pending, unreadable"
            " FROM files"))}
        present = {relpath for relpath, _raw, _st in walk.candidates}
        removed = [row.id for path, row in stored.items() if path not in present]
        conn.execute("BEGIN")
        for file_id in removed:
            self._delete_file(conn, file_id)
        cloud: list[str] = []
        read = unchanged = done = 0
        batch = self.settings.values["index_commit_every_files"]
        partial = False
        attempted = 0
        for relpath, raw, st in walk.candidates:
            abspath = os.path.join(self.vault, *raw.split("/"))
            row = stored.get(relpath)
            same = row is not None and _same_version((row.mtime_ns, row.size, row.ctime_ns, row.inode), st)
            if same and not row.pending and row.unreadable is None:
                done += 1
                unchanged += 1
                continue
            # The budget is checked only before work that reads, and after at
            # least one such file: every budgeted refresh makes progress.
            if budget is not None and attempted and self._clock() - started >= budget:
                partial = True
                break
            done += 1
            attempted += 1
            if is_dataless(st):  # never opened
                cloud.append(relpath)
                if row is not None and not same:
                    conn.execute("UPDATE files SET pending = 1 WHERE id = ?", (row.id,))
                continue
            try:
                text_file = self._reader(abspath)
            except FileNotFoundError:
                continue
            except fsio.Unreadable as exc:
                self._mark_unreadable(conn, row, relpath, raw, st, exc.reason)
                continue
            read += 1
            if row is not None and row.fingerprint == text_file.fingerprint and row.unreadable is None:
                conn.execute("UPDATE files SET fspath = ?, mtime_ns = ?, size = ?, ctime_ns = ?, inode = ?,"
                             " pending = 0 WHERE id = ?", (raw,) + _stamp(st) + (row.id,))
            else:
                self._index_file(conn, row.id if row else None, relpath, raw, st, text_file)
            if read % batch == 0:
                conn.execute("COMMIT")
                conn.execute("BEGIN")
        conn.execute("DELETE FROM problems")
        conn.executemany("INSERT INTO problems VALUES (?, ?)",
                         sorted(walk.problems) + [(P_CLOUD, path) for path in cloud])
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (_META_LAST_REFRESH, now))
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (_META_COMPLETE, "0" if partial else "1"))
        conn.execute("COMMIT")
        # Empty the write-ahead log: old page images (text of notes made
        # private or deleted) must not stay beside the database. A reader
        # holding the log open may keep it until the next refresh.
        with contextlib.suppress(sqlite3.Error):
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return RefreshReport(PARTIAL if partial else DONE, full=full, scanned=len(walk.candidates),
                             read=read, unchanged=unchanged, removed=len(removed),
                             remaining=len(walk.candidates) - done, seconds=self._clock() - started)

    def _delete_file(self, conn: sqlite3.Connection, file_id: int) -> None:
        self._clear_content(conn, file_id)
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))

    @staticmethod
    def _clear_content(conn: sqlite3.Connection, file_id: int) -> None:
        conn.execute("DELETE FROM postings WHERE unit_id IN (SELECT id FROM units WHERE file_id = ?)", (file_id,))
        conn.execute("DELETE FROM units WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM title_terms WHERE file_id = ?", (file_id,))

    def _mark_unreadable(self, conn, row, relpath: str, raw: str, st, reason: str) -> None:
        """Not deleted: an old entry stays, flagged, and is never
        delivered; a new file gets a row with the reason."""
        if row is not None:
            conn.execute("UPDATE files SET unreadable = ? WHERE id = ?", (reason, row.id))
            return
        conn.execute("INSERT INTO files(relpath, fspath, mtime_ns, size, ctime_ns, inode, visibility, state,"
                     " unreadable) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (relpath, raw) + _stamp(st) + (PRIVATE, LIVE, reason))

    def _index_file(self, conn: sqlite3.Connection, file_id: Optional[int], relpath: str, raw: str, st,
                    text_file: fsio.TextFile) -> None:
        name = relpath.rsplit("/", 1)[-1]
        stem = name.rsplit(".", 1)[0]
        doc = mdfile.parse(text_file.text, fallback_title=stem)
        visibility, suspect = classify_visibility(doc)
        state, conflict = classify_state(doc, relpath, visibility)
        stable_id = mdfile.read_field(doc, mdfile.ID_FIELDS)
        ident = stable_id.text.strip() if stable_id.readable and stable_id.text else None
        note_date, date_source = _note_date(doc, st.st_mtime_ns)
        warnings = sorted({(n.code, n.line or 0) for n in doc.notices if n.code in _META_WARNINGS})
        private = visibility == PRIVATE
        values = (raw,) + _stamp(st) + (text_file.fingerprint,
                  None if private else doc.title, json.dumps([] if private else list(doc.aliases)),
                  visibility, int(suspect), state, int(conflict), ident, note_date, date_source,
                  json.dumps(warnings))
        if file_id is None:
            cur = conn.execute(
                "INSERT INTO files(fspath, mtime_ns, size, ctime_ns, inode, fingerprint, title, aliases,"
                " visibility, private_suspect, state, status_conflict, stable_id, note_date, date_source,"
                " warnings, relpath) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                values + (relpath,))
            file_id = cur.lastrowid
        else:
            self._clear_content(conn, file_id)
            conn.execute(
                "UPDATE files SET fspath = ?, mtime_ns = ?, size = ?, ctime_ns = ?, inode = ?,"
                " fingerprint = ?, title = ?, aliases = ?,"
                " visibility = ?, private_suspect = ?, state = ?, status_conflict = ?, stable_id = ?,"
                " note_date = ?, date_source = ?, warnings = ?, pending = 0, unreadable = NULL"
                " WHERE id = ?", values + (file_id,))
        if private:  # only the row: never the text or its words
            return
        titles = "\n".join((doc.title, stem) + tuple(doc.aliases))
        conn.executemany("INSERT INTO title_terms VALUES (?, ?)",
                         [(term, file_id) for term in self.analyzer.counts(titles)])
        values = self.settings.values
        for order, piece in enumerate(_pieces(doc, values["chunk_max_chars"], values["chunk_overlap_chars"])):
            cur = conn.execute(
                "INSERT INTO units(file_id, ord, heading, parents, headings, marks, level, line, text, length)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (file_id, order, piece.heading, json.dumps([title for _level, title in piece.parents]),
                 json.dumps(list(piece.headings)), json.dumps(list(piece.marks)), piece.level, piece.line,
                 piece.text, len(piece.body)))
            unit_id = cur.lastrowid
            body_terms = self.analyzer.counts(piece.body)
            # the headings the piece holds and the ones around it (a level-1
            # heading around it is the note's title, counted as title instead)
            around = [title for parent_level, title in piece.parents if parent_level > 1]
            head_terms = self.analyzer.counts("\n".join(list(piece.headings) + around))
            rows = [(term, unit_id, body_terms.get(term, 0), head_terms.get(term, 0))
                    for term in body_terms.keys() | head_terms.keys()]
            conn.executemany("INSERT INTO postings VALUES (?, ?, ?, ?)", rows)

    # --- reading the index (search, health) --------------------------------------
    def available(self) -> bool:
        return self._reader_conn() is not None

    def unit_count(self) -> int:
        if self._unit_count is None:
            conn = self._reader_conn()
            self._unit_count = conn.execute("SELECT count(*) FROM units").fetchone()[0] if conn else 0
        return self._unit_count

    def average_length(self) -> float:
        if self._avg_length is None:
            conn = self._reader_conn()
            value = conn.execute("SELECT avg(length) FROM units").fetchone()[0] if conn else None
            self._avg_length = float(value or 1.0)
        return self._avg_length

    def postings(self, terms: Iterable[str]) -> list[tuple[str, int, int, int]]:
        """(term, unit id, body count, heading count) for every term."""
        conn = self._reader_conn()
        terms = list(dict.fromkeys(terms))
        if conn is None or not terms:
            return []
        out: list = []
        for chunk in _chunks(terms):
            marks = ",".join("?" * len(chunk))
            out += conn.execute(f"SELECT term, unit_id, body, heading FROM postings WHERE term IN ({marks})",
                                chunk).fetchall()
        return out

    def frequencies(self, terms: Iterable[str]) -> dict[str, int]:
        """Number of sections holding each term (absent terms left out)."""
        conn = self._reader_conn()
        terms = list(dict.fromkeys(terms))
        out: dict[str, int] = {}
        if conn is None:
            return out
        for chunk in _chunks(terms):
            marks = ",".join("?" * len(chunk))
            out.update(conn.execute(f"SELECT term, count(*) FROM postings WHERE term IN ({marks}) GROUP BY term",
                                    chunk).fetchall())
        return out

    def title_terms_present(self, terms: Iterable[str]) -> set[str]:
        """The terms found in some title, alias or file name."""
        conn = self._reader_conn()
        terms = list(dict.fromkeys(terms))
        out: set[str] = set()
        if conn is None:
            return out
        for chunk in _chunks(terms):
            marks = ",".join("?" * len(chunk))
            out.update(r[0] for r in conn.execute(
                f"SELECT DISTINCT term FROM title_terms WHERE term IN ({marks})", chunk))
        return out

    def title_matches(self, terms: Iterable[str]) -> list[tuple[str, int]]:
        """(term, file id) for every term found in a title, alias or file name."""
        conn = self._reader_conn()
        terms = list(dict.fromkeys(terms))
        if conn is None or not terms:
            return []
        out: list = []
        for chunk in _chunks(terms):
            marks = ",".join("?" * len(chunk))
            out += conn.execute(f"SELECT term, file_id FROM title_terms WHERE term IN ({marks})", chunk).fetchall()
        return out

    def units(self, unit_ids: Iterable[int]) -> dict[int, UnitRow]:
        conn = self._reader_conn()
        ids = list(dict.fromkeys(unit_ids))
        out: dict[int, UnitRow] = {}
        if conn is None:
            return out
        for chunk in _chunks(ids):
            marks = ",".join("?" * len(chunk))
            for unit_id, file_id, order, heading, parents, headings, level, line, length in conn.execute(
                    f"SELECT id, file_id, ord, heading, parents, headings, level, line, length FROM units"
                    f" WHERE id IN ({marks})", chunk):
                out[unit_id] = UnitRow(unit_id, file_id, order, heading, tuple(json.loads(parents)),
                                       tuple(json.loads(headings)), level, line, length)
        return out

    def first_units(self, file_ids: Iterable[int]) -> dict[int, int]:
        """file id -> id of its first section."""
        conn = self._reader_conn()
        ids = list(dict.fromkeys(file_ids))
        out: dict[int, int] = {}
        if conn is None:
            return out
        for chunk in _chunks(ids):
            marks = ",".join("?" * len(chunk))
            for file_id, unit_id in conn.execute(
                    f"SELECT file_id, id FROM units WHERE file_id IN ({marks}) AND ord = 0", chunk):
                out[file_id] = unit_id
        return out

    def unit_text(self, unit_id: int) -> str:
        return self.unit_content(unit_id)[0]

    def unit_content(self, unit_id: int) -> tuple[str, tuple]:
        """(text, change marks touching it) of a piece; see ``_piece_marks``."""
        conn = self._reader_conn()
        row = conn.execute("SELECT text, marks FROM units WHERE id = ?", (unit_id,)).fetchone() if conn else None
        return (row[0], tuple(tuple(m) for m in json.loads(row[1]))) if row else ("", ())

    def files(self, file_ids: Iterable[int]) -> dict[int, FileRow]:
        conn = self._reader_conn()
        ids = list(dict.fromkeys(file_ids))
        out: dict[int, FileRow] = {}
        if conn is None:
            return out
        for chunk in _chunks(ids):
            marks = ",".join("?" * len(chunk))
            for row in conn.execute(
                    "SELECT id, relpath, fspath, mtime_ns, size, ctime_ns, inode, title, aliases, visibility,"
                    " state, status_conflict, note_date, pending, unreadable FROM files"
                    f" WHERE id IN ({marks})", chunk):
                (file_id, relpath, fspath, mtime_ns, size, ctime_ns, inode, title, aliases, visibility, state,
                 conflict, note_date, pending, unreadable) = row
                out[file_id] = FileRow(file_id, relpath, fspath, (mtime_ns, size, ctime_ns, inode), title,
                                       tuple(json.loads(aliases)), visibility, state, bool(conflict), note_date,
                                       bool(pending), unreadable)
        return out

    def current(self, row: FileRow) -> bool:
        """May this note's sections be delivered? Only when the file is as it
        was indexed (see ``_stamp``), still inside the vault and read without
        trouble (a changed note waits for a refresh). The path
        is the one found on disk, so names with ``:`` or in NFD work."""
        if row.pending or row.unreadable is not None:
            return False
        target = os.path.join(self.vault, *row.fspath.split("/"))
        try:
            st = self._stat(target)
        except (OSError, ValueError):
            return False
        if not _same_version(row.stamp, st):
            return False
        return paths.resolves_inside(self.vault, target, case_insensitive=self._fold)

    def stats(self) -> Stats:
        conn = self._reader_conn()
        if conn is None:
            return Stats()
        meta = self._meta(conn)

        def paths_where(condition: str) -> tuple[str, ...]:
            return tuple(r[0] for r in conn.execute(f"SELECT relpath FROM files WHERE {condition} ORDER BY relpath"))

        problems: dict[str, list[str]] = {}
        for kind, relpath in conn.execute("SELECT kind, relpath FROM problems ORDER BY relpath"):
            problems.setdefault(kind, []).append(relpath)
        duplicates = []
        for ident, in conn.execute("SELECT stable_id FROM files WHERE stable_id IS NOT NULL"
                                   " GROUP BY stable_id HAVING count(*) > 1 ORDER BY stable_id"):
            duplicates.append((ident, tuple(r[0] for r in conn.execute(
                "SELECT relpath FROM files WHERE stable_id = ? ORDER BY relpath", (ident,)))))
        return Stats(
            files=conn.execute("SELECT count(*) FROM files").fetchone()[0],
            units=conn.execute("SELECT count(*) FROM units").fetchone()[0],
            last_refresh=meta.get(_META_LAST_REFRESH),
            complete=meta.get(_META_COMPLETE) == "1",
            cloud_skipped=tuple(problems.get(P_CLOUD, ())),
            unreadable=tuple(conn.execute("SELECT relpath, unreadable FROM files WHERE unreadable IS NOT NULL"
                                          " ORDER BY relpath").fetchall()),
            private_suspect=paths_where("private_suspect = 1"),
            duplicate_ids=tuple(duplicates),
            sensitive_folders=tuple(problems.get(P_SENSITIVE, ())),
            conflict_copies=tuple(problems.get(P_CONFLICT_COPY, ())),
            links_outside=tuple(problems.get(P_LINK_OUTSIDE, ())),
            metadata_warnings=paths_where("warnings != '[]'"),
            status_conflicts=paths_where("status_conflict = 1"),
            pending=paths_where("pending = 1"),
            folders_unreadable=tuple(problems.get(P_FOLDER_UNREADABLE, ())),
            excluded_invalid=tuple(problems.get(P_EXCLUDED_INVALID, ())),
            usable=True,
        )


@dataclass(frozen=True)
class _Piece:
    """One competing unit of a note: about ``chunk_max_chars`` of Markdown."""

    heading: Optional[str]  # the section the piece starts in (None: before the first heading)
    parents: tuple[tuple[int, str], ...]  # (level, title) of the sections around it, outermost first
    level: int
    line: int  # 1-based line of the piece's first line
    text: str  # delivered as is
    body: str  # the text without heading lines (body words)
    headings: tuple[str, ...]  # every section heading the piece holds or starts in
    marks: tuple = ()  # change marks touching the piece, positions relative to it (see _piece_marks)


def _piece_marks(spans: "tuple[mdfile.MarkSpan, ...]", start: int, end: int) -> tuple:
    """The change marks of the whole note that touch ``[start, end)``, as
    stored rows: [kind, date, date text, statement line, own line, old
    statement, new text, start, end (relative, clipped), lead, on heading].
    A piece holding only part of a marked line still carries the mark."""
    rows = []
    for span in spans:
        if span.end <= start or span.start >= end:
            continue
        mark = span.mark
        rows.append([mark.kind, mark.date.isoformat() if mark.date else None, mark.date_text, mark.line,
                     mark.own_line, span.heading if span.heading is not None else mark.statement, mark.new_text,
                     max(span.start, start) - start, min(span.end, end) - start,
                     span.lead if span.start >= start else "", span.heading is not None])
    return tuple(rows)


def _split_long_line(line: str, limit: int) -> list[str]:
    """A line longer than ``limit``, cut at spaces (hard cut when none)."""
    out = []
    while len(line) > limit:
        cut = line.rfind(" ", 0, limit)
        cut = limit if cut <= 0 else cut + 1
        out.append(line[:cut])
        line = line[cut:]
    return out + [line]


def _pieces(doc: mdfile.Document, limit: int, overlap: int) -> list[_Piece]:
    """Cut the note body into pieces of at most ``limit`` characters
    (product owner decision, 2026-12-09). A note that fits is one piece.
    Otherwise a piece ends before a heading when it can, else at a blank
    line, else at a line end; the next piece repeats about ``overlap``
    characters (not across a heading). A statement and its change mark on
    the next line(s) are never split."""
    body_start = doc.body_start
    raw_lines = doc.text[body_start:].split("\n")
    lines: list[tuple[int, str]] = []  # (offset, text with its "\n")
    offset = body_start
    for number, raw in enumerate(raw_lines):
        full = raw + ("\n" if number < len(raw_lines) - 1 else "")
        for part in _split_long_line(full, limit * 3 // 4):  # boundaries: number-ok (room for a heading)
            lines.append((offset, part))
            offset += len(part)
    lines = [item for item in lines if item[1]]
    if not lines:
        return []
    heading_starts = {section.start for section in doc.sections}
    is_heading = [off in heading_starts for off, _text in lines]
    is_blank = [not text.strip() for _off, text in lines]
    # lines a piece may not start at: between a statement and its own-line mark
    line_index = {off: k for k, (off, _t) in enumerate(lines)}
    starts_of_text_lines = [0]
    for raw in doc.text.split("\n")[:-1]:
        starts_of_text_lines.append(starts_of_text_lines[-1] + len(raw) + 1)
    glued: set[int] = set()
    for mark in mdfile.change_marks(doc.text):
        if mark.own_line and mark.line is not None:
            for note_line in range(mark.line + 1, mark.mark_line + 1):
                k = line_index.get(starts_of_text_lines[note_line - 1])
                if k is not None:
                    glued.add(k)
    end_offset = len(doc.text)

    def size(i: int, j: int) -> int:  # lines i..j-1
        return (lines[j][0] if j < len(lines) else end_offset) - lines[i][0]

    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(lines):
        j = i + 1
        while j < len(lines) and size(i, j + 1) <= limit:
            j += 1
        if j >= len(lines):
            spans.append((i, len(lines)))
            break
        cut = None
        for b in range(j, i, -1):  # before a heading, leaving a piece of some size
            if is_heading[b] and size(i, b) >= limit // 4 and b not in glued:  # boundaries: number-ok
                cut = b
                break
        if cut is None:
            for b in range(j, i, -1):  # after a blank line
                if is_blank[b - 1] and size(i, b) >= limit // 2 and b not in glued:
                    cut = b
                    break
        if cut is None:
            cut = j
            while cut > i + 1 and cut in glued:
                cut -= 1
        spans.append((i, cut))
        if is_heading[cut]:
            i = cut
            continue
        nxt = cut
        while nxt - 1 > i and size(nxt - 1, cut) <= overlap and not is_heading[nxt - 1]:
            nxt -= 1
        while nxt < cut and nxt in glued:
            nxt += 1
        i = nxt

    kept: list[tuple[int, int]] = []
    for first, stop in spans:  # a piece wholly inside the previous one adds nothing
        if kept and kept[-1][0] <= first and stop <= kept[-1][1]:
            continue
        kept.append((first, stop))
    marks = mdfile.mark_spans(doc.text)
    out: list[_Piece] = []
    sections = doc.sections
    for first, stop in kept:
        start = lines[first][0]
        end = lines[stop][0] if stop < len(lines) else end_offset
        text = doc.text[start:end]
        if not any(ch.isalnum() for ch in text):
            continue
        holder = -1
        for index_, section in enumerate(sections):
            if section.start <= start:
                holder = index_
            else:
                break
        parents: list[tuple[int, str]] = []
        if holder != -1:
            parent = sections[holder].parent
            while parent != -1:
                parents.append((sections[parent].level, sections[parent].title))
                parent = sections[parent].parent
        inside = [section.title for section in sections if start <= section.start < end]
        heading = sections[holder].title if holder != -1 else None
        headings = tuple(dict.fromkeys(([heading] if heading is not None else []) + inside))
        body = "".join(part for k, (_off, part) in enumerate(lines[first:stop], first) if not is_heading[k])
        line = doc.text.count("\n", 0, start) + 1
        out.append(_Piece(heading, tuple(reversed(parents)), sections[holder].level if holder != -1 else 0,
                          line, text, body, headings, _piece_marks(marks, start, end)))
    return out


_CHUNK = 500  # boundaries: number-ok (SQLite bound-parameter limit is far above)


def _chunks(items: list) -> Iterable[list]:
    for start in range(0, len(items), _CHUNK):
        yield items[start:start + _CHUNK]
