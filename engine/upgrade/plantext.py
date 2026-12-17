"""The plan of an upgrade or a revert as short Italian lines for the person
(``--plan --human``). The JSON keeps the full plan; here only what a person
decides on: from which version to which, the folders, the steps of the
managed files, the data migrations. The actions are in the infinitive, like
the installer's plan."""

from __future__ import annotations

from typing import Any, Mapping

from engine import lang
from engine.lang import install_words, upgrade_words


def _count(value: Any) -> int:
    return len(value) if isinstance(value, (list, tuple)) else 0


def lines(command: str, plan: Mapping[str, Any]) -> list[str]:
    """The plan lines, after the opening sentence; none for an empty plan."""
    out: list[str] = []
    if plan.get("resume"):
        return [lang.message("upgrade.plan_resume")]
    if "rollback" in plan:
        return [lang.message("upgrade.plan_rollback", step=upgrade_words.step_label(plan.get("rollback")))]
    active = plan.get("active")
    if isinstance(active, Mapping):
        key = "upgrade.plan_back" if command == "revert" else "upgrade.plan_versions"
        out.append(lang.message(key, **{"from": str(active.get("from")), "to": str(active.get("to"))}))
    engine = plan.get("engine")
    if isinstance(engine, Mapping):
        out.append(lang.message("upgrade.plan_engine", folder=str(engine.get("folder")),
                                count=str(_count(engine.get("files")))))
    for folder in plan.get("remove") or []:
        out.append(lang.message("upgrade.plan_remove", folder=str(folder)))
    out.extend(_managed(plan.get("managed")))
    for step in plan.get("migrations") or []:
        if isinstance(step, Mapping):
            key = "upgrade.plan_undo_migration" if command == "revert" else "upgrade.plan_migration"
            # the step's id stays in the JSON only (no internal ids in user text)
            out.append(lang.message(key, count=str(_count(step.get("changes")))))
    cards = plan.get("cards_back")
    if isinstance(cards, int) and cards > 0:
        out.append(lang.message("upgrade.plan_cards_back_one") if cards == 1
                   else lang.message("upgrade.plan_cards_back", count=str(cards)))
    names = [str(r.get("shown")) for r in plan.get("renames") or [] if isinstance(r, Mapping)]
    if names:
        out.append(lang.message("upgrade.plan_renames_back", names="; ".join(names)))
    return out


def _managed(managed: Any) -> list[str]:
    if not isinstance(managed, Mapping):
        return []
    out = []
    for step in managed.get("steps") or []:
        if not isinstance(step, Mapping) or step.get("action") == "unchanged":
            continue
        action = str(step.get("action"))
        out.append(lang.message("upgrade.plan_managed", action=install_words.ACTIONS_PLAN_IT.get(action, action),
                                path=str(step.get("path"))))
    return out
