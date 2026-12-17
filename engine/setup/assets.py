"""The texts shipped with the engine (``assets/``): skills,
the instruction block template, starter notes, templates.

Asset texts are Italian and carry no machine-specific path. Names that come
from the code (entry file, system folder, input folder, add-on files, role
paths) are written as ``{{NAME}}`` placeholders and filled in by
:func:`render`, so that the texts follow ``naming`` and ``paths`` (one
definition) and a product rename changes no asset.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from engine import fsio, health, naming, paths, settings
from engine.lang import install_words

PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


def placeholders(skill: Optional[str] = None) -> dict[str, str]:
    """Placeholder -> value. ``skill``: the skill a text belongs to (its
    add-on path is ``{{ADDON}}``)."""
    values = {
        "ENTRY": naming.ENTRY_FILE,
        "SYSTEM": naming.SYSTEM_DIR,
        "ENGINE": paths.system_relpath(paths.ENGINE_DIR),
        "SKILL": naming.SKILL_MEMORY,
        "SKILL_DOCTOR": naming.SKILL_DOCTOR,
        "SKILL_UPGRADE": naming.SKILL_UPGRADE,
        "INBOX": paths.inbox_relpath(),
        "SHORTCUT": paths.UPDATE_SHORTCUT,
        "ADDONS": paths.local_relpath(paths.ADDONS_DIR),
        "SESSIONS": paths.ROLES["last_session"],
        "KNOWLEDGE_DIR": paths.ROLES["knowledge_dir"],
        "VIEWS_DIR": paths.ROLES["views_dir"],
        "KNOWLEDGE_INDEX": paths.ROLES["knowledge_index"],
        "PEOPLE_DIR": paths.ROLES["people_dir"],
        "PERSON_TEMPLATE": paths.ROLES["person_template"],
        "CORE": paths.ROLES["core"],
        "PYTHON_MINIMUM": settings.default("python_minimum"),
        "RELEASE_PAGE": naming.release_page_url() or install_words.RELEASE_PAGE_MISSING,
        "BACKUP_GUIDE": naming.backup_guide_url() or naming.BACKUP_GUIDE,
        "BACKUP_IGNORE": _code_list(health.backup_ignore_lines()[0]),
        "BACKUP_IGNORE_OPTIONAL": _code_list(health.backup_ignore_lines()[1]),
    }
    if skill is not None:
        values["ADDON"] = paths.addon_relpath(skill)
    return values


def _code_list(items: list[str]) -> str:
    return ", ".join("`" + item + "`" for item in items)


def render(text: str, skill: Optional[str] = None) -> str:
    """Fill the placeholders; an unknown one is a ValueError (a template
    error, never shipped half-filled)."""
    values = placeholders(skill)

    def fill(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError("unknown placeholder in an asset: " + name)
        return values[name]

    return PLACEHOLDER.sub(fill, text)


def asset_path(*parts: str) -> str:
    return os.path.join(paths.assets_dir(), *parts)


def read_asset(*parts: str) -> str:
    """Text of a shipped asset (``\\n`` line endings, no byte-order mark)."""
    return fsio.read_text(asset_path(*parts)).text


def block_template() -> str:
    return read_asset(paths.ASSET_BLOCK, BLOCK_FILE)


BLOCK_FILE = "blocco.md"


def skill_names() -> tuple[str, ...]:
    """The skills shipped in this package (folders of ``assets/skills``)."""
    root = asset_path(paths.ASSET_SKILLS)
    return tuple(sorted(name for name in os.listdir(root)
                        if os.path.isfile(os.path.join(root, name, paths.SKILL_FILE))))


def skill_files(skill: str) -> dict[str, str]:
    """Relative file path inside the skill folder -> rendered text: the
    copy setup puts into each client's skills folder (copies,
    not links)."""
    root = asset_path(paths.ASSET_SKILLS, skill)
    out: dict[str, str] = {}
    for folder, _dirs, files in os.walk(root):
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(folder, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out[rel] = render(fsio.read_text(full).text, skill)
    return out


def starter_files() -> dict[str, str]:
    """In-vault path -> rendered text of every starter note (the person
    template included; :mod:`engine.setup.starters` decides when each is
    written)."""
    root = asset_path(paths.ASSET_STARTERS)
    out: dict[str, str] = {}
    for folder, _dirs, files in os.walk(root):
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(folder, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out[paths.normalize_relpath(rel)] = render(fsio.read_text(full).text)
    return out


def template(name: str) -> str:
    """A rendered template of ``assets/templates``."""
    return render(read_asset(paths.ASSET_TEMPLATES, name))


INSTALL_MESSAGE_FILE = "messaggio-installazione.md"


def install_message() -> str:
    """The ready-made message for installing with an AI agent: the user pastes it into the
    client opened in the vault folder."""
    return render(read_asset(paths.ASSET_INSTALL, INSTALL_MESSAGE_FILE))
