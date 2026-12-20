"""English language unit: search rules only (messages are Italian only).

The stemmer is a small rule-based one written for this product; like the
Italian one it prefers few false matches to uniting every derived word.
On a folded word (words with digits, and words of three letters or fewer,
come back unchanged), in this order:

1. Plural: ``-sses`` -> ``-ss``; ``-ies`` -> ``-y``; ``-xes``, ``-ches``,
   ``-shes``, ``-zes`` lose ``-es``; other ``-s`` is dropped, except after
   ``-ss``, ``-us``, ``-is``.
2. ``-ied`` -> ``-y``; ``-ed`` and ``-ing`` are dropped when a vowel and at
   least three letters are left. A doubled final consonant is undone
   (``stopped`` -> ``stop``); a short consonant-vowel-consonant stem gets its
   ``e`` back (``hoping`` -> ``hope``), so ``hope`` and ``hop`` stay apart.
3. ``-ically`` -> ``-ic``, ``-ily`` -> ``-y``, ``-ly``, ``-ness`` and
   ``-ment`` are dropped when enough is left.
4. A final ``e`` is dropped unless the rest is a short consonant-vowel-
   consonant (``manage`` = ``managed`` = ``managing``; ``code`` stays).

Known weaknesses: irregular forms (``made``, ``children``, ``went``) are not
united; ``-er``/``-or`` agent nouns and ``-tion`` derivations are left alone;
words in ``-ses`` from a short stem (``buses`` -> ``buse`` against ``bus``);
``movies`` (``movy``) against ``movie``.
"""

from __future__ import annotations

from functools import lru_cache

from engine.lang.base import APOSTROPHE, LanguageUnit, fold, raw_words
from engine.lang.context_words import AUTO_SEARCH_IGNORED_EN, DATES_EN, WHERE_LEFT_EN
from engine.lang.words_en import SENSITIVE_EN, STOPWORDS_EN

_POSSESSIVE = APOSTROPHE + "s"
_MIN_WORD = 4  # boundaries: number-ok; words up to three letters are never changed
_MIN_ROOT = 3  # letters that must remain after -ed / -ing / -ly ...  # boundaries: number-ok
_VOWELS = "aeiou"
_KEEP_DOUBLE = "lsz"  # ``fill``, ``pass``, ``buzz`` keep their double letter
_SIBILANT_ES = ("xes", "ches", "shes", "zes")
_NO_PLURAL_END = ("ss", "us", "is")
_FIXED = frozenset({"nothing", "something", "anything", "everything", "news", "series"})


def _has_vowel(text: str) -> bool:
    return any(ch in _VOWELS or (ch == "y" and i > 0) for i, ch in enumerate(text))


def _vowel_groups(text: str) -> int:
    groups, inside = 0, False
    for i, ch in enumerate(text):
        vowel = ch in _VOWELS or (ch == "y" and i > 0)
        if vowel and not inside:
            groups += 1
        inside = vowel
    return groups


def _short_cvc(text: str) -> bool:
    """One syllable ending consonant-vowel-consonant (``hop``, ``cod``)."""
    if len(text) < 3 or len(text) > 4 or _vowel_groups(text) != 1:  # boundaries: number-ok
        return False
    last, mid, before = text[-1], text[-2], text[-3]  # boundaries: number-ok
    return (last not in _VOWELS and last not in "wxy"
            and (mid in _VOWELS) and before not in _VOWELS)


def _plural(word: str) -> str:
    if word.endswith("sses"):
        return word[:-2]
    if word.endswith("ies") and len(word) > _MIN_WORD + 1:
        return word[:-3] + "y"  # boundaries: number-ok
    if word.endswith(_SIBILANT_ES):
        return word[:-2]
    if word.endswith("s") and not word.endswith(_NO_PLURAL_END):
        return word[:-1]
    return word


def _verb_form(word: str) -> str:
    if word.endswith("ied") and len(word) - 3 >= 2:  # boundaries: number-ok
        return word[:-3] + "y"  # boundaries: number-ok
    for ending in ("ing", "ed"):
        if not word.endswith(ending):
            continue
        root = word[: -len(ending)]
        needed = _MIN_ROOT + (1 if word.endswith("eed") else 0)
        if len(root) < needed or not _has_vowel(root):
            return word
        if word.endswith("eed"):  # ``agreed`` -> ``agree`` (final-e step follows)
            return word[:-1]
        if len(root) >= 2 and root[-1] == root[-2] and root[-1] not in _VOWELS + _KEEP_DOUBLE:
            return root[:-1]
        return root + "e" if _short_cvc(root) else root
    return word


def _derived(word: str) -> str:
    for suffix, replacement, minimum in (
        ("ically", "ic", 3), ("ily", "y", 3), ("ly", "", 4), ("ness", "", 3), ("ment", "", 4)  # boundaries: number-ok
    ):
        if word.endswith(suffix) and len(word) - len(suffix) >= minimum:
            return word[: -len(suffix)] + replacement
    return word


def _final_e(word: str) -> str:
    if word.endswith("e") and len(word) >= _MIN_WORD and not _short_cvc(word[:-1]):
        return word[:-1]
    return word


@lru_cache(maxsize=65536)
def _stem(word: str) -> str:
    if len(word) < _MIN_WORD or not word.isalpha() or word in _FIXED:
        return word
    return _final_e(_derived(_verb_form(_plural(word))))


class English(LanguageUnit):
    code = "en"
    messages = None

    def tokenize(self, text: str) -> list[str]:
        """Possessive ``'s`` is dropped and contractions are joined:
        ``user's`` -> ``user``, ``don't`` -> ``dont`` (both apostrophes)."""
        words: list[str] = []
        for word in raw_words(self.fold(text)):
            if word.endswith(_POSSESSIVE):
                word = word[: -len(_POSSESSIVE)]
            word = word.replace(APOSTROPHE, "")
            if word:
                words.append(word)
        return words

    def stem(self, word: str) -> str:
        return _stem(self.fold(word))

    def stopwords(self) -> frozenset[str]:
        return _STOPWORDS

    def sensitive_folder_names(self) -> frozenset[str]:
        return _SENSITIVE

    def date_patterns(self):
        return DATES_EN

    def where_left_patterns(self):
        return WHERE_LEFT_EN

    def auto_search_ignored_words(self):
        return AUTO_SEARCH_IGNORED_EN


_STOPWORDS = frozenset(fold(w) for w in STOPWORDS_EN.split())
_SENSITIVE = frozenset(" ".join(fold(line).split()) for line in SENSITIVE_EN.splitlines() if line.strip())

ENGLISH = English()
