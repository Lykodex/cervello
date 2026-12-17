"""Migration steps: change data the system wrote in the vault from one format
version to the next, and back.

A step is bound to one format and one version pair. It never writes: it
reads the vault and returns the changes (path, fingerprint it expects, new
text); the updater applies them under the vault lock, after keeping the
texts before and after in its journal. That keeps the step's code -- the new
package's code -- in a separate process while the lock and the active marker
stay with the updater.

``backward`` None marks a step that cannot be undone by code. Going back
over it is still possible while nothing has been written in the new format
since the upgrade: the updater then puts back the texts it kept. Otherwise
the revert is refused with the reason and the options.

Steps change existing files only (no new file, no removal): that keeps every
change undoable from the journal. This version ships no step.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Optional

from engine import formats, fsio, paths

# The user's data in the vault outside the managed and local areas: a change
# of one of these formats needs a chain of steps, otherwise the package is
# refused. Other formats are rewritten by setup (managed files), kept as they
# are (local area) or rebuilt (workspace).
VAULT_DATA_FORMATS = (formats.RECEIPT_META.name, formats.RECEIPT_VIEW.name)

FORWARD = "forward"
BACKWARD = "backward"


@dataclass(frozen=True)
class Change:
    """One file's new text. ``expected``: fingerprint of the text the step
    read (``fsio.fingerprint``)."""

    path: str
    expected: str
    text: str


class Reader:
    """Read-only view of the vault for a step: list a folder, read a file.
    The changes of the steps before it in the same run are seen (a chain of
    steps reads what the previous step would have written)."""

    def __init__(self, vault: str):
        self.gate = fsio.Gate(vault)
        self.overlay: dict[str, str] = {}

    def files(self, folder: str, suffix: str = ".md") -> list[str]:
        """Stored paths of the files directly in ``folder`` (stored in-vault
        path) ending with ``suffix``, sorted. Links are not followed."""
        root = paths.from_vault_relpath(self.gate.root, folder)
        try:
            with os.scandir(root) as entries:
                names = [e.name for e in entries if e.name.endswith(suffix) and e.is_file(follow_symlinks=False)]
        except OSError:
            return []
        return sorted(paths.normalize_relpath(folder + "/" + name) for name in names)

    def text(self, path: str) -> str:
        """Normalised text (``\\n`` endings, no mark). FileNotFoundError and
        ``fsio.Unreadable`` as the gate's read."""
        rel = paths.normalize_relpath(path)
        if rel in self.overlay:
            return self.overlay[rel]
        return self.gate.read(rel).text

    def change(self, path: str, text: str) -> Change:
        """The change that turns ``path`` into ``text``; later reads see it."""
        rel = paths.normalize_relpath(path)
        made = Change(rel, fsio.fingerprint(self.text(rel)), fsio.normalize_text(text))
        self.overlay[rel] = made.text
        return made


@dataclass(frozen=True)
class Step:
    id: str
    format: str
    source: int
    target: int
    forward: Callable[[Reader], list[Change]]
    backward: Optional[Callable[[Reader], list[Change]]]
    # Files now in the target format (what a revert would lose).
    newer: Callable[[Reader], list[str]]

    @property
    def reversible(self) -> bool:
        return self.backward is not None

    def describe(self) -> dict:
        return {"id": self.id, "format": self.format, "from": self.source, "to": self.target,
                "reversible": self.reversible}


STEPS: tuple[Step, ...] = ()


def by_id(steps: tuple[Step, ...] = ()) -> dict[str, Step]:
    return {s.id: s for s in (steps or STEPS)}


def describe() -> list[dict]:
    """The steps as the package content list carries them."""
    return [s.describe() for s in STEPS]


def chain(installed: dict[str, int], target: dict[str, int], steps: list[dict]) -> tuple[list[str], list[str]]:
    """Step ids that take the vault from the ``installed`` format versions to
    ``target`` (both ``{format name: version}``), in order; and the formats
    whose change has no way there (a vault data format without a chain, or
    a version going down). ``steps``: the package's described steps."""
    order: list[str] = []
    missing: list[str] = []
    for name in sorted(set(installed) | set(target)):
        old, new = installed.get(name), target.get(name)
        if old is None or new is None or old == new:
            continue
        if new < old:
            if name in VAULT_DATA_FORMATS:
                missing.append(name)
            continue
        current, found = old, []
        while current < new:
            nxt = next((s for s in steps if s.get("format") == name and s.get("from") == current
                        and isinstance(s.get("to"), int) and s["to"] > current), None)
            if nxt is None:
                break
            found.append(nxt["id"])
            current = nxt["to"]
        if current == new:
            order.extend(found)
        elif name in VAULT_DATA_FORMATS or found:
            missing.append(name)
    return order, missing
