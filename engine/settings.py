"""Defaults for every number, and the two settings files.

Layer 0; imports ``formats`` and ``paths``. Numbers live only here; other modules read them
through :func:`default`
or a :class:`Loaded` result.

Two files: vault settings in the local area (travel with the
vault) and machine settings in the workspace. Each is a JSON object
``{"format_version": N, "settings": {key: value}}``.

This module never writes. :func:`plan_change` validates a change and returns
the new file content as bytes; the caller (layer >= 1) writes it through the
single write gate (``fsio``). Layer 0 cannot call layer 1, so the dependency
points the right way and nothing here needs re-wiring when ``fsio`` lands.

Problems are reported as :class:`Notice` objects carrying a message key of the
language catalogue (``engine.lang``) and its parameters; rendering the text is
the caller's job.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from engine import formats, paths

VAULT = "vault"  # adjustable, stored with the vault (local area)
MACHINE = "machine"  # adjustable, stored in the workspace
FIXED = "fixed"  # decided number; not adjustable through a settings file

SETTINGS_KEY = "settings"

MODE_FULL = "full"
MODE_FRUGAL = "frugal"
MODE_SILENT = "silent"


@dataclass(frozen=True)
class Setting:
    key: str
    default: Any
    kind: type
    scope: str
    minimum: float | None = None
    # A value above ``maximum`` is applied as ``maximum`` (and reported).
    maximum: float | None = None
    choices: tuple[Any, ...] | None = None
    note: str = ""


_TABLE: tuple[Setting, ...] = (
    # --- budgets and caps -------------------------------
    Setting("opening_budget", 9500, int, VAULT, minimum=1, maximum=9500,
            note="per opening output, chars, header + warnings + content"),
    Setting("message_budget", 5000, int, FIXED, note="message context, chars"),
    Setting("frugal_second_output_budget", 2000, int, FIXED, note="second opening output in frugal mode"),
    Setting("core_cap", 3000, int, FIXED, note="Core.md, chars"),
    Setting("rules_cap", 5800, int, FIXED, note="Regole.md, chars"),
    Setting("note_limit", 6500, int, VAULT, minimum=0,
            note="note length limit, chars; 0 = no limit, no upper bound (owner decision, 2026-12-21)"),
    Setting("pinned_rules_max_share", 0.5, float, FIXED, note="share of the rules allowance"),
    Setting("warning_max_lines", 5, int, FIXED, note="per output (proposal)"),
    Setting("warning_max_chars", 600, int, FIXED, note="per output (proposal)"),
    Setting("last_session_cap", 3000, int, FIXED, note="Sessioni.md, chars, open-session cards excluded"),
    Setting("card_cap", 1600, int, FIXED, note="one session card, chars"),
    Setting("open_topics_cap", 8000, int, FIXED, note="Argomenti-Aperti.md, chars"),
    Setting("prewarn_ratio", 0.8, float, FIXED, note="early warning at this share of a cap"),
    Setting("carried_stop_ratio", 0.9, float, FIXED,
            note="archived cards' lines stop being copied into Argomenti-Aperti.md at this share of its cap;"
                 " above prewarn_ratio, where an archive run leaves the file (author)"),
    Setting("carried_card_days", 14, int, FIXED,
            note="only cards saved this recently have their lines copied when archived (owner decision)"),
    # --- client output limits (client data in clients.spec) ---------------
    Setting("claude_code_output_limit", 10000, int, FIXED, note="UTF-16 units per string, inclusive"),
    Setting("antigravity_step_limit", 48 * 1024, int, FIXED, note="UTF-8 bytes per injected step, measured (~48 KiB)"),
    Setting("codex_output_limit", 20000, int, FIXED,
            note="tokens per handler, written as additionalContextLimit (two opening outputs in one); "
                 "measured live: a 12,517-character opening went through whole"),
    Setting("codex_chars_per_token", 1.0, float, FIXED,
            note="measured live (2026-12-17): Codex counts its limit as UTF-8 bytes / 4 and a character is at "
                 "most 4 bytes, so one token per character never undercounts (Italian prose: ~3.56 characters "
                 "per real token)"),
    Setting("antigravity_transcript_window", 8 * 1024 * 1024, int, FIXED,
            note="most transcript bytes one hook reads (its newest part)"),
    Setting("antigravity_transcript_piece", 128 * 1024, int, FIXED, note="transcript bytes read at a time"),
    # --- time windows ------------------------------------------------------
    Setting("stale_inbox_days", 1, int, FIXED, note="old save input file (proposal)"),
    Setting("open_session_hours", 24, int, FIXED, note="last event newer than this = open session"),
    Setting("ambiguous_followup_minutes", 20, int, FIXED),
    Setting("stale_topic_days", 30, int, FIXED, note="topic not verified for this long"),
    Setting("save_debt_window_days", 7, int, FIXED),
    Setting("frugal_refresh_minutes", 15, int, FIXED),
    Setting("hook_timeout_seconds", 5, int, FIXED, note="written into hook registrations"),
    Setting("session_end_hook_timeout_seconds", 3, int, FIXED),
    Setting("hook_internal_margin_seconds", 1, int, FIXED, note="internal ceiling = timeout - margin (proposal)"),
    Setting("background_wait_seconds", 1.5, float, FIXED),
    Setting("note_lock_wait_seconds", 15, int, FIXED, note="commands"),
    Setting("hook_lock_try_seconds", 0.2, float, FIXED, note="hook skips the job afterwards (proposal)"),
    Setting("backup_keep_count", 20, int, FIXED, note="per file (proposal)"),
    Setting("backup_keep_days", 30, int, FIXED, note="per file (proposal)"),
    Setting("stale_temp_hours", 1, int, FIXED, note="left-over gate temp files in the workspace (author)"),
    Setting("secret_value_min_chars", 6, int, FIXED, note="shortest password/secret value recognised"),
    Setting("token_value_min_chars", 12, int, FIXED, note="shortest token value recognised"),
    Setting("repeat_keep_days", 7, int, FIXED, note="repeat keys of note writes (proposal)"),
    Setting("log_keep_days", 30, int, FIXED, note="event and error logs"),
    Setting("closed_session_keep_days", 30, int, FIXED, note="closed session records"),
    Setting("archive_dedupe_months", 12, int, FIXED),
    Setting("kept_engine_versions", 2, int, FIXED, note="active + previous"),
    Setting("update_check_max_per_day", 1, int, FIXED),
    # --- topics, receipts, lesson candidates
    Setting("record_code_chars", 10, int, FIXED,
            note="hex digits of the short code in receipt names and of topic/candidate ids (author)"),
    Setting("receipt_slug_max_chars", 48, int, FIXED, note="label part of a receipt file name (author)"),
    Setting("digest_default_limit", 10, int, FIXED, note="recent receipts returned by default (proposal)"),
    # --- session key and card
    Setting("card_label_max_chars", 80, int, FIXED, note="card label and decider name, one line (author)"),
    Setting("card_write_attempts", 3, int, FIXED,
            note="card or topic file changed under the lock by a non-locking writer: read again (author)"),
    # --- index and search ---------------
    Setting("index_commit_every_files", 200, int, FIXED, note="refresh commits in batches (author)"),
    Setting("search_weight_title", 3.0, float, FIXED, note="title/alias match weight (author)"),
    Setting("search_weight_heading", 2.0, float, FIXED, note="section heading match weight (author)"),
    Setting("search_bm25_k1", 1.2, float, FIXED, note="body term-frequency saturation (author)"),
    Setting("search_bm25_b", 0.75, float, FIXED, note="body length normalisation (author)"),
    Setting("search_units_per_note", 2, int, FIXED, note="sections of one note in one result list (author)"),
    Setting("search_section_max_chars", 2000, int, FIXED, note="delivered section, cut around the match (proposal)"),
    Setting("find_max_results", 10, int, FIXED, note="explicit search (proposal)"),
    Setting("search_max_query_terms", 40, int, FIXED,
            note="rarest query words the vault holds that are used; bounds long messages (proposal)"),
    Setting("auto_search_max_results", 5, int, FIXED, note="automatic search, before the context budget (proposal)"),
    Setting("auto_search_min_message_chars", 3, int, FIXED, note="shorter message: no search (proposal)"),
    Setting("chunk_max_chars", 900, int, FIXED, note="competing piece of a note, chars (owner decision)"),
    Setting("chunk_overlap_chars", 200, int, FIXED, note="repeated between neighbouring pieces (owner decision)"),
    Setting("auto_search_min_shared_words", 2, int, FIXED,
            note="meaningful words a piece shares with a message of two or more (owner decision)"),
    Setting("auto_search_coverage_cap_words", 4, int, FIXED,
            note="coverage denominator: at most this many message words (owner decision)"),
    Setting("auto_search_min_coverage", 0.5, float, FIXED,
            note="shared words / min(message words, cap) (proposal)"),
    Setting("strict_min_coverage", 0.6, float, FIXED,
            note="abstention: rarity-weighted share of the message words the vault holds (proposal)"),
    Setting("strict_min_word_share", 0.5, float, FIXED,
            note="abstention: plain share of all message words a piece matches (proposal)"),
    Setting("strict_rare_max_share", 0.02, float, FIXED,
            note="abstention, one-word message: the word is rare at or below this share of pieces (proposal)"),
    Setting("strict_relative_floor", 0.35, float, FIXED,
            note="abstention: drop results below this share of the best score (proposal)"),
    Setting("search_eval_found_min_ratio", 0.8, float, FIXED, note="closed sets: found in top 3 (proposal)"),
    Setting("search_eval_notfound_min_ratio", 1.0, float, FIXED, note="closed sets: empty when absent (proposal)"),
    Setting("search_eval_negative_max_false", 0, int, FIXED, note="closed sets: wrong matches allowed (proposal)"),
    Setting("search_eval_changed_min_ratio", 0.8, float, FIXED,
            note="closed sets: changed questions passed (proposal)"),
    Setting("search_eval_top", 3, int, FIXED, note="closed sets: results looked at"),
    Setting("index_skip_folders",
            ("node_modules", "__pycache__", "venv", "tmp", "temp", "cache", "trash", "cestino",
             "scratchpad", "outputs"),
            list, FIXED, note="temporary, trash and agent output folders, whole name, folded (author)"),
    Setting("excluded_folders", (), list, VAULT, note="in-vault folder paths the user keeps out of the index"),
    Setting("sensitive_folders_add", (), list, VAULT, note="words/phrases added to the sensitive folder list"),
    Setting("sensitive_folders_remove", (), list, VAULT, note="words/phrases removed from that list"),
    # --- switches ----------------------------------------------------------
    Setting("mode", MODE_FULL, str, VAULT, choices=(MODE_FULL, MODE_FRUGAL, MODE_SILENT)),
    Setting("repetition_guard", True, bool, VAULT),
    Setting("secret_filter", False, bool, VAULT),
    Setting("abstention", False, bool, VAULT),
    Setting("turn_end_line", False, bool, VAULT),
    Setting("interim_save", False, bool, VAULT),
    Setting("person_template", True, bool, VAULT, note="setup and upgrade write the template if missing"),
    Setting("update_check", True, bool, MACHINE),
    # --- event engine and session work
    Setting("turn_end_reminder", "stop", str, VAULT, choices=("stop", "soft"),
            note="stop the agent once, or a line at the next real message"),
    Setting("no_save_marker", "#nonsalvare", str, VAULT,
            note="the user's no-save mark in a message: no reminders, no debt for the session (author)"),
    Setting("interim_save_after_minutes", 180, int, FIXED,
            note="interim_save on: an edit window older than this asks once for an interim save (proposal)"),
    Setting("edit_window_max_paths", 400, int, FIXED, note="paths kept per edit window (author)"),
    Setting("shell_scan_max_files", 4000, int, FIXED,
            note="files a shell edit observation looks at, at most (author)"),
    Setting("error_log_max_entries", 200, int, FIXED, note="hook error log, newest kept (author)"),
    Setting("hook_state_max_entries", 200, int, FIXED,
            note="per list in the hook state file (unknown turns, skipped jobs) (author)"),
    Setting("background_refresh_seconds", 45, int, FIXED,
            note="the background index refresh stops after this (the next one goes on) (author)"),
    # --- context and output guard
    Setting("resume_card_share", 0.3, float, FIXED, note="second opening output: share of the card (author)"),
    Setting("resume_topics_share", 0.5, float, FIXED, note="second opening output: share of the topics (author)"),
    Setting("resume_diary_share", 0.2, float, FIXED, note="second opening output: share of the diary (author)"),
    # --- second opening output, if room is left
    Setting("opening_people_max", 5, int, FIXED, note="person cards at the opening, at most"),
    Setting("opening_people_scan_max", 40, int, FIXED,
            note="person notes the opening may show that it looks at, newest change first (author)"),
    Setting("opening_people_read_max", 400, int, FIXED,
            note="person notes read at the opening at most, private ones included (author)"),
    Setting("person_card_max_chars", 200, int, FIXED, note="one person card line (author)"),
    Setting("opening_map_max_chars", 1500, int, FIXED, note="knowledge map at the opening, label included (author)"),
    Setting("guard_rebuild_rounds", 3, int, FIXED,
            note="output guard: rebuilds with a smaller budget before cutting at item boundaries (author)"),
    # --- installation --------------------------------
    Setting("python_minimum", "3.11", str, FIXED, note="lowest Python the engine runs on"),
    Setting("python_probe_seconds", 10, int, FIXED,
            note="installer: time allowed to measure one candidate interpreter's version (author)"),
    Setting("python_newest_minor", 20, int, FIXED,
            note="installer: highest 3.x minor looked for by name when searching for Python (author)"),
    # --- upgrade and package
    Setting("update_check_interval_hours", 24, int, FIXED,
            note="automatic version query at most once in this many hours"),
    Setting("update_check_timeout_seconds", 5, int, FIXED, note="version query network wait (author)"),
    Setting("package_download_timeout_seconds", 120, int, FIXED, note="package download network wait (author)"),
    Setting("package_max_bytes", 64 * 1024 * 1024, int, FIXED, note="package archive size, at most (author)"),
    Setting("package_max_files", 5000, int, FIXED, note="entries in a package archive, at most (author)"),
    Setting("package_max_unpacked_bytes", 256 * 1024 * 1024, int, FIXED,
            note="unpacked size of a package, at most: an archive bomb is refused whole (author)"),
    Setting("upgrade_child_seconds", 600, int, FIXED,
            note="a setup or migration step run in its own process stops after this (author)"),
    # --- health report ----------------
    Setting("health_names_max", 10, int, FIXED,
            note="names (notes, folders, rules) one human report line lists; the machine output has all (author)"),
    Setting("health_errors_listed", 5, int, FIXED,
            note="newest hook errors the machine output lists: time, event, action, error type (author)"),
)

SETTINGS: Mapping[str, Setting] = {s.key: s for s in _TABLE}

OPENING_BUDGET_CAP: int = SETTINGS["opening_budget"].maximum  # type: ignore[assignment]

_FILE_FORMAT = {VAULT: formats.VAULT_SETTINGS, MACHINE: formats.MACHINE_SETTINGS}


@dataclass(frozen=True)
class Notice:
    """A message for the user: catalogue key plus parameters."""

    key: str
    params: Mapping[str, Any] = field(default_factory=dict)


class SettingsError(Exception):
    """A change cannot be planned; ``notice`` says why."""

    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


@dataclass(frozen=True)
class Loaded:
    """Effective settings (defaults overlaid by both files) and notices."""

    values: Mapping[str, Any]
    notices: tuple[Notice, ...] = ()

    def __getitem__(self, key: str) -> Any:
        return self.values[key]


@dataclass(frozen=True)
class Change:
    """A planned change. ``content`` is the full new file; write it via fsio."""

    key: str
    old: Any
    new: Any
    path: str
    content: bytes
    notices: tuple[Notice, ...] = ()


def default(key: str) -> Any:
    """Default value of ``key`` (KeyError if unknown)."""
    return SETTINGS[key].default


def defaults() -> dict[str, Any]:
    return {s.key: s.default for s in _TABLE}


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def _type_ok(setting: Setting, value: Any) -> bool:
    if setting.kind is bool:
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if setting.kind is int:
        return isinstance(value, int)
    if setting.kind is float:
        return isinstance(value, (int, float))
    if setting.kind is list:  # lists of names; stored as a tuple once applied
        return isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value)
    return isinstance(value, setting.kind)


def validate(key: str, value: Any, *, path: str = "") -> tuple[Any, tuple[Notice, ...]]:
    """Return the value that will be applied for ``key`` and any notices.

    Raises SettingsError for unknown keys, fixed numbers and invalid values.
    A value above the maximum is applied as the maximum (e.g. an opening
    budget above 9,500 is applied as 9,500) and reported.
    """
    setting = SETTINGS.get(key)
    if setting is None:
        raise SettingsError(Notice("settings.unknown_key", {"key": key, "path": path}))
    if setting.scope == FIXED:
        raise SettingsError(Notice("settings.not_adjustable", {"key": key}))
    invalid = Notice("settings.invalid_value", {"key": key, "path": path, "default": setting.default})
    if not _type_ok(setting, value):
        raise SettingsError(invalid)
    if setting.choices is not None and value not in setting.choices:
        raise SettingsError(invalid)
    if setting.minimum is not None and value < setting.minimum:
        raise SettingsError(invalid)
    if setting.kind is list:
        return tuple(value), ()
    if setting.maximum is not None and value > setting.maximum:
        applied = setting.kind(setting.maximum)
        return applied, (Notice("settings.capped", {"key": key, "requested": value, "applied": applied}),)
    return value, ()


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------
class _Unreadable(Exception):
    def __init__(self, notice: Notice):
        super().__init__(notice.key)
        self.notice = notice


def _read_file(path: str, scope: str) -> dict[str, Any] | None:
    """Stored mapping of one settings file; None when the file does not exist.

    Raises _Unreadable for a corrupt file or one written by a newer format.
    """
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        raise _Unreadable(Notice("settings.file_unreadable", {"path": path})) from None
    try:
        text = raw.decode("utf-8")
        if text.startswith("﻿"):
            text = text[1:]
        data = json.loads(text)
    except (UnicodeDecodeError, ValueError):
        raise _Unreadable(Notice("settings.file_unreadable", {"path": path})) from None
    status = formats.check(_FILE_FORMAT[scope], data)
    if status == formats.NEWER:
        raise _Unreadable(Notice("settings.format_newer", {"path": path}))
    if status in (formats.MISSING, formats.INVALID):
        raise _Unreadable(Notice("settings.file_unreadable", {"path": path}))
    stored = data.get(SETTINGS_KEY, {})
    if not isinstance(stored, dict):
        raise _Unreadable(Notice("settings.file_unreadable", {"path": path}))
    # formats.OLDER: no older settings format exists yet; migrations go here.
    return stored


def _apply_file(values: dict[str, Any], notices: list[Notice], path: str | None, scope: str) -> None:
    if path is None:
        return
    try:
        stored = _read_file(path, scope)
    except _Unreadable as exc:
        notices.append(exc.notice)  # whole file falls back to the defaults
        return
    for key, value in (stored or {}).items():
        setting = SETTINGS.get(key)
        if setting is None:
            notices.append(Notice("settings.unknown_key", {"key": key, "path": path}))
            continue
        if setting.scope == FIXED:
            notices.append(Notice("settings.not_adjustable", {"key": key}))
            continue
        if setting.scope != scope:
            notices.append(Notice("settings.wrong_file", {"key": key, "path": path}))
            continue
        try:
            applied, extra = validate(key, value, path=path)
        except SettingsError as exc:
            notices.append(exc.notice)
            continue
        values[key] = applied
        notices.extend(extra)


def load(vault_settings_path: str | None, machine_settings_path: str | None) -> Loaded:
    """Effective settings from the two files (either may be None or missing).

    A corrupt file falls back to the defaults and is reported; a bad entry
    falls back to its default and is reported; nothing raises.
    """
    values = defaults()
    notices: list[Notice] = []
    _apply_file(values, notices, vault_settings_path, VAULT)
    _apply_file(values, notices, machine_settings_path, MACHINE)
    return Loaded(values, tuple(notices))


def stored_keys(vault_settings_path: str) -> frozenset[str] | None:
    """Keys written in the vault settings file (empty when the file does
    not exist); None when it cannot be read or is newer (nothing may be
    added to it then)."""
    try:
        return frozenset(_read_file(vault_settings_path, VAULT) or {})
    except _Unreadable:
        return None


def load_for(vault: str, workspace: paths.Workspace | None = None) -> Loaded:
    """:func:`load` with the standard locations of ``vault``."""
    ws = workspace if workspace is not None else paths.workspace_for(vault)
    return load(paths.vault_layout(vault).vault_settings, ws.machine_settings)


def serialize(scope: str, stored: Mapping[str, Any]) -> bytes:
    """Bytes of a settings file: UTF-8 without BOM, sorted keys, ``\\n`` ends."""
    document = formats.stamp(_FILE_FORMAT[scope], {SETTINGS_KEY: dict(sorted(stored.items()))})
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def plan_change(
    key: str,
    value: Any,
    *,
    vault_settings_path: str,
    machine_settings_path: str,
) -> Change:
    """Validate a change and return old value, new value and new file bytes.

    Refuses (SettingsError) when the target file is corrupt or newer, so a
    user's file is never silently replaced. Entries the engine does not know
    are kept as they are.
    """
    setting = SETTINGS.get(key)
    if setting is None:
        raise SettingsError(Notice("settings.unknown_key", {"key": key, "path": ""}))
    if setting.scope == FIXED:
        raise SettingsError(Notice("settings.not_adjustable", {"key": key}))
    target = vault_settings_path if setting.scope == VAULT else machine_settings_path
    applied, notices = validate(key, value, path=target)
    try:
        stored = _read_file(target, setting.scope) or {}
    except _Unreadable as exc:
        raise SettingsError(exc.notice) from None
    old = load(vault_settings_path, machine_settings_path)[key]
    updated = dict(stored)
    updated[key] = applied
    return Change(key, old, applied, target, serialize(setting.scope, updated), notices)
