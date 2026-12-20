"""Setup (layer 5; ``setup``).

It holds the parts the installer calls: the managed instruction
block (:mod:`engine.setup.block`), the shipped texts (:mod:`engine.setup.assets`:
skills, block template, starter notes, templates) and the starter notes
written once (:mod:`engine.setup.starters`). Every write goes through
``fsio``; nothing here touches the client's settings or permissions.
"""
