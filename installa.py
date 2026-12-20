"""Install launcher at the package root.

    python3 installa.py --vault "<vault folder>" [--plan] [other installer options]

Same options and exit status as ``python3 -m engine.setup``. It also works
when Python runs in isolated mode (``-I``), where neither the current
folder nor the script's folder is on the module path: it puts its own
folder first and runs the installer from there. Kept to old Python syntax
on purpose: the installer itself says when this Python is too old and looks
for a newer one.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from engine.setup.__main__ import main  # noqa: E402 - the path is set just above

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
