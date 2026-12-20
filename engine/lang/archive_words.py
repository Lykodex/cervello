"""Words the archive files and the decision ledger speak
(``Memoria/Archivio/<YYYY-MM>.md``, ``Memoria/Decisioni.md``).

Language data, not messages: the system writes these into the
vault and reads them back.
"""

from __future__ import annotations

# Title of a new monthly archive file: ``# Archivio 2026-11``.
ARCHIVE_TITLE = "Archivio"

# Front matter of a new archive file: the "archive" visibility.
# Field name and value are spellings the index reads (engine.mdfile
# VISIBILITY_FIELDS, engine.lang.vault_words VISIBILITY_WORDS).
VISIBILITY_FIELD = "visibilita"
VISIBILITY_VALUE = "archivio"

# The hidden mark before every archived entry (an HTML comment, invisible in
# Obsidian's reading view): ``<!-- archivio da=Memoria/Sessioni.md -->``.
MARK_WORD = "archivio"
MARK_FROM = "da"
# Byte-identical copies the live file held when the entry was archived (one
# moved, the others stayed): ``<!-- archivio da=... copie=2 -->``; absent for one.
MARK_COPIES = "copie"

# Title of a new decision ledger: ``# Decisioni``.
DECISIONS_TITLE = "Decisioni"
