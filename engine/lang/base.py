"""The language-unit interface.

A language unit owns everything language-dependent: case and accent folding,
word splitting, stemming, stop words, the patterns that recognise dates and
"where did we leave off" messages, the built-in sensitive folder names, and
(Italian only) the message catalogue.

Parts that are not defined for a language yet (date and "where did we leave off" patterns)
raise NotImplementedError instead of returning an empty value, so nothing can
silently rely on a placeholder.
"""

from __future__ import annotations

import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass

# Apostrophe spellings treated as one: ASCII and typographic (plus the
# modifier letter and left quote that keyboards and editors also produce).
APOSTROPHES = "'’‘ʼ"
APOSTROPHE = "'"

_APOSTROPHE_TABLE = str.maketrans({ch: APOSTROPHE for ch in APOSTROPHES})

# Letters and digits; underscore and everything else separates words.
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


def fold(text: str) -> str:
    """Language-independent folding: case-fold, drop accents, unify apostrophes.

    The result is NFC. Accents are removed by decomposing (NFD) and dropping
    combining marks, so ``È``/``è``/``e`` and NFC/NFD spellings all match.
    """
    decomposed = unicodedata.normalize("NFD", text.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", stripped).translate(_APOSTROPHE_TABLE)


def raw_words(folded: str) -> list[str]:
    """Words of already folded text; apostrophes inside a word are kept."""
    return _WORD.findall(folded)


@dataclass(frozen=True)
class SecretVocabulary:
    """How a language names secrets in notes (the secret
    scanner adds these to the English technical names it always knows).

    * ``password_names``: names of a password (``parola d'ordine``).
    * ``secret_names``: names of a secret key (``chiave API``).
    * ``credential_names``: names of a ``user / password`` pair; only the
      password part is a secret.
    * ``copulas``: the verb that can stand for ``:`` (``la password è X``).

    Names are written plainly; a space also matches ``_`` and ``-``, an
    apostrophe matches every apostrophe spelling. Matching ignores case."""

    password_names: tuple[str, ...] = ()
    secret_names: tuple[str, ...] = ()
    credential_names: tuple[str, ...] = ()
    copulas: tuple[str, ...] = ()


class LanguageUnit(ABC):
    """One language. ``code`` is the ISO 639-1 code."""

    code: str = ""

    def fold(self, text: str) -> str:
        return fold(text)

    @abstractmethod
    def tokenize(self, text: str) -> list[str]:
        """Folded words of ``text`` in order, apostrophe handling per language."""

    @abstractmethod
    def stem(self, word: str) -> str:
        """Stem of a word. Inflections of one word share a stem; the stem is
        an opaque, folded key (not always a dictionary word). Words with
        digits, and very short words, come back unchanged."""

    @abstractmethod
    def stopwords(self) -> frozenset[str]:
        """Folded stop words: words that carry no weight in a search."""

    def terms(self, text: str) -> list[str]:
        """Search terms of ``text``: tokenized, stop words dropped, stemmed,
        in order (duplicates kept)."""
        stop = self.stopwords()
        return [self.stem(word) for word in self.tokenize(text) if word not in stop]

    def date_patterns(self) -> tuple[re.Pattern[str], ...]:
        """Patterns that recognise dates written in this language."""
        raise NotImplementedError("date patterns are not defined for this language")

    def where_left_patterns(self) -> tuple[re.Pattern[str], ...]:
        """Patterns of messages that ask where the work was left."""
        raise NotImplementedError("where-left patterns are not defined for this language")

    def auto_search_ignored_words(self) -> tuple[str, ...]:
        """Words that are not meaningful in the automatic search (the
        product's own words, question-pattern words); none by default."""
        return ()

    def secret_vocabulary(self) -> SecretVocabulary:
        """How this language names secrets; none by default."""
        return SecretVocabulary()

    def sensitive_folder_names(self) -> frozenset[str]:
        """Built-in sensitive folder words, folded; empty if the language
        has none."""
        return frozenset()

    def is_sensitive_folder(
        self, folder_name: str, added: Iterable[str] = (), removed: Iterable[str] = (),
        builtin: Iterable[str] | None = None,
    ) -> bool:
        """Is a folder with this name sensitive?

        The built-in words are matched against the **whole words** of the
        folder name (``Bancarella`` does not match ``banca``). ``added`` and
        ``removed`` are the user's edits to the list: each entry is a word or
        a phrase (matched as consecutive words, folded like the folder name).
        Order of decision:

        1. the whole folder name is in ``removed`` -> not sensitive;
        2. the whole folder name is in ``added`` -> sensitive;
        3. otherwise any word or phrase of (built-in + ``added``) minus
           ``removed`` found among the folder's words -> sensitive.

        ``builtin`` replaces this unit's own list (the package helper passes
        the lists of every unit). A built-in entry of several words is a
        phrase.
        """
        words = tuple(self.tokenize(folder_name))
        if not words:
            return False
        gone = {entry for entry in (tuple(self.tokenize(r)) for r in removed) if entry}
        extra = {entry for entry in (tuple(self.tokenize(a)) for a in added) if entry}
        if words in gone:
            return False
        if words in extra:
            return True
        names = self.sensitive_folder_names() if builtin is None else builtin
        entries = {entry for entry in (tuple(self.tokenize(n)) for n in names) if entry} | extra
        for entry in entries - gone:
            width = len(entry)
            if any(words[i : i + width] == entry for i in range(len(words) - width + 1)):
                return True
        return False
