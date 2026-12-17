"""Plan, apply, resume and revert an upgrade.

The transaction log (``workspace.transaction_log``; field names shared with
the installer) is written before every step, so
an interrupted run is finished (:meth:`Upgrader.resume`) or undone
(:meth:`Upgrader.revert`) from where it stopped. While it exists every
indicator says "half" (:func:`engine.release.half_transaction`).

Upgrade steps (``step`` in the log)::

    prepared  package verified, nothing written yet
    files     the new version folder is written whole (fsio.write_tree)
    setup     the new package's setup step runs, in its own process, from
              the new version folder (it takes the lock itself, so the
              updater does not hold it)
    commit    under the vault lock: the new package's migration steps are
              computed in their own process, kept in the journal, applied;
              then the active marker changes, last, in one atomic write
    cleanup   older version folders go (active + previous are kept), the
              shortcut is refreshed, the record for a later revert is kept;
              the log is removed

Before ``setup`` the new setup step runs once with ``--plan``: a managed
file changed by hand stops the upgrade before anything else is written.

Revert of a finished upgrade: the previous version's setup step (from its
own folder, still kept) lays its managed files again; then, under the lock,
the reverse migration computed by the **new** version's code in its own
process (or, for a step that cannot be undone by code, the texts kept in the
journal while nothing new was written in the new format) and the active
marker back. Revert of a half upgrade undoes what was done.
"""

from __future__ import annotations

import datetime
import json
import os
import secrets
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from engine import formats, lang, fsio, naming, paths, release, renames, settings
from engine.lang import upgrade_words
from engine.settings import Notice
from engine.upgrade import latest, migrations, package, shortcut

# --- outcomes -------------------------------------------------------------------------
DONE = "done"
SAME = "same"
PLANNED = "plan"
CONFLICT = "conflict"
BUSY = "busy"
REFUSED = "refused"
ERROR = "error"
NOTHING = "nothing"
HALF = "half"  # stopped; the log stays: resume or revert

# --- steps of the log -------------------------------------------------------------------
PREPARED = "prepared"
FILES = "files"
SETUP = "setup"
COMMIT = "commit"
CLEANUP = "cleanup"
ROLLBACK = "rollback"

SETUP_MODULE = "engine.setup"
MIGRATE_MODULE = "engine.upgrade.migrate"

# The setup step's exit statuses.
SETUP_OK = 0
SETUP_STOPPED = 3  # boundaries: number-ok (conflict, other system, a question; nothing written)
SETUP_BUSY = 4  # boundaries: number-ok

# Test hook: called with the name of each point the upgrade passes (crash
# and pause tests, like ``fsio._on_stage``).
_on_step: Optional[Callable[[str], None]] = None


def _step(name: str) -> None:
    if _on_step is not None:
        _on_step(name)


@dataclass(frozen=True)
class Outcome:
    status: str
    source: Optional[str] = None
    target: Optional[str] = None
    notice: Optional[Notice] = None
    notices: tuple[Notice, ...] = ()
    plan: Optional[dict] = None
    details: Mapping[str, Any] = field(default_factory=dict)


class _Stop(Exception):
    """Ends a run with an outcome (the log is left as it is)."""

    def __init__(self, outcome: Outcome):
        super().__init__(outcome.status)
        self.outcome = outcome


def _json(document: Mapping[str, Any]) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class Upgrader:
    """Upgrade operations on one vault. ``python``: the interpreter for the
    separate processes (the running one: the registered interpreter when
    called through the entry file). ``setup_module``: the setup step's
    module (tests give a stand-in)."""

    def __init__(self, vault: str, *, workspace: Optional[paths.Workspace] = None,
                 python: Optional[str] = None, setup_module: str = SETUP_MODULE,
                 now: Optional[Callable[[], datetime.datetime]] = None):
        self.vault = os.path.abspath(vault)
        self.workspace = workspace if workspace is not None else paths.workspace_for(vault)
        self.python = python or sys.executable
        self.setup_module = setup_module
        self.now = now or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.gate = fsio.Gate(self.vault, workspace=self.workspace)
        self.layout = paths.vault_layout(self.vault)

    # ======================================================================
    # public operations
    # ======================================================================
    def plan(self, archive: str, checksum: Optional[str] = None) -> Outcome:
        """What an upgrade with this package would do, file by file and step
        by step. Writes nothing in the vault; the package is unpacked in the
        workspace for the new setup step's plan and removed again."""
        ready = self._ready(archive, checksum)
        if isinstance(ready, Outcome):
            return ready
        pkg, active, steps = ready
        staging = paths.staging_dir(self.workspace, pkg.version)
        upgrade_dir = paths.upgrade_dir(self.workspace)
        made_dir = not os.path.lexists(upgrade_dir)
        try:
            fsio.remove_workspace_tree(self.workspace, staging)
            package.unpack(pkg, self.workspace, staging)
            code, payload = self._setup(staging, active, plan=True)
            changes = self._migrate(staging, migrations.FORWARD, steps) if steps else []
        except _Stop as stop:
            return stop.outcome
        finally:  # the workspace is left as it was found
            try:
                fsio.remove_workspace_tree(self.workspace, upgrade_dir if made_dir else os.path.dirname(staging))
            except OSError:
                pass
        notices = self._trust(payload) + [Notice("upgrade.setup_note", {"text": t}) for t in self._notes_of(payload)]
        status = PLANNED if code == SETUP_OK else (CONFLICT if code == SETUP_STOPPED else ERROR)
        plan = {
            "engine": {"folder": paths.engine_version_relpath(pkg.version),
                       "files": sorted(pkg.installable)},
            "remove": [paths.engine_version_relpath(v) for v in self._to_remove(pkg.version, active)],
            "active": {"from": active, "to": pkg.version},
            "managed": payload,
            "migrations": [dict(_described(pkg, sid), changes=[c["path"] for c in changes_of(changes, sid)])
                           for sid in steps],
        }
        notice = None if status == PLANNED else Notice("upgrade.managed_changed" if status == CONFLICT
                                                        else "upgrade.setup_failed", {})
        return Outcome(status, active, pkg.version, notice, notices, plan)

    def apply(self, archive: str, checksum: Optional[str] = None) -> Outcome:
        """Upgrade with a verified package."""
        ready = self._ready(archive, checksum)
        if isinstance(ready, Outcome):
            return ready
        pkg, active, steps = ready
        log = {
            release.OPERATION: release.UPGRADE, release.FROM: active, release.TO: pkg.version,
            release.STEP: PREPARED, release.STARTED: self._stamp(),
            "id": secrets.token_hex(8), "package": {"path": os.path.abspath(archive), "sha256": pkg.sha256},
            "steps": steps, "created": not os.path.lexists(self.layout.engine_version_dir(pkg.version)),
            "hooks": self._hook_prints(),
        }
        try:
            self._save(log)
        except OSError:
            return Outcome(ERROR, active, pkg.version, Notice("upgrade.log_failed", {}))
        _step(PREPARED)
        return self._run_upgrade(log, pkg)

    def resume(self) -> Outcome:
        """Finish a half operation from its log."""
        log = self._load()
        if log is None:
            return Outcome(NOTHING, release.active_version(self.vault), notice=Notice("upgrade.nothing_half", {}))
        if isinstance(log, Outcome):
            return log
        operation, step = log.get(release.OPERATION), log.get(release.STEP)
        if step == ROLLBACK:
            return self._rollback(log)
        if operation == release.UPGRADE:
            pkg = None
            if step in (PREPARED, FILES):
                pkg = self._package_again(log)
                if isinstance(pkg, Outcome):
                    return pkg
            return self._run_upgrade(log, pkg)
        if operation == release.REVERT:
            return self._run_revert(log)
        return Outcome(REFUSED, notice=Notice("upgrade.half_other",
                                              {"operation": upgrade_words.operation_label(operation)}))

    def revert(self, *, plan_only: bool = False) -> Outcome:
        """Undo a half upgrade, or go back from a finished one to the
        previous version."""
        log = self._load()
        if isinstance(log, Outcome):
            return log
        if log is not None:
            if log.get(release.OPERATION) == release.REVERT:
                return self.resume() if not plan_only else Outcome(PLANNED, log.get(release.FROM),
                                                                   log.get(release.TO), plan={"resume": True})
            if log.get(release.OPERATION) != release.UPGRADE:
                return Outcome(REFUSED, notice=Notice("upgrade.half_other",
                                                      {"operation": upgrade_words.operation_label(
                                                          log.get(release.OPERATION))}))
            if log.get(release.STEP) == CLEANUP:  # already active: finish, then go back
                if plan_only:
                    return Outcome(PLANNED, log.get(release.FROM), log.get(release.TO), plan={"resume": True})
                finished = self._run_upgrade(log, None)
                if finished.status != DONE:
                    return finished
                return self.revert()
            if plan_only:
                return Outcome(PLANNED, log.get(release.FROM), log.get(release.TO),
                               plan={"rollback": log.get(release.STEP)})
            return self._rollback(log)
        record = self._record()
        active = release.active_version(self.vault)
        if record is None or record.get("to") != active:
            return Outcome(REFUSED, active, notice=Notice("upgrade.nothing_to_revert", {}))
        previous = record.get("from")
        if not release.is_version(previous) or release.folder_version(
                self.layout.engine_version_dir(previous)) != previous:
            return Outcome(REFUSED, active, previous, Notice("upgrade.previous_missing", {"version": str(previous)}))
        try:
            changes = self._reverse_changes(record)
        except _Stop as stop:
            return stop.outcome
        left = self._writable_left(previous)
        if plan_only:
            back = renames.planned_back(self.gate) if self._before_renames(previous) else ()
            cards = renames.cards_to_put_back(self.gate) if self._before_renames(previous) else 0
            return Outcome(PLANNED, active, previous, notices=tuple(left), plan={
                "cards_back": cards,
                "active": {"from": active, "to": previous},
                "migrations": [{"id": sid, "changes": [c["path"] for c in changes_of(changes, sid)]}
                               for sid in reversed(record.get("steps", []))],
                "renames": [{"from": p.new, "to": p.old, "shown": f"{p.new_name} → {p.old_name}"}
                            for p in back]})
        log = {release.OPERATION: release.REVERT, release.FROM: active, release.TO: previous,
               release.STEP: SETUP, release.STARTED: self._stamp(), "id": secrets.token_hex(8),
               "steps": list(record.get("steps", [])), "record": record.get("id"), "hooks": self._hook_prints(),
               "writable_left": [lang.message(n.key, **dict(n.params)) for n in left]}
        try:
            self._save(log)
        except OSError:
            return Outcome(ERROR, active, previous, Notice("upgrade.log_failed", {}))
        return self._run_revert(log)

    # ======================================================================
    # upgrade
    # ======================================================================
    def _ready(self, archive: str, checksum: Optional[str]):
        """(package, active version, step ids) or an Outcome that ends here."""
        active = release.active_version(self.vault)
        if active is None:
            return Outcome(REFUSED, notice=Notice("upgrade.not_installed", {}))
        half = self._load()
        if half is not None:
            if isinstance(half, Outcome):
                return half
            return Outcome(REFUSED, active, notice=Notice("upgrade.half_first", {
                "operation": upgrade_words.operation_label(half.get(release.OPERATION)),
                "step": upgrade_words.step_label(half.get(release.STEP))}))
        try:
            pkg = package.verify(archive, checksum)
        except package.Refused as exc:
            return Outcome(REFUSED, active, notice=exc.notice)
        if pkg.version == active:
            return Outcome(SAME, active, pkg.version, Notice("upgrade.same_version", {"version": active}))
        if release.version_key(pkg.version) < release.version_key(active):
            return Outcome(REFUSED, active, pkg.version,
                           Notice("upgrade.older_package", {"version": pkg.version, "active": active}))
        known = release.read_query(self.workspace, active)
        lists = [pkg.releases] + ([known.releases] if known is not None else [])
        if any(r.get(pkg.version) == release.WITHDRAWN for r in lists):
            return Outcome(REFUSED, active, pkg.version, Notice("upgrade.withdrawn", {"version": pkg.version}))
        installed = {f.name: f.version for f in formats.ALL}
        steps, missing = migrations.chain(installed, pkg.formats, pkg.migrations)
        if missing:
            return Outcome(REFUSED, active, pkg.version,
                           Notice("upgrade.migration_missing", {"formats": ", ".join(missing)}))
        return pkg, active, steps

    def _package_again(self, log: Mapping[str, Any]):
        """The package of an interrupted upgrade, verified again (it must be
        the very same file)."""
        info = log.get("package") or {}
        try:
            pkg = package.verify(str(info.get("path", "")))
        except package.Refused as exc:
            return Outcome(REFUSED, log.get(release.FROM), log.get(release.TO),
                           Notice("upgrade.package_gone", {}), (exc.notice,))
        if pkg.sha256 != info.get("sha256") or pkg.version != log.get(release.TO):
            return Outcome(REFUSED, log.get(release.FROM), log.get(release.TO), Notice("upgrade.package_gone", {}))
        return pkg

    def _run_upgrade(self, log: dict, pkg: Optional[package.Package]) -> Outcome:
        source, target = log[release.FROM], log[release.TO]
        folder = self.layout.engine_version_dir(target)
        notices: list[Notice] = []
        try:
            if log[release.STEP] in (PREPARED, FILES):
                assert pkg is not None
                self._write_folder(log, pkg)
                _step(FILES)
                code, payload = self._setup(folder, source, plan=True)
                if code != SETUP_OK:
                    undone = self._undo_files(log)
                    status = CONFLICT if code == SETUP_STOPPED else (BUSY if code == SETUP_BUSY else ERROR)
                    key = {CONFLICT: "upgrade.managed_changed", BUSY: "upgrade.busy"}.get(status, "upgrade.setup_failed")
                    return Outcome(status, source, target, Notice(key, {}), undone, details={"setup": payload})
                self._advance(log, SETUP)
            if log[release.STEP] == SETUP:
                _step(SETUP)
                code, payload = self._setup(folder, source, plan=False)
                if code != SETUP_OK:
                    return self._setup_stopped(log, code, payload)
                self._note_trust(log, payload)
                self._note_setup(log, payload)
                self._commit(log, folder, forward=True)
            if log[release.STEP] == COMMIT:  # resumed after the lock was taken
                self._commit(log, folder, forward=True)
            if log[release.STEP] == CLEANUP:
                notices += self._cleanup_upgrade(log)
        except _Stop as stop:
            return stop.outcome
        notices += self._trust_notices(log) + self._setup_notices(log)
        return Outcome(DONE, source, target, Notice("upgrade.done", {"from": source, "to": target}), tuple(notices))

    def _write_folder(self, log: dict, pkg: package.Package) -> None:
        self._advance(log, FILES)
        rel = paths.engine_version_relpath(pkg.version)
        folder = self.layout.engine_version_dir(pkg.version)
        files = pkg.installable
        if os.path.lexists(folder):
            if package.folder_matches(folder, files):
                return
            if pkg.version in (release.active_version(self.vault),):
                raise _Stop(Outcome(ERROR, log[release.FROM], pkg.version, Notice("upgrade.folder_failed", {})))
            removed = fsio.remove_tree(self.gate, rel)  # a kept or broken folder of that version
            self._check(removed, log)
        written = fsio.write_tree(self.gate, rel, files)
        self._check(written, log)
        if not package.folder_matches(folder, files):
            raise _Stop(Outcome(ERROR, log[release.FROM], pkg.version, Notice("upgrade.folder_failed", {})))

    def _undo_files(self, log: dict) -> tuple[Notice, ...]:
        """Remove a version folder this upgrade made and the log (nothing
        else was written)."""
        if log.get("created"):
            self._check(fsio.remove_tree(self.gate, paths.engine_version_relpath(log[release.TO])), log)
        self._drop_log()
        return ()

    def _setup_stopped(self, log: dict, code: int, payload: Optional[dict]) -> Outcome:
        source, target = log[release.FROM], log[release.TO]
        if code in (SETUP_STOPPED, SETUP_BUSY):  # nothing written: undo cleanly
            self._undo_files(log)
            status = CONFLICT if code == SETUP_STOPPED else BUSY
            key = "upgrade.managed_changed" if status == CONFLICT else "upgrade.busy"
            return Outcome(status, source, target, Notice(key, {}), details={"setup": payload})
        return Outcome(HALF, source, target, Notice("upgrade.setup_failed", {}), details={"setup": payload})

    def _commit(self, log: dict, folder: str, *, forward: bool) -> None:
        """Migration and active marker under the vault lock."""
        try:
            with self.gate.locked():
                if log[release.STEP] != COMMIT:
                    self._advance(log, COMMIT)
                _step("locked")
                journal = self._journal(log["id"])
                if journal is None:
                    if forward:
                        changes = self._migrate(folder, migrations.FORWARD, list(log.get("steps", [])))
                    else:
                        changes = self._reverse_changes(self._record() or {})
                    journal = self._keep_journal(log["id"], changes)
                    _step("journaled")
                for change in journal:
                    self._apply_change(log, change, back=False)
                    _step("changed")
                if not forward:
                    self._names_back(log)
                target = log[release.TO]
                if release.active_version(self.vault) != target:
                    self._check(self.gate.write(paths.active_marker_relpath(), target + "\n"), log)
                _step("active")
                self._advance(log, CLEANUP)
        except fsio.Busy:
            raise _Stop(Outcome(HALF, log[release.FROM], log[release.TO], Notice("upgrade.busy_half", {}))) from None
        except OSError:
            raise _Stop(Outcome(HALF, log[release.FROM], log[release.TO], Notice("upgrade.log_failed", {}))) from None

    def _cleanup_upgrade(self, log: dict) -> list[Notice]:
        _step(CLEANUP)
        source, target = log[release.FROM], log[release.TO]
        notices: list[Notice] = []
        made = shortcut.write(self.gate)
        if made.notice is not None and made.status not in (fsio.WRITTEN, fsio.UNCHANGED):
            notices.append(made.notice)
        for version in self._to_remove(target, source):
            removed = fsio.remove_tree(self.gate, paths.engine_version_relpath(version))
            if not removed.ok:
                notices.append(Notice("upgrade.old_folder_kept", {"version": version}))
        record = formats.stamp(formats.UPGRADE_RECORD, {
            "id": log["id"], "from": source, "to": target, "steps": list(log.get("steps", [])),
            "finished": self._stamp()})
        self._write_workspace(paths.last_upgrade_record(self.workspace), _json(record))
        self._drop_journals(keep=log["id"])
        latest.clear_downloads(self.workspace)
        self._drop_log()
        _step("done")
        return notices

    def _to_remove(self, target: str, previous: str) -> list[str]:
        """Version folders beyond the active and the previous one (``kept_engine_versions``)."""
        keep = {target, previous}
        return [v for v in release.engine_versions(self.vault) if v not in keep]

    # ======================================================================
    # revert and rollback
    # ======================================================================
    def _run_revert(self, log: dict) -> Outcome:
        source, target = log[release.FROM], log[release.TO]
        notices: list[Notice] = []
        try:
            if log[release.STEP] == SETUP:
                _step(SETUP)
                code, payload = self._setup(self.layout.engine_version_dir(target), source, plan=False)
                if code != SETUP_OK:
                    if code in (SETUP_STOPPED, SETUP_BUSY):
                        self._drop_log()
                        status = CONFLICT if code == SETUP_STOPPED else BUSY
                        return Outcome(status, source, target, Notice(
                            "upgrade.managed_changed" if status == CONFLICT else "upgrade.busy", {}),
                            details={"setup": payload})
                    return Outcome(HALF, source, target, Notice("upgrade.setup_failed", {}), details={"setup": payload})
                self._note_trust(log, payload)
                self._note_setup(log, payload)
                self._older_ignore(log, target)
                log["notes"] = list(log.get("notes") or []) + [
                    t for t in log.get("writable_left") or [] if isinstance(t, str)]
            if log[release.STEP] in (SETUP, COMMIT):
                self._commit(log, self.layout.engine_version_dir(source), forward=False)
            if log[release.STEP] == CLEANUP:
                _step(CLEANUP)
                record = self._record()
                self._remove_workspace(paths.last_upgrade_record(self.workspace))
                self._drop_journals(keep=None)
                if record is not None:
                    self._remove_workspace(paths.journal_file(self.workspace, record["id"]))
                self._drop_log()
                _step("done")
        except _Stop as stop:
            return stop.outcome
        notices += self._trust_notices(log) + self._setup_notices(log)
        return Outcome(DONE, source, target, Notice("upgrade.reverted", {"from": source, "to": target}),
                       tuple(notices))

    def _reverse_changes(self, record: Mapping[str, Any]) -> list[dict]:
        """The changes that take the vault back over the steps of the last
        upgrade, computed by the new version's code in its own process; a
        step without code to go back uses the kept texts while nothing new
        was written in the new format. _Stop with the reason otherwise."""
        steps = list(record.get("steps", []))
        if not steps:
            return []
        active = record.get("to")
        output = self._child(self.layout.engine_version_dir(str(active)), MIGRATE_MODULE,
                             ["--vault", self.vault, "--direction", migrations.BACKWARD,
                              "--steps", ",".join(reversed(steps))])
        kept = self._journal(str(record.get("id"))) or []
        changes: list[dict] = []
        for entry in output.get("steps", []):
            sid = entry.get("id")
            if not entry.get("irreversible"):
                changes += [dict(c, step=sid) for c in entry.get("changes", [])]
                continue
            mine = [c for c in kept if c.get("step") == sid]
            newer = set(entry.get("newer", []))
            written = (newer - {c["path"] for c in mine}) | {
                c["path"] for c in mine if self._fingerprint(c["path"]) != c["after"]}
            if written:
                raise _Stop(Outcome(REFUSED, record.get("to"), record.get("from"),
                                    Notice("upgrade.cannot_revert", {"step": str(sid)}),
                                    (Notice("upgrade.revert_options", {"version": str(record.get("to"))}),),
                                    details={"written": sorted(written)}))
            changes += [{"path": c["path"], "expected": c["after"], "text": c["before_text"], "step": sid}
                        for c in reversed(mine)]
        return changes

    def _rollback(self, log: dict) -> Outcome:
        """Undo a half upgrade (its step is in the log; ``rollback`` marks a
        rollback that was itself interrupted)."""
        source, target = log[release.FROM], log[release.TO]
        if log[release.STEP] != ROLLBACK:
            log["rolled_from"] = log[release.STEP]
            self._advance(log, ROLLBACK)
        _step(ROLLBACK)
        at = log.get("rolled_from")
        try:
            if at == COMMIT:
                try:
                    with self.gate.locked():
                        for change in reversed(self._journal(log["id"]) or []):
                            self._apply_change(log, change, back=True)
                        if release.active_version(self.vault) != source:
                            self._check(self.gate.write(paths.active_marker_relpath(), source + "\n"), log)
                except fsio.Busy:
                    return Outcome(HALF, source, target, Notice("upgrade.busy_half", {}))
            if at in (SETUP, COMMIT):
                code, payload = self._setup(self.layout.engine_version_dir(source), source, plan=False)
                if code != SETUP_OK:
                    return Outcome(HALF, source, target, Notice("upgrade.setup_failed", {}), details={"setup": payload})
            if log.get("created"):
                self._check(fsio.remove_tree(self.gate, paths.engine_version_relpath(target)), log)
            self._remove_workspace(paths.journal_file(self.workspace, log["id"]))
            self._drop_log()
        except _Stop as stop:
            return stop.outcome
        _step("done")
        return Outcome(DONE, target, source, Notice("upgrade.rolled_back", {"from": target, "to": source}))

    @staticmethod
    def _before_renames(version: Any) -> bool:
        return renames.before(version)

    def _names_back(self, log: dict) -> None:
        """Going back to a version before the role renames: the recorded
        names go back, under the lock the caller holds, before the active
        version changes (a cut run does it again: each step is checked
        first). What could not go back is said in the result."""
        if not self._before_renames(log.get(release.TO)):
            return
        done = renames.undo(self.gate)
        notes = list(log.get("notes") or [])
        for notice in done.notices:
            line = lang.message(notice.key, **dict(notice.params))
            if line not in notes:
                notes.append(line)
        log["notes"] = notes
        if done.failed:
            raise _Stop(Outcome(HALF, log.get(release.FROM), log.get(release.TO),
                                done.notices[-1] if done.notices else Notice("upgrade.folder_failed", {})))
        _step("names_back")

    # ======================================================================
    # migration changes and the journal
    # ======================================================================
    def _migrate(self, folder: str, direction: str, steps: list[str]) -> list[dict]:
        if not steps:
            return []
        output = self._child(folder, MIGRATE_MODULE, ["--vault", self.vault, "--direction", direction,
                                                      "--steps", ",".join(steps)])
        return [dict(c, step=entry.get("id")) for entry in output.get("steps", []) for c in entry.get("changes", [])]

    def _keep_journal(self, transaction_id: str, changes: list[dict]) -> list[dict]:
        """Keep the texts before and after each change (before any is
        applied), so it can be finished or undone after an interruption."""
        journal = []
        for change in changes:
            path = paths.normalize_relpath(change["path"])
            try:
                before = self.gate.read(path).text
            except (FileNotFoundError, fsio.Unreadable, OSError):
                raise _Stop(Outcome(ERROR, notice=Notice("upgrade.migration_failed", {"path": path}))) from None
            text = fsio.normalize_text(change["text"])
            journal.append({"step": change.get("step"), "path": path, "before": change["expected"],
                            "after": fsio.fingerprint(text), "before_text": before, "after_text": text})
        self._write_workspace(paths.journal_file(self.workspace, transaction_id),
                              _json(formats.stamp(formats.UPGRADE_JOURNAL, {"changes": journal})))
        return journal

    def _journal(self, transaction_id: str) -> Optional[list[dict]]:
        try:
            with open(paths.journal_file(self.workspace, transaction_id), "rb") as handle:
                doc = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if formats.check(formats.UPGRADE_JOURNAL, doc) != formats.OK or not isinstance(doc.get("changes"), list):
            return None
        return doc["changes"]

    def _apply_change(self, log: dict, change: Mapping[str, Any], *, back: bool) -> None:
        """Apply one kept change (or undo it). Done already: nothing; the
        file in neither state: stop with a conflict (someone else wrote it)."""
        if "before_text" not in change:  # a reverse change computed for a revert
            done, start, text = fsio.fingerprint(change["text"]), change["expected"], change["text"]
        elif back:
            done, start, text = change["before"], change["after"], change["before_text"]
        else:
            done, start, text = change["after"], change["before"], change["after_text"]
        current = self._fingerprint(change["path"])
        if current == done:
            return
        if current != start:
            raise _Stop(Outcome(HALF, log.get(release.FROM), log.get(release.TO),
                                Notice("upgrade.migration_conflict", {"path": change["path"]})))
        self._check(self.gate.write(change["path"], text, expected=start), log)

    def _fingerprint(self, path: str) -> Optional[str]:
        try:
            return self.gate.read(path).fingerprint
        except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
            return None

    def _drop_journals(self, *, keep: Optional[str]) -> None:
        folder = paths.upgrade_dir(self.workspace)
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for name in names:
            if name.startswith(paths.JOURNAL_PREFIX) and name.endswith(paths.JOURNAL_SUFFIX):
                if keep is not None and name == os.path.basename(paths.journal_file(self.workspace, keep)):
                    continue
                self._remove_workspace(os.path.join(folder, name))

    # ======================================================================
    # separate processes
    # ======================================================================
    def _setup(self, folder: str, source: str, *, plan: bool) -> tuple[int, Optional[dict]]:
        """Run a setup step from ``folder`` (its own process, its own lock)."""
        args = ["--vault", self.vault, "--upgrade-from", source, "--json"] + (["--plan"] if plan else [])
        return self._process(folder, self.setup_module, args, plan=plan)

    def _child(self, folder: str, module: str, args: list[str]) -> dict:
        code, payload = self._process(folder, module, args, plan=True)
        if code != 0 or payload is None or "error" in payload:
            raise _Stop(Outcome(ERROR, notice=Notice("upgrade.migration_failed", {"path": str(
                (payload or {}).get("id") or (payload or {}).get("error") or "")})))
        return payload

    def _process(self, folder: str, module: str, args: list[str], *, plan: bool) -> tuple[int, Optional[dict]]:
        """``<python> -m <module> <args>`` with ``folder`` as working folder
        (its ``engine`` package is the one imported), the byte-code cache in
        the workspace (never in the vault), no inherited Python path."""
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSAFEPATH", "PYTHONSTARTUP", "PYTHONINSPECT")}
        env.update(paths.pycache_environment(self.workspace))
        if plan:
            env["PYTHONDONTWRITEBYTECODE"] = "1"
        argv = [self.python, "-m", module] + args
        try:
            done = subprocess.run(argv, cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=float(settings.default("upgrade_child_seconds")), close_fds=True)
        except (OSError, subprocess.SubprocessError):
            return -1, None
        try:
            payload = json.loads(done.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            payload = None
        return done.returncode, payload if isinstance(payload, dict) else None

    @staticmethod
    def _trust(payload: Optional[Mapping[str, Any]]) -> list[Notice]:
        """A setup step that says itself a new trust step is needed."""
        if isinstance(payload, Mapping) and payload.get("trust_required"):
            return [Notice("upgrade.trust_step", {})]
        return []

    def _hook_prints(self) -> dict[str, str]:
        """Fingerprints of our hook registrations, from the managed file
        registry (the canonical form of our handlers: their command, events
        and timeouts). Empty when there is no readable registry."""
        try:
            doc = json.loads(self.gate.read(paths.managed_registry_relpath()).text)
        except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
            return {}
        entries = doc.get("files") if isinstance(doc, dict) else None
        return {str(e.get("path")): str(e.get("fingerprint")) for e in (entries or [])
                if isinstance(e, dict) and e.get("kind") == "hooks"}

    def _note_trust(self, log: dict, payload: Optional[Mapping[str, Any]]) -> None:
        """After a setup step: did the client's hook registrations change? Kept in the log so a resumed run
        still says it."""
        log["trust"] = bool(self._trust(payload)) or self._hook_prints() != log.get("hooks", {})

    @staticmethod
    def _trust_notices(log: Mapping[str, Any]) -> list[Notice]:
        return [Notice("upgrade.trust_step", {})] if log.get("trust") else []

    # The setup step's advice and warnings for the user (the root .gitignore
    # suggestion, a section left in it...) reach the upgrade's and the
    # revert's result, the human output and the shortcut. They come as text
    # rendered by the setup step's own version (the running engine may not
    # know its message keys). The sensitive folders are said at installation
    # only.
    _NOT_CARRIED = ("setup.sensitive_folders",)

    @classmethod
    def _notes_of(cls, payload: Optional[Mapping[str, Any]]) -> list[str]:
        if not isinstance(payload, Mapping):
            return []
        notes = [str(n.get("message")) for n in payload.get("notices") or []
                 if isinstance(n, Mapping) and isinstance(n.get("message"), str)
                 and n.get("key") not in cls._NOT_CARRIED]
        if isinstance(payload.get("ignore_suggestion_message"), str):
            notes.append(payload["ignore_suggestion_message"])
        return notes

    def _note_setup(self, log: dict, payload: Optional[Mapping[str, Any]]) -> None:
        """Kept in the log so a resumed run still says them."""
        log["notes"] = self._notes_of(payload)

    @staticmethod
    def _setup_notices(log: Mapping[str, Any]) -> list[Notice]:
        return [Notice("upgrade.setup_note", {"text": t}) for t in log.get("notes") or [] if isinstance(t, str)]

    def _writable_left(self, target: str) -> list[Notice]:
        """Going back to a version before Codex's writable folders were
        known (``paths.CODEX_WRITABLE_SINCE``): the line the user said yes to
        stays (that version needs it as much), but its setup step drops the
        registry entry, so a later removal would leave it. Said in the plan
        and the result, with the folders to take out by hand then."""
        if release.version_key(target) >= release.version_key(paths.CODEX_WRITABLE_SINCE):
            return []
        try:
            doc = json.loads(self.gate.read(paths.managed_registry_relpath()).text)
        except (FileNotFoundError, fsio.Unreadable, OSError, ValueError):
            return []
        entries = doc.get("files") if isinstance(doc, dict) else None
        return [Notice("upgrade.codex_writable_left", {
            "path": str(e.get("path")), "version": target, "roots": ", ".join(str(r) for r in e["roots"])})
            for e in (entries if isinstance(entries, list) else [])
            if isinstance(e, dict) and e.get("kind") == "writable" and isinstance(e.get("roots"), list)
            and e["roots"]]

    def _older_ignore(self, log: dict, target: str) -> None:
        """Going back to a version before the system folder's own ignore
        file: that version writes its section into the root ``.gitignore``
        again (its own setup step) and knows neither the own ignore
        file nor the registry's shared part. Both go when they are still as
        written; the result says what the older version does."""
        if release.version_key(target) >= release.version_key(paths.OWN_IGNORE_SINCE):
            return
        notes = list(log.get("notes") or [])
        own = paths.own_ignore_relpath()
        try:
            text = self.gate.read(own).text
            lines = [ln for ln in fsio.normalize_text(text).split("\n") if ln and not ln.startswith("#")]
            if lines == list(paths.own_ignore_patterns()):
                self.gate.remove(own)
        except (FileNotFoundError, OSError, ValueError, fsio.Unreadable):
            pass
        try:
            self.gate.remove(paths.shared_registry_relpath())
        except (OSError, ValueError):
            pass
        note = lang.message("upgrade.revert_old_ignore", version=target)
        if note not in notes:
            notes.append(note)
        log["notes"] = notes

    # ======================================================================
    # log, record, workspace files
    # ======================================================================
    def _stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    def _load(self):
        """The log as a dict, None, or an Outcome for one that cannot be
        read (it is not guessed at; the user decides)."""
        found = release.read_transaction(self.workspace)
        if found is None:
            return None
        if not found.readable:
            return Outcome(REFUSED, notice=Notice("upgrade.log_unreadable", {}))
        if found.operation == release.INSTALL:
            return Outcome(REFUSED, notice=Notice("upgrade.half_install", {"entry": naming.ENTRY_FILE}))
        data = dict(found.data)
        needed = (release.FROM, release.TO, release.STEP, "id")
        if not all(isinstance(data.get(k), str) for k in needed) or not release.is_version(data[release.TO]) \
                or not release.is_version(data[release.FROM]):
            return Outcome(REFUSED, notice=Notice("upgrade.log_unreadable", {}))
        try:
            paths.journal_file(self.workspace, data["id"])
        except ValueError:
            return Outcome(REFUSED, notice=Notice("upgrade.log_unreadable", {}))
        return data

    def _save(self, log: dict) -> None:
        log["updated"] = self._stamp()
        self._write_workspace(self.workspace.transaction_log, release.transaction_bytes(log))

    def _advance(self, log: dict, step: str) -> None:
        log[release.STEP] = step
        try:
            self._save(log)
        except OSError:
            raise _Stop(Outcome(HALF, log.get(release.FROM), log.get(release.TO),
                                Notice("upgrade.log_failed", {}))) from None

    def _drop_log(self) -> None:
        self._remove_workspace(self.workspace.transaction_log)

    def _record(self) -> Optional[dict]:
        try:
            with open(paths.last_upgrade_record(self.workspace), "rb") as handle:
                doc = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if formats.check(formats.UPGRADE_RECORD, doc) != formats.OK:
            return None
        if not all(isinstance(doc.get(k), str) for k in ("id", "from", "to")) or not isinstance(doc.get("steps"), list):
            return None
        return doc

    def _write_workspace(self, path: str, data: bytes) -> None:
        fsio.write_workspace_file(self.workspace, path, data)

    def _remove_workspace(self, path: str) -> None:
        try:
            fsio.remove_workspace_file(self.workspace, path)
        except OSError:
            pass

    @staticmethod
    def _check(result: fsio.WriteResult, log: Mapping[str, Any]) -> None:
        """A failed write stops the run; the log stays (resume or revert)."""
        if not result.ok:
            raise _Stop(Outcome(HALF, log.get(release.FROM), log.get(release.TO),
                                result.notice or Notice("upgrade.folder_failed", {})))


def changes_of(changes: list[dict], step_id: str) -> list[dict]:
    return [c for c in changes if c.get("step") == step_id]


def _described(pkg: package.Package, step_id: str) -> dict:
    return next((dict(s) for s in pkg.migrations if s.get("id") == step_id), {"id": step_id})
