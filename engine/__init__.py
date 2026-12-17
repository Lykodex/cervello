"""Engine package. Module layers and boundaries are checked by ``tools/check_boundaries.py``.

This file must stay free of imports so that loading any single module (for
example from a hook) does not pull in the rest of the engine.
"""
