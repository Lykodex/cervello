"""The updater (a layer of its own).

Uses only layers 0 and 1. The new package's own code -- its setup step and
its migration steps -- runs only in separate processes started from the new
version's folder; the old engine's setup is never called by an upgrade.

* :mod:`engine.upgrade.package` -- the package: content list, verification,
  unpacking (the verifier is in the installed version).
* :mod:`engine.upgrade.migrations` -- migration steps (forward and back),
  bound to format versions; run by :mod:`engine.upgrade.migrate`.
* :mod:`engine.upgrade.transaction` -- plan, apply, resume, revert, with the
  transaction log in the workspace.
* :mod:`engine.upgrade.shortcut` -- the update shortcut at the vault root.


"""
