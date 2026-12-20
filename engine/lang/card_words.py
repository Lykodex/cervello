"""Words the session card file speaks (``Memoria/Sessioni.md``).

Language data, not messages: the system writes these into the
vault and reads them back.
"""

from __future__ import annotations

# Title of a new card file (first line, level 1 heading).
FILE_TITLE = "Sessioni"

# Card sections, in the order they are written (level 3 headings).
SECTION_NEXT_STEP = "Prossimo passo"
SECTION_DONE = "Fatto"
SECTION_QUESTIONS = "Domande aperte"
SECTION_DECISIONS = "Decisioni"
SECTION_REASONS = "Motivazioni"
SECTION_LINKS = "Collegamenti"

# The card heading: ``## 17 dicembre 2026, 14:30 — Etichetta (sessione 3f9a1c2e)``.
# Day without a leading zero, the month's name, the year; the label after a
# dash; the session key's prefix in brackets (orphan cards have none).
MONTHS = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
          "settembre", "ottobre", "novembre", "dicembre")
HEADING_TIME_SEPARATOR = ", "  # between the date and the time
HEADING_LABEL_SEPARATOR = " — "  # before the label
HEADING_SESSION_WORD = "sessione"  # ``(sessione <prefix>)``

# A decision line: ``- Deciso: ...`` or, with the person who decided,
# ``- Deciso da Ada: ...``.
DECISION_WORD = "Deciso"
DECISION_BY_WORD = "da"
# Cards written before 2026-12-17 say ``- Decisione: ...`` and ``- Decisione
# (Ada): ...``; those lines are still read as decisions.
FORMER_DECISION_WORD = "Decisione"

# The hidden mark under a card heading (an HTML comment, invisible in
# Obsidian's reading view): ``<!-- scheda sessione=<prefix> fuso=+01:00 -->``.
MARK_WORD = "scheda"
MARK_SESSION = "sessione"
MARK_OFFSET = "fuso"
MARK_END = "fine"  # end mark, the card's last line: ``<!-- fine scheda sessione=<prefix> -->``
MARK_ID = "id"  # orphan card written by a save: ``sessione=nessuna id=<8 hex>``
MARK_NO_SESSION = "nessuna"  # card saved without a session key
