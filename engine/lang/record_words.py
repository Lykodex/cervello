"""Words of the work receipts, their views and the lesson candidates file.

Language data, not messages: the system writes these into the
vault (``receipts/``, ``viste/``, ``Memoria/Lezioni-Candidate.md``) and reads
them back.
"""

from __future__ import annotations

# Receipt file name: ``<date>-<slug>-<code>.md``; the slug when the label
# gives none (only punctuation or symbols).
RECEIPT_DEFAULT_SLUG = "lavoro"

# Letters that keep no base letter when accents are stripped (they are
# letters of their own, not a letter plus a mark): their spelling in a file
# name, so no letter is dropped (trial-vault round). Applied after
# folding (lower case, accents gone); ``İ`` folds to ``i`` by itself.
SLUG_LETTERS = {
    "ı": "i", "ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe",
    "ß": "ss", "ħ": "h", "ŧ": "t", "ŋ": "n", "ĸ": "k", "ı̇": "i",
}

# The results index under ``viste/`` (one line per day) and its title.
RESULTS_NAME = "Risultati"
RESULTS_TITLE = "Risultati"

# Lesson candidates file: title (level 1) and field lines under each
# candidate heading (``### 2026-12-09 14:03``): ``- <label>: <value>``.
LESSONS_TITLE = "Lezioni candidate"
FIELD_LESSON = "Lezione"
FIELD_SOURCE = "Fonte"
FIELD_SCOPE = "Ambito"
FIELD_STATE = "Stato"
STATE_OPEN = "aperta"
STATE_CLOSED = "chiusa"

# The hidden mark under a candidate heading:
# ``<!-- lezione id=1a2b3c4d sessione=a1b2c3 creata=2026-12-09T14:03:22+01:00 -->``.
MARK_WORD = "lezione"
MARK_ID = "id"
MARK_SESSION = "sessione"
MARK_CREATED = "creata"
MARK_NO_SESSION = "nessuna"  # saved without a session key
