"""Words the vault speaks: metadata values, folder words, change marks.

Language data, not messages: these are the spellings the
index and search recognise in the user's notes. Italian first, English
accepted too (notes need not carry a language mark). Everything is compared
folded (``engine.lang.fold``: case, accents and apostrophes ignored), so
``Privato``, ``PRIVATO`` and ``privato`` are one value; ``più`` and ``piu``
are one word.

Kept in its own file because the
language units (``it.py``, ``en.py``) were being written in parallel; the
data may move into the units later without changing its meaning.
"""

from __future__ import annotations

# --- visibility: canonical value -> accepted spellings -------
# Canonical values are engine identifiers; the first spelling of each list
# is the one the documentation recommends writing.
VISIBILITY_PUBLIC = "public"
VISIBILITY_INTERNAL = "internal"  # default when the field is absent
VISIBILITY_ARCHIVE = "archive"
VISIBILITY_PRIVATE = "private"

VISIBILITY_WORDS: dict[str, tuple[str, ...]] = {
    VISIBILITY_PUBLIC: ("pubblico", "pubblica", "aperto", "aperta", "public", "open"),
    VISIBILITY_INTERNAL: ("interno", "interna", "internal"),
    VISIBILITY_ARCHIVE: ("archivio", "archiviato", "archiviata", "archive", "archived"),
    VISIBILITY_PRIVATE: ("privato", "privata", "riservato", "riservata", "private"),
}

# --- status: canonical value -> accepted spellings -------
STATUS_LIVE = "live"
STATUS_ARCHIVED = "archived"
STATUS_RETIRED = "retired"

STATUS_WORDS: dict[str, tuple[str, ...]] = {
    STATUS_LIVE: ("attivo", "attiva", "vivo", "viva", "corrente", "active", "live", "current"),
    STATUS_ARCHIVED: ("archiviato", "archiviata", "archivio", "archived", "archive"),
    STATUS_RETIRED: ("ritirato", "ritirata", "superato", "superata", "obsoleto", "obsoleta",
                     "dismesso", "dismessa", "retired", "superseded", "obsolete", "deprecated"),
}

# A folder whose name holds one of these words (whole word) is an archive
# folder: its notes are "archived" by folder (status is read
# from the folder and from the metadata).
ARCHIVE_FOLDER_WORDS: tuple[str, ...] = ("archivio", "archiviati", "archiviate", "archive", "archived")

# --- conflict copies left by sync services ---------------------
# Folded file-name fragments: Dropbox and Nextcloud (English and Italian),
# Obsidian Sync, Syncthing.
CONFLICT_COPY_FRAGMENTS: tuple[str, ...] = (
    "conflicted copy",
    "conflict copy",
    "copia in conflitto",
    "copia con conflitti",
    "sync-conflict",
)

# --- change marks ----------------------------------------
# kind -> labels. The mark is ``**<label> <YYYY-MM-DD>**: <new text, link>``;
# the format and its placement rules are in ``engine.mdfile``.
MARK_CHANGED = "changed"  # a decision the user changed
MARK_OBSOLETE = "obsolete"  # a fact that no longer holds
MARK_UPDATED = "updated"  # a research finding with a newer source
MARK_CONFLICT = "conflict"  # sources disagree; both lines stay

# The first label of each kind is the canonical spelling; the others are
# tolerated agreement forms (gender and number of what changed).
CHANGE_MARK_LABELS: dict[str, tuple[str, ...]] = {
    MARK_CHANGED: ("cambiato", "cambiata", "cambiati", "cambiate"),
    MARK_OBSOLETE: ("non più valido", "non più valida", "non più validi", "non più valide"),
    MARK_UPDATED: ("aggiornato", "aggiornata", "aggiornati", "aggiornate"),
    MARK_CONFLICT: ("fonti in conflitto",),
}


# Person note mark (the form is the author's): a front
# matter field. Open: ``tipo: persona``; closed in the template as a YAML
# comment line: ``# tipo: persona``. Compared folded.
PERSON_FIELDS: tuple[str, ...] = ("tipo", "type")
PERSON_VALUES: tuple[str, ...] = ("persona", "person")
# Headings of a person note (the template ``Modelli/Persona.md``): the
# opening's person card takes the newest dated line under the declarations.
PERSON_DECLARATIONS = "Dichiarazioni"
PERSON_GUESSES = "Ipotesi"
PERSON_SOURCES = "Fonti"
