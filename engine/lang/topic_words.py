"""Words the open topics file speaks (``Memoria/Argomenti-Aperti.md``).

Language data, not messages: the system writes these into the
vault and reads them back (compared folded, so case and accents a user
changes by hand do not matter).
"""

from __future__ import annotations

# Title of a new topics file (first line, level 1 heading).
FILE_TITLE = "Argomenti aperti"

# The three sections (level 2 headings), in file order: running, waiting, closed.
SECTION_ACTIVE = "In corso"
SECTION_WAITING = "In attesa"
SECTION_CLOSED = "Chiusi"

# Field lines under a topic heading: ``- <label>: <value>``.
FIELD_STATUS = "Stato"
FIELD_OWNER = "Responsabile"
FIELD_NEXT_STEP = "Prossimo passo"
FIELD_VERIFIED = "Verificato"  # written by the system: date of the last check
FIELD_QUESTION = "Domanda aperta"  # "A or B", the views follow as sub-items
FIELD_TITLE = "Titolo"  # not a field line: the topic's heading; named only in messages

# The hidden mark under a topic heading (an HTML comment, invisible in
# Obsidian's reading view): ``<!-- argomento id=7f3a2c9e -->``.
MARK_WORD = "argomento"
MARK_ID = "id"

# Between the closing date and the title of a closed topic's heading:
# ``### 2026-12-09 · Migrazione del database``.
CLOSED_SEPARATOR = " · "

# The section of lines copied from session cards that went to the archive
# (level 2 heading, at the end of the file). Not a topic section: what is in
# it is no open topic.
SECTION_CARRIED = "Dalle schede archiviate"

# One copied line is a level 3 heading ``### <kind> · <card heading>`` and the
# card's text below it, verbatim. The kinds:
CARRIED_NEXT_STEP = "Prossimo passo"
CARRIED_QUESTION = "Domanda aperta"
