"""Command line of setup (``install``,
``uninstall``).

::

    python -m engine.setup --vault "<full path>" [--plan] [--json] [--force] [--proceed]
                           [--inherit-workspace] [--upgrade-from <version>] [--client <id>]...
                           [--codex-writable]
    python -m engine.setup --vault "<full path>" --uninstall [--plan] [--json] [--force] [--keep-machine]

Run from the unpacked package folder (manual installation, no agent) or from
the vault's entry file (``install``, ``uninstall``). Without ``--client``
every client is set up (Claude Code, Codex, Antigravity; owner's decision,
2026-12-20): a person who installs from one client and later opens the vault
in another finds the memory there too. The client the environment of the
agent's shell marks (``spec.CLIENT_ENVIRONMENT``) comes first, then those
already set up, then the others. ``--client`` (more than once) sets up only
the clients named; the clients already set up in the vault stay set up.
``--claude-allow``: the user said yes to Claude Code's allow rule for the
system's commands in this vault (``engine.setup.claude_permission``).
``--codex-writable``: the user said yes to this computer's workspace in
Codex's writable folders (the vault's ``.codex/config.toml``); without it
no Codex setting is written and the closing message shows the lines. Output: Italian lines a
person can read; ``--json`` gives one JSON object instead. Exit status:
:data:`engine.setup.install.EXIT_CODES` (2: usage).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Mapping, Optional, Sequence

from engine import health, naming, paths
from engine.lang import install_words
from engine.settings import Notice
from engine.clients import spec
from engine.setup import claude_permission
from engine.setup import install as inst
from engine.setup import remove as rem


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # usage errors: exit status 2, no traceback
        self.print_usage(sys.stderr)
        sys.stderr.write(message + "\n")
        raise SystemExit(inst.USAGE_EXIT)


def parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m engine.setup", add_help=True)
    p.add_argument("--vault", required=True)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--proceed", action="store_true")
    p.add_argument("--inherit-workspace", action="store_true")
    p.add_argument("--upgrade-from")
    p.add_argument("--client", action="append", choices=sorted(spec.HOOKS))
    p.add_argument("--uninstall", action="store_true")
    p.add_argument("--keep-machine", action="store_true")
    p.add_argument("--codex-writable", action="store_true")
    p.add_argument("--claude-allow", action="store_true")
    return p


def _line(key: str, **params) -> str:
    return health.render(Notice(key, params))


def human(report: inst.Report) -> str:
    """The Italian text of a report (readable; the closing
    message says where, which client, what is left to do, the permission
    suggestion)."""
    lines: list[str] = []
    removing = report.command == rem.UNINSTALL
    titles = ({inst.PLAN: "setup.remove_plan_title", inst.DONE: "setup.removed_title",
               inst.UNCHANGED: "setup.remove_nothing", inst.STOPPED: "setup.remove_stopped_title",
               inst.BUSY: "setup.remove_stopped_title", inst.ERROR: "setup.error_title"} if removing else
              {inst.PLAN: "setup.plan_title", inst.DONE: "setup.done_title", inst.UNCHANGED: "setup.unchanged_title",
               inst.STOPPED: "setup.stopped_title", inst.BUSY: "setup.stopped_title",
               inst.ERROR: "setup.error_title"})
    lines.append(_line(titles[report.status], vault=report.vault))
    for notice in report.findings:
        lines.append("! " + health.render(notice))
    if report.status == inst.STOPPED and any(inst.asks(n) for n in report.findings):
        lines.append(_line("setup.stop_ask"))
    shown = [s for s in report.steps if s.action != inst.SAME or report.status == inst.PLAN]
    if report.status in (inst.PLAN, inst.DONE, inst.ERROR):
        # the plan in the infinitive, the result in the participle
        words = install_words.ACTIONS_PLAN_IT if report.status == inst.PLAN else install_words.ACTIONS_DONE_IT
        for step in shown:
            if step.run is None and step.action == inst.SAME and report.status != inst.PLAN:
                continue
            if step.kind in ("skill", "hooks") and step.action == inst.SAME and "," in step.path:
                continue
            lines.append(_line("setup.step", action=words.get(step.action, step.action), path=step.path))
    for notice in report.notices:
        lines.append(health.render(notice))
    if report.ignore_suggestion and report.status in (inst.PLAN, inst.DONE, inst.UNCHANGED):
        lines.append(health.render(report.ignore_notice()))
    if not removing and report.status in (inst.DONE, inst.UNCHANGED, inst.PLAN):
        ids = list(dict.fromkeys(report.clients or [report.client]))
        for client_id in ids:
            lines.append(_line("setup.closing_client", client=inst.client_name(client_id),
                               path=spec.get(client_id).hook_registry_file))
        lines.append(_line("setup.closing_python", path=report.interpreter, version=report.interpreter_version))
        lines += codex_writable_lines(report)
        for client_id in ids:
            if client_id == spec.CLAUDE_CODE.id:
                line = claude_allow_line(report)
                if line is not None:
                    lines.append(line)
                continue
            lines.append(_line(CLOSING_PERMISSION.get(client_id, "setup.closing_permission"),
                               entry=naming.ENTRY_FILE))
        # last, and said to be for a manual installation: an agent that installs follows its
        # own order (trial save first, the new session at the end) and must not read these
        # steps as what to tell the user now (owner's decision, 2026-12-20). Codex's hook
        # approval is not here: the block's fallback item says it in a Codex session that got
        # no opening, so only whoever uses Codex hears it. Only after an installation that
        # wrote something: a plan has installed nothing yet.
        if report.status == inst.DONE:
            lines.append(_line("setup.closing_steps"))
            lines.append(_line("setup.closing_health", entry=naming.ENTRY_FILE))  # once, for every client
    return "\n".join(lines) + "\n"


def codex_writable_lines(report: inst.Report) -> list[str]:
    """Codex's writable folders in the plan and the closing message. The
    plan shows it only when ``--codex-writable`` was given (the user is not
    asked during the installation: owner's decision, 2026-12-20); without
    it the closing message says, for whoever uses Codex from the terminal,
    what to add and where, and suggests ``--codex-writable`` only when setup
    can write it."""
    writable = report.codex_writable
    if writable is None:
        return []
    if writable["state"] in (health.WRITABLE_PROJECT, health.WRITABLE_USER):
        return [_line("setup.closing_codex_writable", folder=writable["folder"])]
    advice = [health.render(n) for n in health.writable_advice(writable)]
    if writable["state"] == "planned":
        return [_line("setup.plan_codex_writable", folder=writable["folder"])] + advice
    if report.status == inst.PLAN:
        return []
    out = [_line("setup.closing_codex_writable_missing", folder=writable["folder"])] + advice
    if writable["settable"]:
        out.append(_line("setup.closing_codex_writable_rerun"))
    return out


def claude_allow_line(report: inst.Report) -> Optional[str]:
    """Claude Code's permission line: whether our commands run on their own
    in this vault (the allow rule), and how to have it with the user's yes
    (``--claude-allow``; owner's decision, 2026-12-20)."""
    params = {"path": spec.CLAUDE_CODE.hook_registry_file, "product": naming.PRODUCT.capitalize(),
              "bash_rule": claude_permission.bash_rule(), "inbox_rule": claude_permission.inbox_rule(),
              "inbox": paths.inbox_relpath() + "/"}
    if report.claude_allow in ("present", "added"):
        params.pop("inbox")
        return _line("setup.closing_permission_allowed", **params)
    if report.claude_allow == "planned" and len(report.claude_allow_missing) == 1:
        return _line("setup.closing_permission_planned_one", path=params["path"], product=params["product"],
                     rule=report.claude_allow_missing[0])
    if report.claude_allow == "planned":
        return _line("setup.closing_permission_planned", **params)
    if report.claude_allow == "partial" and len(report.claude_allow_missing) == 1:
        rule = report.claude_allow_missing[0]  # without the command rule every command asks, searches too
        key = "setup.closing_permission_partial_commands" if rule == claude_permission.bash_rule() \
            else "setup.closing_permission_partial"
        return _line(key, path=params["path"], product=params["product"], rule=rule)
    if report.claude_allow == "unsettable":  # its notice says what to add by hand; repeating would not help
        return None
    return _line("setup.closing_permission", **params)


# client id -> its permission advice in the closing message (Claude Code: claude_allow_line)
CLOSING_PERMISSION = {"antigravity": "setup.closing_permission_antigravity",
                      "codex": "setup.closing_permission_codex"}


# every client, in the order the closing message names them
ALL_CLIENTS = (spec.CLAUDE_CODE, spec.CODEX, spec.ANTIGRAVITY)


def chosen_clients(given: Optional[Sequence[str]], vault: str,
                   environ: Optional[Mapping[str, str]] = None) -> list[spec.ClientSpec]:
    """``--client`` as given; otherwise every client: first the ones the
    environment marks, then those installed in the vault, then the others."""
    if given:
        return [spec.get(c) for c in dict.fromkeys(given)]
    found = [c.id for c in inst.detect_clients(environ)]
    try:
        from engine import fsio
        from engine.setup import managed
        gate = fsio.Gate(vault)
        registry = managed.read(gate) or managed.read(gate, paths.shared_registry_relpath())
    except (OSError, ValueError):
        registry = None
    installed = inst.installed_clients(registry)
    ids = dict.fromkeys([*found, *installed, *(c.id for c in ALL_CLIENTS if c.id in spec.HOOKS)])
    return [spec.get(c) for c in ids]


def main(argv: Optional[Sequence[str]] = None, *, interpreter: Optional[str] = None,
         environ: Optional[Mapping[str, str]] = None) -> int:
    """``interpreter``: the path to record when the installer restarted on
    a Python it found (as found, links not resolved); default: this one.
    ``environ``: for tests (the client's marks)."""
    args = parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    clients = chosen_clients(args.client, args.vault, environ) if os.path.isdir(args.vault) else \
        [spec.get(c) for c in (args.client or [spec.CLAUDE_CODE.id])]
    client = clients[0]
    if args.uninstall:
        report = rem.uninstall(args.vault, plan=args.plan, keep_machine=args.keep_machine, force=args.force,
                               client=client)
    else:
        report = inst.install(args.vault, plan=args.plan, upgrade_from=args.upgrade_from, force=args.force,
                              proceed=args.proceed, inherit=args.inherit_workspace, client=client,
                              also=clients[1:], interpreter=interpreter, codex_writable=args.codex_writable,
                              claude_allow=args.claude_allow)
    out = sys.stdout.buffer
    if args.json:
        out.write((json.dumps(report.as_json(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    else:
        out.write(human(report).encode("utf-8"))
    out.flush()
    return report.exit_code
