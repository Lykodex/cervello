"""``python -m engine.upgrade.migrate --vault <vault> --direction forward|backward --steps <id>[,<id>...]``

Run by the updater in a separate process from a version folder: the
migration steps of *that* version (the reverse migration runs
from the new version's folder). Reads the vault, writes nothing; prints one
JSON object on standard output::

    {"steps": [{"id": ..., "changes": [{"path", "expected", "text"}]},
               {"id": ..., "irreversible": true, "newer": [path, ...]}]}

Steps run in the order given (the updater gives the reverse order for
``backward``). Exit status 0, or 5 with ``{"error": ...}`` (unknown step,
unreadable file, usage).
"""

from __future__ import annotations

import json
import sys

from engine import fsio
from engine.upgrade import migrations

FAILED = 5  # boundaries: number-ok (exit status, as the commands' errors)


def run(vault: str, direction: str, ids: list[str]) -> dict:
    """The output object (KeyError for an unknown step)."""
    known = migrations.by_id()
    reader = migrations.Reader(vault)
    out = []
    for step_id in ids:
        step = known[step_id]
        if direction == migrations.FORWARD:
            changes = step.forward(reader)
        elif step.backward is not None:
            changes = step.backward(reader)
        else:
            out.append({"id": step_id, "irreversible": True, "newer": sorted(step.newer(reader))})
            continue
        out.append({"id": step_id,
                    "changes": [{"path": c.path, "expected": c.expected, "text": c.text} for c in changes]})
    return {"steps": out}


def main(argv: list[str]) -> int:
    args = dict(zip(argv[0::2], argv[1::2])) if len(argv) % 2 == 0 else {}
    vault, direction, steps = args.get("--vault"), args.get("--direction"), args.get("--steps", "")
    if not vault or direction not in (migrations.FORWARD, migrations.BACKWARD) or set(args) - {
            "--vault", "--direction", "--steps"}:
        sys.stdout.write(json.dumps({"error": "usage"}) + "\n")
        return FAILED
    ids = [s for s in steps.split(",") if s]
    try:
        payload = run(vault, direction, ids)
    except KeyError as exc:
        payload = {"error": "unknown_step", "id": str(exc.args[0]) if exc.args else ""}
    except (OSError, fsio.Unreadable, ValueError) as exc:
        payload = {"error": "unreadable", "detail": type(exc).__name__}
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    return FAILED if "error" in payload else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
