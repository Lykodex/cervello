"""Every file format the system writes, with its format version.

Layer 0. Format versions live only here. A format that changes gets a new version here and a
migration step in the package; readers use :func:`check` to decide whether
they understand a stored document.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# Name of the field that carries the format version in every JSON document and
# in the receipt front matter.
VERSION_FIELD = "format_version"


@dataclass(frozen=True)
class Format:
    """A format the system writes. ``name`` is stable; ``version`` grows."""

    name: str
    version: int
    description: str


RECEIPT_META = Format("receipt-meta", 1, "Front matter of a work receipt.")
VAULT_SETTINGS = Format("vault-settings", 1, "Settings carried with the vault, in the local area.")
MACHINE_SETTINGS = Format("machine-settings", 1, "Machine-specific settings, in the workspace.")
TRANSACTION_LOG = Format("transaction-log", 1, "Upgrade transaction log.")
SESSION_RECORD = Format("session-record", 1, "One file per client session.")
INTENT_RECORD = Format("intent-record", 1, "Write intent kept while a write is in flight.")
WORKSPACE_LAYOUT = Format("workspace-layout", 1, "Layout of the per-vault workspace folder.")
ERROR_LOG = Format("error-log", 1, "Size-bounded hook error log.")
INTERPRETER_RECORD = Format("interpreter-record", 1, "Registered interpreter path.")
REPEAT_RECORD = Format("repeat-record", 1,
                       "Repeat key of a protected note write, in the workspace.")
INDEX_DB = Format("index-db", 6,  # boundaries: number-ok
                  "Search index database in the workspace; rebuilt when it differs.")
RECEIPT_VIEW = Format("receipt-view", 1,
                      "Generated day and results views under viste/; front matter.")

SAVE_PROGRESS = Format("save-progress", 1,
                       "Progress of one save request, in the workspace; goes with its input file.")
CONTEXT_LEDGER = Format("context-ledger", 1,
                        "What the message context already showed in one session, in the workspace.")
GUARD_COUNTER = Format("guard-counter", 1,
                       "Counts of the output guard's rebuilds and cuts, in the workspace.")
CLIENT_TRACE = Format("client-trace", 1,
                      "What a client's adapter last saw of one session's transcript, in the workspace.")

HOOK_STATE = Format("hook-state", 1,
                    "What the hooks keep between events, in the workspace; no message text.")

INSTRUCTION_BLOCK = Format("instruction-block", 1,
                            "Managed block between two marks in the client's instruction file.")
STARTERS_MARK = Format("starters-mark", 1,
                       "Local-area mark: the starter notes were written once.")

LONG_NOTES = Format("long-notes", 1,
                    "Local-area record: notes already pointed out as over the note length limit.")

ALL: tuple[Format, ...] = (
    RECEIPT_META,
    VAULT_SETTINGS,
    MACHINE_SETTINGS,
    TRANSACTION_LOG,
    SESSION_RECORD,
    INTENT_RECORD,
    WORKSPACE_LAYOUT,
    ERROR_LOG,
    INTERPRETER_RECORD,
    REPEAT_RECORD,
    INDEX_DB,
    RECEIPT_VIEW,
    SAVE_PROGRESS,
    HOOK_STATE,
    CONTEXT_LEDGER,
    GUARD_COUNTER,
    CLIENT_TRACE,
    INSTRUCTION_BLOCK,
    STARTERS_MARK,
    LONG_NOTES,
)

_BY_NAME = {fmt.name: fmt for fmt in ALL}

# Results of :func:`check`.
OK = "ok"
MISSING = "missing"  # no version field
INVALID = "invalid"  # version field is not a positive integer
OLDER = "older"  # written by an older format version: migrate before use
NEWER = "newer"  # written by a newer engine: do not interpret


def get(name: str) -> Format:
    """Return the format registered under ``name`` (KeyError if unknown)."""
    return _BY_NAME[name]


def stamp(fmt: Format, data: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of ``data`` with the version field of ``fmt`` set first."""
    out: dict[str, Any] = {VERSION_FIELD: fmt.version}
    for key, value in data.items():
        if key != VERSION_FIELD:
            out[key] = value
    return out


def check(fmt: Format, data: Any) -> str:
    """Classify the version field of a loaded document against ``fmt``."""
    if not isinstance(data, Mapping) or VERSION_FIELD not in data:
        return MISSING
    value = data[VERSION_FIELD]
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return INVALID
    if value == fmt.version:
        return OK
    return OLDER if value < fmt.version else NEWER


# --- installation -------------------------
MANAGED_FILES = Format("managed-files", 1,
                       "Managed file registry in the managed area: every file (or part of a file) setup "
                       "wrote, with its kind and fingerprint.")
# Kinds of a registry entry. "shortcut" is the update shortcut (upgrade side);
# "writable" the folders setup added to Codex's writable folders (0.12.5);
# "permission" Claude Code's allow rule for the system's commands, added only
# with the user's yes (1.0.1; an older engine skips the entry, the rule stays).
MANAGED_KINDS = ("entry", "block", "import", "skill", "hooks", "ignore", "shortcut", "writable", "permission")
ALL = ALL + (MANAGED_FILES,)
_BY_NAME[MANAGED_FILES.name] = MANAGED_FILES


# --- upgrade and package
PACKAGE_MANIFEST = Format("package-manifest", 1,
                          "Content list at the package root: version, lowest Python, format versions, "
                          "migration steps, every file's fingerprint. Fields are only "
                          "ever added, so an older verifier reads a newer package.")
RELEASE_LIST = Format("release-list", 1, "Release list: every version stable or withdrawn.")
RELEASE_QUERY = Format("release-query", 1, "Last version query and the release list it got, in the workspace.")
UPGRADE_JOURNAL = Format("upgrade-journal", 1,
                         "Texts before and after each migration change of one upgrade, in the workspace.")
UPGRADE_RECORD = Format("upgrade-record", 1, "The last completed upgrade, read by a later revert, in the workspace.")
ALL = ALL + (PACKAGE_MANIFEST, RELEASE_LIST, RELEASE_QUERY, UPGRADE_JOURNAL, UPGRADE_RECORD)
for _fmt in (PACKAGE_MANIFEST, RELEASE_LIST, RELEASE_QUERY, UPGRADE_JOURNAL, UPGRADE_RECORD):
    _BY_NAME[_fmt.name] = _fmt


# --- health report ----------------------
CONTENT_REVIEW = Format("content-review", 1,
                        "Local area: when the last contradiction scan ran; written by the "
                        "content check, read by the health report. No findings, no note text.")
ALL = ALL + (CONTENT_REVIEW,)
_BY_NAME[CONTENT_REVIEW.name] = CONTENT_REVIEW

# --- role renames ----------------------
RENAMES_RECORD = Format("renames-record", 1,
                        "Local area: the role renames this vault went through (old and new path), "
                        "written before the move; read again to finish it or to move back.")
ALL = ALL + (RENAMES_RECORD,)
_BY_NAME[RENAMES_RECORD.name] = RENAMES_RECORD
