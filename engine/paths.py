"""Vault identity, the three areas, the role table and the workspace layout.

Layer 0; imports only ``naming``. Paths are built with ``os.path`` (or the
explicit ``ntpath``/``posixpath`` flavour when a platform is simulated), never
by string concatenation. This module computes
paths; it never creates, writes or deletes anything.

Areas:

* managed:  ``<vault>/<system dir>/engine/<version>/`` and ``.../engine/ACTIVE``
* local:    ``<vault>/<system dir>/local/`` (vault settings, input inbox)
* machine:  ``<machine root>/vaults/<vault digest>/`` -- the *workspace*

Paths that touch the file system keep the spelling they were given; Unicode
NFC (and case folding) is applied only to identities and to the stored form of
in-vault paths, so a lookup never lands on a different file on file systems
that are normalisation-sensitive.
"""

from __future__ import annotations

import datetime
import hashlib
import ntpath
import os
import posixpath
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import PurePath
from typing import Mapping, Optional

from engine import naming

MACOS = "macos"
WINDOWS = "windows"
OTHER = "other"

# Hex digits kept from a SHA-256 digest when it is used as a folder/file name.
DIGEST_LENGTH = 16

VAULTS_DIR = "vaults"

# --- managed and local area names inside the system folder -----------------
ENGINE_DIR = "engine"
ACTIVE_MARKER = "ACTIVE"
LOCAL_DIR = "local"
INBOX_DIR = "inbox"
ADDONS_DIR = "aggiunte"  # local add-ons of the skills, one file per skill
ADDON_SUFFIX = ".md"
STARTERS_MARK_FILE = "note-iniziali.json"  # the starter notes were written once
RENAMES_FILE = "nomi-cambiati.json"  # the role renames this vault went through (``renames``)
LONG_NOTES_FILE = "note-lunghe.json"  # notes already pointed out as over the note length limit (author)
VAULT_SETTINGS_FILE = "settings.json"

# --- workspace (machine area) names ----------------------------------------
LOCK_FILE = "vault.lock"
INTENTS_DIR = "intents"
BACKUPS_DIR = "backups"
TRANSACTION_LOG_FILE = "transaction.json"
SESSIONS_DIR = "sessions"
ERROR_LOG_FILE = "errors.jsonl"
MACHINE_SETTINGS_FILE = "settings.json"
INTERPRETER_FILE = "interpreter.json"
PYCACHE_DIR = "pycache"
LAYOUT_FILE = "layout.json"
REQUESTS_DIR = "requests"  # repeat keys of protected note writes
REQUEST_SUFFIX = ".json"
INDEX_FILE = "index.sqlite3"  # search index; rebuilt from the vault when lost
INDEX_COMPANION_SUFFIXES = ("-wal", "-shm", "-journal")  # files the database keeps beside it
INDEX_LOCK_FILE = "index.lock"  # single-flight refresh lock (never deleted)
SAVES_DIR = "saves"  # progress of save requests, one file per request
HOOK_STATE_FILE = "hooks.json"  # hook event state: last runs, unknown turns, skipped jobs
LEDGERS_DIR = "ledgers"  # repetition guard of the message context, one file per session
GUARD_COUNTER_FILE = "guard.json"  # output guard counts for the health report
TRACES_DIR = "traces"  # what a client's adapter last saw of one session's transcript
TRACE_SECRET_FILE = "secret.key"  # keys the traces' input digests

# Folders at the vault root that protected note commands never touch: the
# system folder (managed and local areas) and Obsidian's settings folder
# (the system does not touch it).
OBSIDIAN_DIR = ".obsidian"
RESERVED_TOP_DIRS = (naming.SYSTEM_DIR, OBSIDIAN_DIR)

# Name patterns of files the write gate makes (the gate itself is in fsio).
TEMP_PREFIX = naming.SYSTEM_DIR + "-"  # hidden: starts with a dot
TEMP_SUFFIX = ".tmp"
INTENT_SUFFIX = ".json"
SET_ASIDE_SUFFIX = ".corrupt"
BACKUP_SUFFIX = ".bak"
_BACKUP_NAME = re.compile(r"^(\d{8}T\d{6}\.\d{6})Z-[0-9a-f]+" + re.escape(BACKUP_SUFFIX) + r"$")
_BACKUP_TIME_FORMAT = "%Y%m%dT%H%M%S.%f"

# --- role -> in-vault path, stored form ("/" separated, NFC) --
# Memory files live in the memory folder; notes, knowledge, receipts and the
# views live at the vault root. The person template sits in the templates
# folder at the vault root, outside the memory folder (owner decision).
ROLES: Mapping[str, str] = {
    "memory_dir": "Memoria",
    "core": "Memoria/Core.md",
    "rules": "Memoria/Regole.md",
    "rules_detail": "Memoria/Regole-Dettaglio.md",
    "last_session": "Memoria/Sessioni.md",
    "open_topics": "Memoria/Argomenti-Aperti.md",
    "diary": "Memoria/Diario.md",
    "decisions": "Memoria/Decisioni.md",
    "archive_dir": "Memoria/Archivio",
    "lesson_candidates": "Memoria/Lezioni-Candidate.md",
    "templates_dir": "Modelli",
    "person_template": "Modelli/Persona.md",
    "knowledge_dir": "conoscenze",
    "knowledge_index": "conoscenze/Indice.md",  # one line per knowledge note (author's name)
    "notes_dir": "notes",
    "people_dir": "notes/persone",
    "receipts_dir": "receipts",
    "views_dir": "viste",  # generated views (owner decision, 2026-12-09: was a name mixed up with the diary)
}

# Roles whose in-vault name changed, with the name they had before
# (owner decision, 2026-12-17). An older vault is moved to the new names by
# ``renames``; going back to a version before RENAMED_SINCE moves it back.
FORMER_ROLES: Mapping[str, str] = {
    "last_session": "Memoria/Last-Session.md",
    "knowledge_dir": "knowledge",
}
RENAMED_SINCE = "0.12.4"


def current_relpath(relpath: str) -> str:
    """The stored path under the current role names: a path written under a
    former name (an archive entry's source mark, say) maps to its role's
    current path; any other path is returned unchanged."""
    rel = normalize_relpath(relpath)
    for role, former in FORMER_ROLES.items():
        if rel.casefold() == former.casefold():
            return ROLES[role]
        if rel.casefold().startswith(former.casefold() + "/"):
            return ROLES[role] + rel[len(former):]
    return rel


# ---------------------------------------------------------------------------
# platform
# ---------------------------------------------------------------------------
def current_platform(platform: str | None = None) -> str:
    """Map ``sys.platform`` (or a given value) to ``macos``/``windows``/``other``."""
    value = sys.platform if platform is None else platform
    if value in (MACOS, WINDOWS, OTHER):
        return value
    if value == "darwin":
        return MACOS
    if value == "win32":
        return WINDOWS
    return OTHER


def _flavour(plat: str):
    return ntpath if plat == WINDOWS else posixpath


# ---------------------------------------------------------------------------
# vault identity
# ---------------------------------------------------------------------------
def is_case_insensitive(path: str) -> bool:
    """Measure whether the file system holding ``path`` ignores letter case.

    Walks from ``path`` towards the root and, at the first existing component
    whose name has cased letters, checks whether the case-swapped name resolves
    to the same file. Only when no component can be measured (e.g. the root
    itself) does it fall back to the platform default.
    """
    current = os.path.abspath(path)
    while True:
        name = os.path.basename(current)
        swapped = name.swapcase()
        if swapped != name and os.path.lexists(current):
            probe = os.path.join(os.path.dirname(current), swapped)
            try:
                return os.path.samestat(os.lstat(probe), os.lstat(current))
            except OSError:
                return False
        parent = os.path.dirname(current)
        if parent == current:
            return current_platform() in (MACOS, WINDOWS)
        current = parent


def vault_identity(vault: str, *, case_insensitive: bool | None = None) -> str:
    """Return the identity string of a vault.

    Three steps, in order: resolve symbolic links; convert to Unicode NFC;
    case-fold (``str.casefold``, as the file system folds: ``Straße`` and
    ``STRASSE`` are one folder on APFS) when the file system is
    case-insensitive (measured unless ``case_insensitive`` is given). Every
    spelling of the same vault (NFC/NFD, via a symlink, ``/tmp`` vs
    ``/private/tmp``, letter case) yields the same identity.
    """
    real = os.path.realpath(vault)
    ident = unicodedata.normalize("NFC", real)
    fold = is_case_insensitive(real) if case_insensitive is None else case_insensitive
    return ident.casefold() if fold else ident


def digest(text: str) -> str:
    """Short hex digest of ``text`` (UTF-8), used for folder and file names."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:DIGEST_LENGTH]


def vault_digest(vault: str, *, case_insensitive: bool | None = None) -> str:
    """Digest of the vault identity: the name of the vault's workspace folder."""
    return digest(vault_identity(vault, case_insensitive=case_insensitive))


# ---------------------------------------------------------------------------
# machine area
# ---------------------------------------------------------------------------
def _home(env: Mapping[str, str], plat: str) -> str:
    value = env.get("USERPROFILE") if plat == WINDOWS else env.get("HOME")
    return value or os.path.expanduser("~")


def machine_root(environ: Mapping[str, str] | None = None, platform: str | None = None) -> str:
    """Root of the machine area for this user.

    ``<ENV_HOME>`` wins when set. Otherwise: macOS
    ``~/Library/Application Support/<name>``; Windows ``%LOCALAPPDATA%\\<name>``;
    other systems ``$XDG_DATA_HOME/<name>`` (default ``~/.local/share/<name>``).
    """
    env = os.environ if environ is None else environ
    plat = current_platform(platform)
    mod = _flavour(plat)
    override = env.get(naming.ENV_HOME)
    if override:
        if plat == current_platform():
            return os.path.abspath(os.path.expanduser(override))
        return mod.normpath(override)  # simulated platform (tests): no cwd/home lookup
    home = _home(env, plat)
    if plat == MACOS:
        return mod.join(home, "Library", "Application Support", naming.MACHINE_DIR)
    if plat == WINDOWS:
        base = env.get("LOCALAPPDATA") or mod.join(home, "AppData", "Local")
        return mod.join(base, naming.MACHINE_DIR)
    base = env.get("XDG_DATA_HOME")
    if not base or not mod.isabs(base):
        base = mod.join(home, ".local", "share")
    return mod.join(base, naming.MACHINE_DIR)


@dataclass(frozen=True)
class Workspace:
    """The per-vault workspace folder in the machine area and what is in it."""

    root: str

    def _join(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    @property
    def lock_file(self) -> str:
        """Vault write lock. Never deleted."""
        return self._join(LOCK_FILE)

    @property
    def intents_dir(self) -> str:
        return self._join(INTENTS_DIR)

    @property
    def backups_dir(self) -> str:
        return self._join(BACKUPS_DIR)

    def backup_dir_for(self, relpath: str) -> str:
        """Backup folder of one note, keyed by its stored in-vault path."""
        return self._join(BACKUPS_DIR, digest(normalize_relpath(relpath)))

    @property
    def transaction_log(self) -> str:
        return self._join(TRANSACTION_LOG_FILE)

    @property
    def sessions_dir(self) -> str:
        return self._join(SESSIONS_DIR)

    def session_record(self, session_key: str) -> str:
        """One file per session. The name is a digest: safe on every file
        system, no case collisions, and the key itself stays inside the file."""
        if not session_key:
            raise ValueError("session key must not be empty")
        return self._join(SESSIONS_DIR, digest(session_key) + ".json")

    @property
    def requests_dir(self) -> str:
        return self._join(REQUESTS_DIR)

    def request_record(self, repeat_key: str) -> str:
        """One file per repeat key; the name is a digest, the key stays inside."""
        if not repeat_key:
            raise ValueError("repeat key must not be empty")
        return self._join(REQUESTS_DIR, digest(repeat_key) + REQUEST_SUFFIX)

    @property
    def saves_dir(self) -> str:
        return self._join(SAVES_DIR)

    def save_progress(self, identity: str) -> str:
        """Progress of one save request (its input file or repeat key); the
        name is a digest, the identity stays inside."""
        if not identity:
            raise ValueError("save identity must not be empty")
        return self._join(SAVES_DIR, digest(identity) + REQUEST_SUFFIX)

    def context_ledger(self, session_key: str) -> str:
        """Repetition guard of one session's message context ("already
        shown"); the name is a digest, the key stays inside."""
        if not session_key:
            raise ValueError("session key must not be empty")
        return self._join(LEDGERS_DIR, digest(session_key) + REQUEST_SUFFIX)

    @property
    def traces_dir(self) -> str:
        return self._join(TRACES_DIR)

    @property
    def trace_secret(self) -> str:
        """The random key the traces' input digests are keyed with (never a trace)."""
        return self._join(TRACES_DIR, TRACE_SECRET_FILE)

    def client_trace(self, session_key: str) -> str:
        """What a client's adapter last saw of one session's transcript (the
        compaction step and the user's input step);
        the name is a digest, the key stays inside."""
        if not session_key:
            raise ValueError("session key must not be empty")
        return self._join(TRACES_DIR, digest(session_key) + REQUEST_SUFFIX)

    @property
    def guard_counter(self) -> str:
        """Readable counts of the output guard's rebuilds and cuts."""
        return self._join(GUARD_COUNTER_FILE)

    @property
    def index_db(self) -> str:
        """Search index database. Holds nothing that is not in the vault
        deleting it loses nothing."""
        return self._join(INDEX_FILE)

    @property
    def index_db_files(self) -> tuple[str, ...]:
        """The database and the companion files it may leave beside it."""
        return (self.index_db,) + tuple(self.index_db + s for s in INDEX_COMPANION_SUFFIXES)

    @property
    def index_lock(self) -> str:
        """Refresh lock: one refresh at a time. Never deleted."""
        return self._join(INDEX_LOCK_FILE)

    @property
    def error_log(self) -> str:
        return self._join(ERROR_LOG_FILE)

    @property
    def hook_state(self) -> str:
        """What the hooks keep between events (no message text): last run per
        event kind, unknown-form turns, jobs skipped for a busy lock."""
        return self._join(HOOK_STATE_FILE)

    @property
    def machine_settings(self) -> str:
        return self._join(MACHINE_SETTINGS_FILE)

    @property
    def interpreter_record(self) -> str:
        return self._join(INTERPRETER_FILE)

    @property
    def pycache_dir(self) -> str:
        return self._join(PYCACHE_DIR)

    @property
    def layout_file(self) -> str:
        return self._join(LAYOUT_FILE)


def workspace_for(
    vault: str,
    *,
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    case_insensitive: bool | None = None,
) -> Workspace:
    """Workspace of ``vault``: ``<machine root>/vaults/<vault digest>``."""
    root = machine_root(environ, platform)
    mod = _flavour(current_platform(platform))
    return Workspace(mod.join(root, VAULTS_DIR, vault_digest(vault, case_insensitive=case_insensitive)))


def redirect_pycache(workspace: Workspace) -> str:
    """Send this interpreter's bytecode cache to the workspace. Must run before engine modules
    are imported to cover them."""
    sys.pycache_prefix = workspace.pycache_dir
    return workspace.pycache_dir


def pycache_environment(workspace: Workspace) -> dict[str, str]:
    """Environment entries that give a child interpreter the same cache."""
    return {"PYTHONPYCACHEPREFIX": workspace.pycache_dir}


# ---------------------------------------------------------------------------
# vault layout (managed and local areas, roles)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class VaultLayout:
    """Paths inside one vault. ``root`` keeps the spelling it was given."""

    root: str

    @property
    def system_dir(self) -> str:
        return os.path.join(self.root, naming.SYSTEM_DIR)

    @property
    def engine_dir(self) -> str:
        return os.path.join(self.system_dir, ENGINE_DIR)

    def engine_version_dir(self, version: str) -> str:
        if not version or version in (".", "..") or any(sep in version for sep in ("/", "\\")):
            raise ValueError("invalid engine version folder name")
        return os.path.join(self.engine_dir, version)

    @property
    def active_marker(self) -> str:
        return os.path.join(self.engine_dir, ACTIVE_MARKER)

    @property
    def local_dir(self) -> str:
        return os.path.join(self.system_dir, LOCAL_DIR)

    @property
    def inbox_dir(self) -> str:
        return os.path.join(self.local_dir, INBOX_DIR)

    @property
    def vault_settings(self) -> str:
        return os.path.join(self.local_dir, VAULT_SETTINGS_FILE)

    @property
    def addons_dir(self) -> str:
        return os.path.join(self.local_dir, ADDONS_DIR)

    @property
    def starters_mark(self) -> str:
        return os.path.join(self.local_dir, STARTERS_MARK_FILE)

    @property
    def entry_file(self) -> str:
        return os.path.join(self.root, naming.ENTRY_FILE)

    def role_path(self, role: str) -> str:
        """Absolute path of a role from the role table (KeyError if unknown)."""
        return from_vault_relpath(self.root, ROLES[role])


def local_relpath(*parts: str) -> str:
    """Stored in-vault path of a file in the local area (``/`` separated)."""
    return "/".join((naming.SYSTEM_DIR, LOCAL_DIR) + parts)


def inbox_relpath() -> str:
    """Stored in-vault path of the save input folder."""
    return local_relpath(INBOX_DIR)


def addon_relpath(skill: str) -> str:
    """Stored in-vault path of a skill's local add-on: in the local area, which upgrades and
    removal never touch."""
    if not skill or "/" in skill or "\\" in skill or skill in (".", ".."):
        raise ValueError("invalid skill name")
    return local_relpath(ADDONS_DIR, skill + ADDON_SUFFIX)


def starters_mark_relpath() -> str:
    return local_relpath(STARTERS_MARK_FILE)


def topic_rule_files(relpath: str) -> Optional[tuple[str, str, str]]:
    """(role, rules path, detail path) when ``relpath`` is one of the two
    rule files of a topic folder (``conoscenze/<argomento>/Regole.md`` and
    ``Regole-Dettaglio.md``, any depth below the knowledge folder; owner
    decision, 2026-12-21), else None. ``role`` is ``rules`` or
    ``rules_detail``. Compared case-folded; the paths returned keep the
    edited file's folder as written."""
    try:
        rel = normalize_relpath(relpath)
    except ValueError:
        return None
    folder, _, name = rel.rpartition("/")
    if not folder.casefold().startswith(ROLES["knowledge_dir"].casefold() + "/"):
        return None
    leaves = {role: ROLES[role].rsplit("/", 1)[1] for role in ("rules", "rules_detail")}
    role = next((r for r, leaf in leaves.items() if leaf.casefold() == name.casefold()), None)
    if role is None:
        return None
    return role, folder + "/" + leaves["rules"], folder + "/" + leaves["rules_detail"]


def long_notes_relpath() -> str:
    """Stored in-vault path of the record of notes already pointed out as
    over the note length limit (local area: it goes with the vault)."""
    return local_relpath(LONG_NOTES_FILE)


def renames_relpath() -> str:
    """Stored in-vault path of the role renames record (local area: it goes
    with the vault, so another computer does not rename again)."""
    return local_relpath(RENAMES_FILE)


def assets_dir() -> str:
    """The assets shipped with the engine: skills,
    instruction block, starter notes, templates. Beside the ``engine``
    package."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ASSETS_DIR)


ASSETS_DIR = "assets"
ASSET_SKILLS = "skills"
ASSET_BLOCK = "block"
ASSET_STARTERS = "starters"
ASSET_TEMPLATES = "templates"
SKILL_FILE = "SKILL.md"


def vault_layout(vault: str) -> VaultLayout:
    return VaultLayout(os.path.abspath(vault))


# ---------------------------------------------------------------------------
# stored form of in-vault paths
# ---------------------------------------------------------------------------
def normalize_relpath(relpath: str) -> str:
    """Validate a stored in-vault path and return it in NFC.

    Stored form: relative to the vault, ``/`` separated, NFC, no empty, ``.``
    or ``..`` components, no NUL. Raises ValueError otherwise.
    """
    if not isinstance(relpath, str) or not relpath or "\x00" in relpath:
        raise ValueError("empty or invalid in-vault path")
    if relpath.startswith("/") or ntpath.splitdrive(relpath)[0]:
        raise ValueError("in-vault path must be relative")
    parts = relpath.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("in-vault path has an empty, '.' or '..' component")
    return unicodedata.normalize("NFC", relpath)


def _strip_prefix(base: str, target: str, fold: bool) -> str | None:
    def key(part: str) -> str:
        part = unicodedata.normalize("NFC", part)
        return part.casefold() if fold else part

    base_parts = PurePath(base).parts
    target_parts = PurePath(target).parts
    if len(target_parts) <= len(base_parts):
        return None
    if [key(p) for p in target_parts[: len(base_parts)]] != [key(p) for p in base_parts]:
        return None
    rest = target_parts[len(base_parts):]
    return unicodedata.normalize("NFC", "/".join(rest))


def to_vault_relpath(vault: str, path: str, *, case_insensitive: bool | None = None) -> str:
    """Return the stored form of ``path`` (absolute, or relative to the vault).

    Accepts the vault and the path in any spelling (NFC/NFD, through a symlink,
    different letter case on a case-insensitive file system). Raises
    ValueError when the path is the vault itself or lies outside it.
    """
    vault_abs = os.path.abspath(vault)
    vault_real = os.path.realpath(vault_abs)
    fold = is_case_insensitive(vault_real) if case_insensitive is None else case_insensitive
    target = path if os.path.isabs(path) else os.path.join(vault_abs, path)
    target = os.path.abspath(target)
    for candidate in (target, os.path.realpath(target)):
        for base in (vault_abs, vault_real):
            rel = _strip_prefix(base, candidate, fold)
            if rel is not None:
                return normalize_relpath(rel)
    raise ValueError("path is not inside the vault")


def resolves_inside(vault: str, path: str, *, case_insensitive: bool | None = None) -> bool:
    """True when ``path``, with every symbolic link on it resolved (a link
    with no target included: its target path counts), lies inside the
    resolved vault. A link that leads outside the vault makes this False;
    links that stay inside are fine. The vault itself is not inside."""
    vault_real = os.path.realpath(os.path.abspath(vault))
    fold = is_case_insensitive(vault_real) if case_insensitive is None else case_insensitive
    return _strip_prefix(vault_real, os.path.realpath(os.path.abspath(path)), fold) is not None


# Windows reparse tags that are links: symbolic link and junction (mount
# point). Other reparse points are not links: cloud placeholders (OneDrive
# files on demand, IO_REPARSE_TAG_CLOUD_*) and the like must stay writable.
# ``st_reparse_tag`` works on 3.11 (``os.path.isjunction`` is 3.12+).
IO_REPARSE_TAG_SYMLINK = 0xA000000C
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
LINK_REPARSE_TAGS = frozenset({IO_REPARSE_TAG_SYMLINK, IO_REPARSE_TAG_MOUNT_POINT})


def is_link_stat(st: os.stat_result) -> bool:
    """True for an ``os.lstat`` result of a symbolic link or a Windows
    junction; False for other reparse points (cloud placeholders)."""
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in LINK_REPARSE_TAGS


def _parts_key(path: str, fold: bool) -> tuple[str, ...]:
    def key(part: str) -> str:
        part = unicodedata.normalize("NFC", part)
        return part.casefold() if fold else part
    return tuple(key(p) for p in PurePath(path).parts)


def below_root(vault: str, path: str, *,
               case_insensitive: bool | None = None) -> tuple[str, tuple[str, ...]] | None:
    """Split ``path`` at the vault root: (root as spelled in ``path``, the
    components below it, given spelling). The root is the shallowest
    ancestor of ``path`` that resolves to the vault (links that lead to the
    root are fine). None when no ancestor does (the path reaches the vault
    only through a link) or nothing is below the root."""
    vault_real = os.path.realpath(os.path.abspath(vault))
    fold = is_case_insensitive(vault_real) if case_insensitive is None else case_insensitive
    root_key = _parts_key(vault_real, fold)
    parts = PurePath(os.path.abspath(path)).parts
    for k in range(1, len(parts)):
        base = os.path.join(*parts[:k])
        if _parts_key(os.path.realpath(base), fold) == root_key:
            return base, tuple(parts[k:])
    return None


def link_in_path(vault: str, path: str, *, case_insensitive: bool | None = None) -> str | None:
    """The first symbolic link or reparse point between the vault root and
    ``path`` (the root itself excluded, ``path`` included), as a stored
    in-vault path; None when there is none.

    Links that lead *to* the root are fine (``/tmp`` -> ``/private/tmp``):
    the root is the shallowest ancestor of ``path`` that resolves to the
    vault. A path that reaches the vault only through a link (no ancestor
    resolves to the root) returns its own stored path. Components that do not
    exist yet are not links."""
    split = below_root(vault, path, case_insensitive=case_insensitive)
    if split is None:
        try:
            return to_vault_relpath(vault, path, case_insensitive=case_insensitive)
        except ValueError:
            return unicodedata.normalize("NFC", path)
    base, below = split
    current = base
    for index, part in enumerate(below):
        current = os.path.join(current, part)
        try:
            st = os.lstat(current)
        except OSError:  # missing (or unreachable): nothing further is a link
            return None
        if is_link_stat(st):
            return unicodedata.normalize("NFC", "/".join(below[: index + 1]))
    return None


def within_vault(vault: str, path: str, *, case_insensitive: bool | None = None) -> bool:
    """True when ``path`` is the vault itself or lies inside it, every
    symbolic link resolved (reaching the vault through a link is
    fine; a link that leads out is outside). Used for "where does a request
    come from" (the working folder of the calling process)."""
    vault_real = os.path.realpath(os.path.abspath(vault))
    fold = is_case_insensitive(vault_real) if case_insensitive is None else case_insensitive
    root_key = _parts_key(vault_real, fold)
    target_key = _parts_key(os.path.realpath(os.path.abspath(path)), fold)
    return target_key[: len(root_key)] == root_key


def in_inbox(vault: str, path: str, *, case_insensitive: bool | None = None) -> bool:
    """True when ``path`` names a file directly in the vault's input folder. The folder is
    compared after resolving links; the file
    name itself must be a plain name."""
    name = os.path.basename(os.path.abspath(path))
    if not name or name in (".", ".."):
        return False
    inbox_real = os.path.realpath(vault_layout(vault).inbox_dir)
    fold = is_case_insensitive(os.path.realpath(os.path.abspath(vault))) \
        if case_insensitive is None else case_insensitive
    parent = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    return _parts_key(parent, fold) == _parts_key(inbox_real, fold)


def is_reserved_relpath(relpath: str) -> bool:
    """True for stored in-vault paths inside a reserved top folder (the system
    folder, Obsidian's settings folder). Compared case-folded."""
    top = normalize_relpath(relpath).split("/")[0].casefold()
    return any(top == name.casefold() for name in RESERVED_TOP_DIRS)


def from_vault_relpath(vault: str, relpath: str) -> str:
    """Absolute path of a stored in-vault path under ``vault``."""
    rel = normalize_relpath(relpath)
    parts = rel.split("/")
    if current_platform() == WINDOWS and any("\\" in part or ":" in part for part in parts):
        raise ValueError("in-vault path component not representable on Windows")
    return os.path.join(os.path.abspath(vault), *parts)


# ---------------------------------------------------------------------------
# Names of gate files (pure string work; nothing touches the file system)
# ---------------------------------------------------------------------------


def temp_name(token: str) -> str:
    """Hidden temporary file name, made next to its target."""
    return TEMP_PREFIX + token + TEMP_SUFFIX


def is_temp_name(name: str) -> bool:
    return name.startswith(TEMP_PREFIX) and name.endswith(TEMP_SUFFIX)


def intent_name(token: str) -> str:
    return token + INTENT_SUFFIX


def is_intent_name(name: str) -> bool:
    return name.endswith(INTENT_SUFFIX) and not name.startswith(".")


def set_aside_path(path: str) -> str:
    """Where a damaged record is moved to."""
    return path + SET_ASIDE_SUFFIX


def backup_name(when: datetime.datetime, token: str) -> str:
    """Backup file name: UTC time stamp plus a short token (``when`` is UTC)."""
    return when.strftime(_BACKUP_TIME_FORMAT) + "Z-" + token + BACKUP_SUFFIX


def backup_time(name: str) -> datetime.datetime | None:
    """UTC time in a backup file name; None when the name is not one of ours."""
    match = _BACKUP_NAME.match(name)
    if not match:
        return None
    stamp = datetime.datetime.strptime(match.group(1), _BACKUP_TIME_FORMAT)
    return stamp.replace(tzinfo=datetime.timezone.utc)


# ---------------------------------------------------------------------------
# Monthly archive files (``Archivio/``, one file per month)
# ---------------------------------------------------------------------------
ARCHIVE_FILE_SUFFIX = ".md"
_ARCHIVE_MONTH_NAME = re.compile(r"^(\d{4})-(\d{2})" + re.escape(ARCHIVE_FILE_SUFFIX) + r"$")
MONTHS_IN_YEAR = 12  # boundaries: number-ok (calendar)


def archive_month_relpath(year: int, month: int) -> str:
    """Stored in-vault path of the archive file of one month:
    ``Memoria/Archivio/2026-11.md``."""
    if not 1 <= month <= MONTHS_IN_YEAR or not 1 <= year <= 9999:  # boundaries: number-ok
        raise ValueError("not a calendar month")
    return f"{ROLES['archive_dir']}/{year:04d}-{month:02d}{ARCHIVE_FILE_SUFFIX}"


def archive_month_of(name: str) -> tuple[int, int] | None:
    """(year, month) of an archive file name (``2026-11.md``); None for any
    other name."""
    match = _ARCHIVE_MONTH_NAME.match(name)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    return (year, month) if year >= 1 and 1 <= month <= MONTHS_IN_YEAR else None


# ---------------------------------------------------------------------------
# Installed layout. Stored in-vault paths, "/" separated.
# ---------------------------------------------------------------------------
MANAGED_REGISTRY_FILE = "managed.json"  # managed file registry, beside ACTIVE (managed area)
ENTRY_SOURCE_DIR = "entry"  # package folder with the entry file's source
ENTRY_SOURCE_FILE = "entry.py"
VERSION_FILE = "VERSION"  # package root: the version number
# What the installer copies from the package root into the version folder
# (only the files to install). Folders are copied
# whole except cache folders and hidden names (:data:`COPY_SKIPPED`).
PACKAGE_PARTS = ("engine", "assets", ENTRY_SOURCE_DIR, VERSION_FILE)
# Package root only (not copied into the vault): runs the installer even
# from an isolated Python (``-I``), where ``-m engine.setup`` finds no engine.
PACKAGE_LAUNCHER = "installa.py"
COPY_SKIPPED = ("__pycache__",)
ASSET_INSTALL = "install"  # assets/install: the ready-made install message
GITIGNORE_FILE = ".gitignore"
GIT_DIR = ".git"
# Optional lines for the root .gitignore of a vault backed up with git
# (owner decision, 0.12.7): files that change on every computer but hold no
# path of it (Obsidian's window layout, macOS folder views).
OPTIONAL_IGNORE_LINES = ("/" + OBSIDIAN_DIR + "/workspace*.json", ".DS_Store")


def system_relpath(*parts: str) -> str:
    """Stored in-vault path inside the hidden system folder."""
    return "/".join((naming.SYSTEM_DIR,) + parts)


def engine_relpath(*parts: str) -> str:
    """Stored in-vault path inside the managed engine folder."""
    return system_relpath(ENGINE_DIR, *parts)


def engine_version_relpath(version: str) -> str:
    """Stored in-vault path of one version's engine folder (validated)."""
    VaultLayout("/").engine_version_dir(version)  # same validation as the layout
    return engine_relpath(version)


def active_marker_relpath() -> str:
    return engine_relpath(ACTIVE_MARKER)


def managed_registry_relpath() -> str:
    """The managed file registry: every managed file the installer
    wrote, with its fingerprint. Read by setup, upgrade, removal, health."""
    return engine_relpath(MANAGED_REGISTRY_FILE)


def entry_relpath() -> str:
    """Stored in-vault path of the entry file (vault root)."""
    return naming.ENTRY_FILE


def package_root() -> str:
    """Root of the package this engine runs from (the repository in
    development, the unpacked package, or a version folder in a vault)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def entry_source() -> str:
    """The entry file's source in the package (``entry/``)."""
    return os.path.join(package_root(), ENTRY_SOURCE_DIR, ENTRY_SOURCE_FILE)


def vaults_root(environ: Mapping[str, str] | None = None, platform: str | None = None) -> str:
    """Folder that holds every vault's workspace in the machine area."""
    root = machine_root(environ, platform)
    return _flavour(current_platform(platform)).join(root, VAULTS_DIR)


def workspace_by_digest(digest_text: str, environ: Mapping[str, str] | None = None) -> Workspace:
    """Workspace of a vault known only by its digest (a moved vault's old
    workspace). ValueError for a value that is not a digest."""
    if len(digest_text) != DIGEST_LENGTH or any(ch not in "0123456789abcdef" for ch in digest_text):
        raise ValueError("not a vault digest")
    return Workspace(os.path.join(vaults_root(environ), digest_text))


# ---------------------------------------------------------------------------
# Upgrade and package. Package names, the release list and the upgrade's workspace files.
# ---------------------------------------------------------------------------
PACKAGE_MANIFEST = "manifest.json"  # package root: the content list; not installed
RELEASE_LIST_FILE = "releases.json"  # repository and package root: stable / withdrawn
PACKAGE_SUFFIX = ".zip"
CHECKSUM_SUFFIX = ".sha256"  # beside the package: "<sha256>  <package name>"
# The update shortcut at the vault root: macOS form, double-clicked it calls the installed upgrade command.
UPDATE_SHORTCUT = "Aggiorna-" + naming.PRODUCT + ".command"
UPGRADE_DIR = "upgrade"  # workspace: staging folders, journals, the last upgrade's record
STAGING_DIR = "staging"
DOWNLOADS_DIR = "downloads"
JOURNAL_PREFIX = "journal-"
JOURNAL_SUFFIX = ".json"
LAST_UPGRADE_FILE = "last-upgrade.json"
RELEASE_QUERY_FILE = "release-query.json"  # workspace: the last version query


def package_folder_name(version: str) -> str:
    """Top folder inside a package archive: ``<product>-<version>``."""
    VaultLayout("/").engine_version_dir(version)  # same validation as a version folder
    return naming.PRODUCT + "-" + version


def package_file_name(version: str) -> str:
    return package_folder_name(version) + PACKAGE_SUFFIX


def checksum_file_name(package_name: str) -> str:
    return package_name + CHECKSUM_SUFFIX


def update_shortcut_relpath() -> str:
    return UPDATE_SHORTCUT


def upgrade_dir(workspace: Workspace) -> str:
    return os.path.join(workspace.root, UPGRADE_DIR)


def staging_dir(workspace: Workspace, version: str) -> str:
    """Where a verified package is unpacked for a plan (workspace only)."""
    VaultLayout("/").engine_version_dir(version)
    return os.path.join(upgrade_dir(workspace), STAGING_DIR, version)


def downloads_dir(workspace: Workspace) -> str:
    return os.path.join(upgrade_dir(workspace), DOWNLOADS_DIR)


def journal_file(workspace: Workspace, transaction_id: str) -> str:
    """Migration journal of one upgrade: the texts before and after each
    change, so an interrupted change can be finished or undone."""
    if not transaction_id or not all(ch in "0123456789abcdef" for ch in transaction_id):
        raise ValueError("invalid transaction id")
    return os.path.join(upgrade_dir(workspace), JOURNAL_PREFIX + transaction_id + JOURNAL_SUFFIX)


def last_upgrade_record(workspace: Workspace) -> str:
    """The last completed upgrade (from, to, migration journal): what a
    later revert reads."""
    return os.path.join(upgrade_dir(workspace), LAST_UPGRADE_FILE)


def release_query_file(workspace: Workspace) -> str:
    return os.path.join(workspace.root, RELEASE_QUERY_FILE)


# ---------------------------------------------------------------------------
# 0.9.1: the system folder's own ignore file and the tracked part of the
# managed file registry (owner decisions, 2026-12-09)
# ---------------------------------------------------------------------------
OWN_IGNORE_SINCE = "0.9.1"  # first version with the system folder's own ignore file
CODEX_WRITABLE_SINCE = "0.12.5"  # first version whose registry knows Codex's writable folders
SHARED_REGISTRY_FILE = "file-gestiti.json"  # in the system folder, outside engine/: goes with the vault


def own_ignore_relpath() -> str:
    """The system folder's own ignore file: only this computer's parts
    (the engine folder with the registry) and temporary files."""
    return system_relpath(GITIGNORE_FILE)


def own_ignore_patterns() -> tuple[str, ...]:
    """Patterns of the own ignore file, relative to the system folder."""
    return ("/" + ENGINE_DIR + "/", "/" + LOCAL_DIR + "/" + INBOX_DIR + "/", TEMP_PREFIX + "*" + TEMP_SUFFIX)


def shared_registry_relpath() -> str:
    """The managed file registry's part that is the same on every computer
    (no hook or shortcut entry): a cloned vault's files are recognised as
    the system's on a second computer, where ``engine/`` is not there."""
    return system_relpath(SHARED_REGISTRY_FILE)


# ---------------------------------------------------------------------------
# Health report
# ---------------------------------------------------------------------------
CONTENT_REVIEW_FILE = "controllo.json"  # local area: date of the last contradiction scan
GITATTRIBUTES_FILE = ".gitattributes"
GIT_INFO_ATTRIBUTES = ("info", "attributes")  # inside the git folder
GIT_DIR_LINE = "gitdir:"  # a ".git" file (worktree, submodule) points to the real git folder


def content_review_relpath() -> str:
    """Where the content check keeps the date of the last contradiction
    scan: the local area, so it goes
    with the vault and survives upgrades and removal."""
    return local_relpath(CONTENT_REVIEW_FILE)


# Known cloud sync folders: (folder below the
# home folder where a sync client keeps its root, service name). A vault
# inside one of them is copied by the service. Only these known places and
# the markers below are looked for; anything else is "unknown".
_SYNC_HOME_FOLDERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("Library", "Mobile Documents"), "iCloud Drive"),
    (("iCloudDrive",), "iCloud Drive"),  # Windows
    (("Dropbox",), "Dropbox"),
    (("Google Drive",), "Google Drive"),
    (("Nextcloud",), "Nextcloud"),
    (("ownCloud",), "ownCloud"),
    (("pCloud Drive",), "pCloud"),
)  # an ordinary "Box" or "Sync" folder at home is not counted: too common a name
_SYNC_HOME_PREFIXES = (("OneDrive", "OneDrive"),)  # "OneDrive", "OneDrive - <organisation>"
_CLOUD_STORAGE = ("Library", "CloudStorage")  # macOS file providers: "<Provider>-<account>"
_CLOUD_STORAGE_NAMES = {"GoogleDrive": "Google Drive", "OneDrive": "OneDrive", "Dropbox": "Dropbox", "Box": "Box"}
# A folder holding this marker is the root of a synced folder.
_SYNC_MARKERS = ((".stfolder", "Syncthing"), (".dropbox", "Dropbox"), (".sync_journal.db", "Nextcloud"))
# iCloud "Desktop and Documents": these iCloud Drive folders exist when the
# home Desktop and Documents folders are synced.
_ICLOUD_DRIVE = ("Library", "Mobile Documents", "com~apple~CloudDocs")
_ICLOUD_SYNCED_HOME = ("Desktop", "Documents")


def _inside(path: str, base: str) -> bool:
    fold = current_platform() in (MACOS, WINDOWS)

    def key(value: str) -> str:
        value = unicodedata.normalize("NFC", os.path.normcase(value))
        return value.casefold() if fold else value
    path_key, base_key = key(path), key(base.rstrip(os.sep) or base)
    return path_key == base_key or path_key.startswith(base_key + os.sep)


def sync_service(vault: str, home: str | None = None) -> str | None:
    """Name of the known cloud sync service whose folder holds the vault
    (its real path), or None when none is recognised. Reads only."""
    real = os.path.realpath(vault)
    root = os.path.realpath(home or os.path.expanduser("~"))
    for parts, name in _SYNC_HOME_FOLDERS:
        if _inside(real, os.path.join(root, *parts)):
            return name
    if _inside(real, root) and real != root:
        first = os.path.relpath(real, root).split(os.sep)[0]
        for prefix, name in _SYNC_HOME_PREFIXES:
            if first.casefold().startswith(prefix.casefold()):
                return name
        storage = os.path.join(root, *_CLOUD_STORAGE)
        if _inside(real, storage) and real != storage:
            provider = os.path.relpath(real, storage).split(os.sep)[0].split("-")[0]
            return _CLOUD_STORAGE_NAMES.get(provider, provider)
        if first in _ICLOUD_SYNCED_HOME and os.path.isdir(os.path.join(root, *_ICLOUD_DRIVE, first)):
            return "iCloud Drive"
    current = real
    while True:
        for marker, name in _SYNC_MARKERS:
            if os.path.lexists(os.path.join(current, marker)):
                return name
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
