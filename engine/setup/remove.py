"""Removal.

The managed area goes: the engine folder (every version, the active
version mark, the managed file registry), the entry file, our block in the
instruction files (text outside the marks stays), the import file setup
made, our skill copies, our hook handlers (every other handler and key
stays), the folders setup added to Codex's writable folders (every other
setting stays), our own ignore file in the system folder (the vault's root
``.gitignore`` is the user's and is never touched, owner decision a). The machine area goes too unless the user
keeps it (``keep_machine``); its lock file stays (never deleted). The local
area, the notes, the memory files and the receipts are never touched: the
starter notes' mark stays, so installing again does not write them again.

Planned first, like the installation: a managed file changed by hand stops
the removal before anything is removed (``force`` removes it anyway).
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional

from engine import fsio, naming, paths
from engine.clients import spec
from engine.settings import Notice
from engine.setup import assets, block, claude_permission, codex_config, managed
from engine.setup import entry as entry_mod
from engine.setup import hooks as hook_reg
from engine.setup.install import (BUSY, CONFLICT, DONE, ERROR, KEEP, PLAN, REMOVE, REMOVE_MODE, SAME, STOPPED,
                                  UNCHANGED, WRITE, Report, Step, _check, _read, _Stop,
                                  pending_operation, unreadable_notice)

UNINSTALL = "uninstall"


def _file_removal(gate: fsio.Gate, rel: str, kind: str, prints: set[str], force: bool) -> Optional[Step]:
    current = _read(gate, rel)
    if current is None:
        return None
    if current.fingerprint in prints or force:
        return Step(kind, rel, REMOVE, run=lambda: _check(gate.remove(rel), rel))
    return Step(kind, rel, CONFLICT, notice=Notice("setup.managed_modified", {"path": rel}))


def _block_steps(gate: fsio.Gate, clients: list[spec.ClientSpec], registry: Optional[managed.Registry],
                 force: bool) -> list[Step]:
    """The block out of the shared file and of every client's own
    instruction file (each path once)."""
    steps: list[Step] = []
    names: list[str] = []
    for client in clients:
        preview = block.remove(gate.root, client, force=force, preview=True, gate=gate)
        for change in preview.files:
            if change.action in (block.MODIFIED, block.AMBIGUOUS) and change.path not in [s.path for s in steps]:
                steps.append(Step("block", change.path, CONFLICT, notice=change.notice))
        for rel in [spec.SHARED_INSTRUCTION_FILE] + ([client.own_instruction_file] if client.own_instruction_file
                                                      else []):
            if rel not in names:
                names.append(rel)
    if steps:
        return steps
    for rel in names:
        current = _read(gate, rel)
        if current is None:
            continue
        action, after = block.removed_text(fsio.normalize_text(current.text), force=force)
        known_block = registry.get(rel, managed.BLOCK) if registry else None
        known_import = registry.get(rel, managed.IMPORT) if registry else None
        text = after if action == block.REMOVED else fsio.normalize_text(current.text)
        if known_import is not None and known_import.created and fsio.fingerprint(text) == known_import.fingerprint:
            steps.append(Step("import", rel, REMOVE, run=lambda r=rel: _check(gate.remove(r), r)))
            continue
        if action != block.REMOVED:
            continue
        if known_block is not None and known_block.created and not text.strip():
            steps.append(Step("block", rel, REMOVE, run=lambda r=rel: _check(gate.remove(r), r)))
            continue
        steps.append(Step("block", rel, WRITE, run=lambda r=rel, t=text, e=current.fingerprint:
                          _check(gate.write(r, t, expected=e), r)))
    return steps


def _skill_steps(gate: fsio.Gate, client: spec.ClientSpec, registry: Optional[managed.Registry],
                 force: bool) -> tuple[list[Step], list[str]]:
    steps: list[Step] = []
    folders: list[str] = []
    entries = registry.of_kind(managed.SKILL) if registry else []
    if not entries and (registry is None or not registry.readable):
        # no registry: files that are exactly the package's copies are ours
        for skills_dir in dict.fromkeys([client.skills_dir] + [c.skills_dir for c in spec.CLIENTS.values()]):
            for skill in assets.skill_names():
                for rel, text in assets.skill_files(skill).items():
                    entries.append(managed.Entry(skills_dir + "/" + skill + "/" + rel, managed.SKILL,
                                                 fsio.fingerprint(text)))
    for entry in entries:
        step = _file_removal(gate, entry.path, "skill", {entry.fingerprint}, force)
        if step is None:
            continue
        if step.action == CONFLICT and registry is None:
            continue  # not known to be ours: the user's file
        steps.append(step)
        folders.append(entry.path.rpartition("/")[0])
    return steps, sorted(set(folders), key=len, reverse=True)


def _hooks_steps(gate: fsio.Gate, registry: Optional[managed.Registry]) -> list[Step]:
    steps: list[Step] = []
    clients = sorted({e.client for e in registry.of_kind(managed.HOOKS) if e.client in spec.HOOKS}) \
        if registry else []
    for client_id in clients or sorted(spec.HOOKS):
        rel = spec.get(client_id).hook_registry_file
        found = _read(gate, rel)
        if found is None or not found.text.strip():
            continue
        try:
            current: Any = json.loads(found.text)
        except ValueError:
            continue
        entry = registry.get(rel, managed.PERMISSION) if registry is not None else None
        ours_rules = [r for r in claude_permission.decode(entry.fingerprint)
                      if r in claude_permission.allowed(current)] if entry is not None else []
        if not hook_reg.well_formed(current, client_id) or (
                hook_reg.ours_print(current, client_id) is None and not ours_rules):
            continue
        document = hook_reg.merged(current, "", gate.root, client_id, remove=True)
        if ours_rules:  # the allow rules setup added only (1.0.1), even when our hooks went by hand
            document = claude_permission.without_rules(document, ours_rules)
        known = registry.get(rel, managed.HOOKS) if registry else None
        if not document and known is not None and known.created:
            steps.append(Step("hooks", rel, REMOVE, run=lambda r=rel: _check(gate.remove(r), r)))
            continue
        text = _earlier_text(gate, rel, document) or hook_reg.dump(document)
        steps.append(Step("hooks", rel, WRITE, run=lambda r=rel, t=text, e=found.fingerprint:
                          _check(gate.write(r, t, expected=e), r)))
    return steps


def _writable_steps(gate: fsio.Gate, registry: Optional[managed.Registry], notices: list[Notice]) -> list[Step]:
    """The folders setup added to Codex's writable folders, out (exactly
    those: this computer's workspace and the user's own folders it copied
    in, so the vault's settings are as before; a file setup made and left
    empty goes). Without a registry entry nothing is known to be ours:
    nothing is touched. A file that cannot be read or edited safely is left
    as it is and the user is told which folders to take out."""
    steps: list[Step] = []

    def say(notice: Notice) -> None:
        if notice not in notices:
            notices.append(notice)

    for entry in (registry.of_kind(managed.WRITABLE) if registry is not None else []):
        roots = ", ".join(entry.roots)
        try:
            found = _read(gate, entry.path)
        except (OSError, fsio.Unreadable, ValueError):
            say(Notice("setup.codex_writable_left", {"path": entry.path, "roots": roots}))
            continue
        if found is None:
            continue
        current = fsio.normalize_text(found.text)
        text = codex_config.remove(current, entry.roots)
        if text is None:
            if codex_config.still_there(current, entry.roots):
                say(Notice("setup.codex_writable_left", {"path": entry.path, "roots": roots}))
            continue
        if entry.created and not text.strip():  # the step line says it: the whole file goes
            steps.append(Step("writable", entry.path, REMOVE, run=lambda r=entry.path: _check(gate.remove(r), r)))
            continue
        say(Notice("setup.codex_writable_removed", {"path": entry.path, "roots": roots}))
        if len(entry.roots) > 1:
            say(Notice("setup.codex_writable_removed_copied", {}))
        steps.append(Step("writable", entry.path, WRITE, run=lambda r=entry.path, t=text, e=found.fingerprint:
                          _check(gate.write(r, t, expected=e), r)))
    return steps


def _earlier_text(gate: fsio.Gate, rel: str, document: dict) -> Optional[str]:
    """The newest backup of the file that holds exactly ``document``: the
    user's own text with its own layout, given back as it was (best effort;
    without such a backup the document is written in the installer's layout)."""
    for path in fsio.list_backups(gate.workspace, rel):
        try:
            with open(path, "rb") as handle:
                text = fsio.decode(handle.read(), path).text
            if json.loads(text) == document:
                return text
        except (OSError, ValueError, fsio.Unreadable):
            continue
    return None


def uninstall(vault: str, *, plan: bool = False, keep_machine: bool = False, force: bool = False,
              client: spec.ClientSpec = spec.CLAUDE_CODE) -> Report:
    root = os.path.abspath(vault)
    report = Report(UNINSTALL, ERROR, root, mode=REMOVE_MODE, client=client.id)
    if not os.path.isdir(root):
        report.findings.append(Notice("setup.no_vault", {"path": root}))
        return report
    gate = fsio.Gate(root)
    operation = pending_operation(gate.workspace)
    if operation is not None and operation != "install":  # --force is for managed files only
        report.status = STOPPED
        report.findings.append(Notice("setup.pending_operation", {"operation": operation,
                                                                  "entry": naming.ENTRY_FILE}))
        return report

    def planned() -> list[Step]:
        try:
            registry = managed.read(gate)
            if registry is None:  # a cloned vault: the part that came with it
                registry = managed.read(gate, paths.shared_registry_relpath())
        except (OSError, ValueError):
            registry = None
        if registry is not None and not registry.readable:
            registry = None
        if registry is not None:
            for rejected in registry.rejected:
                notice = Notice("setup.registry_entry_ignored", {"path": rejected})
                if notice not in report.notices:
                    report.notices.append(notice)
        steps: list[Step] = []
        prints = {fsio.fingerprint(entry_mod.render())}
        if registry is not None:
            prints |= {e.fingerprint for e in registry.of_kind(managed.ENTRY)}
        entry_step = _file_removal(gate, paths.entry_relpath(), "entry", prints, force)
        if entry_step is not None:
            steps.append(entry_step)
        for entry in (registry.of_kind(managed.SHORTCUT) if registry is not None else []):
            shortcut_step = _file_removal(gate, entry.path, managed.SHORTCUT, {entry.fingerprint}, force)
            if shortcut_step is not None:
                steps.append(shortcut_step)
        installed = [spec.get(c) for c in dict.fromkeys(
            [client.id] + sorted({e.client for e in (registry.of_kind(managed.HOOKS) if registry else [])
                                  if e.client in spec.HOOKS}))]
        steps += _block_steps(gate, installed, registry, force)
        skill_steps, folders = _skill_steps(gate, client, registry, force)
        steps += skill_steps
        if any(s.action == REMOVE for s in skill_steps):
            def tidy() -> None:
                # only our own skill folders: the walk up stops at the client's skills folder
                skills_dirs = tuple(c.skills_dir for c in spec.CLIENTS.values())
                for folder in folders:
                    fsio.remove_empty_folders(gate, folder, keep=skills_dirs)
            steps.append(Step("skill", client.skills_dir, SAME, run=tidy))
        steps += _hooks_steps(gate, registry)
        steps += _writable_steps(gate, registry, report.notices)
        made = managed.created_folders(registry)
        if made:
            def tidy_client_folders() -> None:
                # deepest first; the walk up never passes a folder that was there before
                for folder in sorted(made, key=lambda f: f.count("/"), reverse=True):
                    parents = ["/".join(folder.split("/")[:i]) for i in range(1, folder.count("/") + 1)]
                    fsio.remove_empty_folders(gate, folder, keep=tuple(p for p in parents if p not in made))
            steps.append(Step("folders", made[0], SAME, run=tidy_client_folders))
        # our own ignore file; the root .gitignore is the user's (owner decision a, 0.9.1)
        for entry in (registry.of_kind(managed.IGNORE) if registry is not None else []):
            if entry.path.casefold() == paths.GITIGNORE_FILE.casefold():
                continue
            own_step = _file_removal(gate, entry.path, "ignore", {entry.fingerprint}, force)
            if own_step is not None:
                steps.append(own_step)
        shared_rel = paths.shared_registry_relpath()
        if os.path.lexists(paths.from_vault_relpath(root, shared_rel)):
            steps.append(Step("registry", shared_rel, REMOVE, run=lambda: _check(gate.remove(shared_rel), shared_rel)))
        engine_rel = paths.engine_relpath()
        if os.path.lexists(paths.from_vault_relpath(root, engine_rel)):
            steps.append(Step("engine", engine_rel, REMOVE,
                              run=lambda: _check(fsio.remove_tree(gate, engine_rel), engine_rel)))
        return steps

    def machine_step() -> Optional[Step]:
        ws = gate.workspace
        if keep_machine:
            report.notices.append(Notice("setup.machine_kept", {"path": ws.root}))
            return Step("machine", ws.root, KEEP)
        if not os.path.isdir(ws.root):
            return None

        def run() -> None:
            try:
                fsio.clear_workspace(ws)
            except OSError:
                raise _Stop(Notice("setup.write_failed", {"path": ws.root})) from None
        return Step("machine", ws.root, REMOVE, run=run)

    try:
        report.steps = planned()  # first without the lock: a stop writes nothing
    except fsio.Unreadable as error:
        report.status = STOPPED
        report.findings = [unreadable_notice(root, error)]
        return report
    report.findings = [s.notice for s in report.steps if s.action == CONFLICT and s.notice]
    if plan or report.findings:
        machine = machine_step()
        if machine is not None:
            report.steps.append(machine)
        report.status = STOPPED if report.findings else PLAN
        _kept_notice(report)
        return report
    try:
        with gate.locked():
            try:
                report.steps = planned()
            except fsio.Unreadable as error:
                report.status = STOPPED
                report.findings = [unreadable_notice(root, error)]
                return report
            report.findings = [s.notice for s in report.steps if s.action == CONFLICT and s.notice]
            if report.findings:
                report.status = STOPPED
                return report
            try:
                for step in report.steps:
                    if step.run is not None:
                        step.run()
                        step.status = fsio.WRITTEN if step.action == REMOVE or step.action == WRITE else ""
            except _Stop as stop:
                report.status = ERROR
                report.findings.append(stop.notice)
                return report
    except fsio.Busy:
        report.status = BUSY
        report.findings = [Notice("setup.busy", {})]
        return report
    except OSError:
        report.status = ERROR
        report.findings.append(Notice("setup.write_failed", {"path": gate.workspace.root}))
        return report
    # the machine area last, out of the lock's hands (the lock file stays)
    machine = machine_step()
    if machine is not None:
        report.steps.append(machine)
        if machine.run is not None:
            try:
                machine.run()
                machine.status = fsio.WRITTEN
            except _Stop as stop:
                report.status = ERROR
                report.findings.append(stop.notice)
                return report
    report.status = DONE if report.changes() else UNCHANGED
    _kept_notice(report)
    return report


def _kept_notice(report: Report) -> None:
    report.notices.append(Notice("setup.remove_kept", {"local": paths.local_relpath() + "/"}))


__all__ = ["uninstall", "UNINSTALL", "PLAN", "SAME"]
