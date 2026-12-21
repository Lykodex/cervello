"""Words the rule files speak (``Memoria/Regole.md``,
``Memoria/Regole-Dettaglio.md``).

Language data, not messages: the system writes these into the
vault and reads them back (compared folded, so case, accents and apostrophe
spellings a user changes by hand do not matter). In each tuple the first
spelling is the one the system writes; the others are read as the same.

"""

from __future__ import annotations

# Titles of new files (first line, level 1 heading).
RULES_TITLE = "Regole"
DETAIL_TITLE = "Regole · dettaglio"

# Field lines under a rule's bold name: ``  - <label>: <value>``.
# Regole.md
FIELD_RULE = ("Regola",)
FIELD_CONDITION = ("Condizione", "Condizioni", "Quando")
FIELD_EXCEPTION = ("Eccezione", "Eccezioni", "Tranne")
FIELD_REASON = ("Perché", "Motivo")
FIELD_DATE = ("Data",)  # read only: the system writes the date on the name line
# Regole-Dettaglio.md
FIELD_SAID = ("Parole dell'utente", "Frase dell'utente")
FIELD_EVENT = ("Episodio", "Evento")
FIELD_RATIONALE = ("Motivazione", "Spiegazione")

# Pinning mark on the name line: ``- **Name** · 2026-12-09 · fissata``.
PINNED = ("fissata", "fissato", "fissa")
PIN_SYMBOLS = ("📌",)

# Between the parts of a name line.
SEPARATOR = " · "
# Between the dates of a rule's date list: ``· 2026-10-23, 2026-11-13``.
DATE_SEPARATOR = ", "

# Project rules pointer, one line in Regole.md:
# ``- Regole del progetto <project>: <path of the project's rule file>``;
# a topic that is not a project: ``- Regole dell'argomento <name>: …``
# (owner decision, 2026-12-21: conoscenze/<argomento>/Regole.md).
POINTER_LABEL = ("Regole del progetto", "Regole progetto", "Regole dell'argomento", "Regole dell’argomento")
