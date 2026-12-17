"""Italian language unit: search rules (folding, splitting, stemming, stop
words, sensitive folder words) and the message catalogue.

The stemmer is a small rule-based one written for this product. It aims for
**few false matches**: inflections of one word should share a stem, while
look-alike words should not (``casa``/``caso``, ``pesca``/``pesce``). It does
not try to unite every derived word.

How it works (on a folded word; words with digits, and words of three
letters or fewer, are returned unchanged):

1. A table of suffix rules (longest suffix first, each with a minimum length
   of what stays). A rule replaces the suffix by a fixed form, so all its
   variants meet: ``-zione/-zioni``, ``-atore/-atrice``, ``-mente``,
   ``-ale/-ali``, ``-ile/-ili``, ``-ante/-ente``, ``-ico/-ica/-ici/-iche``,
   ``-oso/-osa``, ``-ismo``, ``-ista``, ``-mento/-menti``,
   and the common verb endings (infinitive, gerund, participle,
   imperfect, ``-iamo``, ``-isce``, a few future and conditional forms).
   Verb forms end in the same stem as the third person (``parlare``,
   ``parlato``, ``parlando``, ``parlava`` -> ``parla``).
2. Otherwise a gender class on the final vowel: ``-a``/``-e`` become ``a``
   and ``-o``/``-i`` become ``o`` (``case`` = ``casa``, ``amici`` =
   ``amico``, ``casa`` != ``caso``). ``-io/-ii/-ia/-ie`` lose the ``i`` and
   spelling plurals (``-che``, ``-chi``, ``-ghe``, ``-ghi``) go back to
   ``-ca``, ``-co``, ``-ga``, ``-go``.
3. Nouns that end in ``-e`` in the singular (``pesce``, ``cane``, ``nome``)
   come from a short list; they keep ``-e`` and meet their ``-i`` plural.

Known weaknesses: an ``-e`` noun missing from the list does not meet its
``-i`` plural (``cane`` is listed, a rare one is not); masculine and feminine
forms of one adjective stay apart (``amico``/``amica``); first and second
person of the present (``parlo``, ``parli``) and the third person plural
(``parlano``) do not meet the infinitive; feminine participles in ``-ita``/``-ite``
(``finita``) are left alone so that nouns in ``-ità`` (``attivita``) keep their own stem; irregular verbs and stem changes
(``andare``/``vado``) are not covered.
"""

from __future__ import annotations

from functools import lru_cache

from engine.lang.base import APOSTROPHE, LanguageUnit, SecretVocabulary, fold, raw_words
from engine.lang.context_words import AUTO_SEARCH_IGNORED_IT, DATES_IT, WHERE_LEFT_IT
from engine.lang.messages_it import MESSAGES
from engine.lang.words_it import E_NOUNS_IT, SENSITIVE_IT, STOPWORDS_IT

_MIN_WORD = 4  # boundaries: number-ok; words up to three letters are never changed
_MIN_STEM = 3  # what is left of a word after a gender-class change or a verb suffix  # boundaries: number-ok


def _suffix_rules() -> tuple[tuple[str, str, int], ...]:
    """(suffix, replacement, minimum length of what stays), longest suffix first."""
    verb = "a"  # every verb form of one verb ends in the third-person stem
    rules: list[tuple[str, str, int]] = []

    def add(suffixes: str, replacement: str, minimum: int) -> None:
        rules.extend((suffix, replacement, minimum) for suffix in suffixes.split())

    add("zione zioni", "zion", 1)
    add("sione sioni", "sion", 2)
    add("ione ioni", "ion", 3)  # boundaries: number-ok
    add("atore atori atrice atrici", "ator", 2)
    add("tore tori trice trici", "tor", 2)
    add("ismo ismi", "ism", 3)  # boundaries: number-ok
    add("ista isti iste", "ist", 3)  # boundaries: number-ok
    add("mento menti", "ment", 3)  # boundaries: number-ok
    add("ante anti", "ant", 3)  # boundaries: number-ok
    add("ente enti", "ent", 3)  # boundaries: number-ok
    add("ale ali", "al", 2)
    add("ile ili", "il", 2)
    add("oso osa osi ose", "os", 3)  # boundaries: number-ok
    add("ico ica ici iche", "ic", 3)  # boundaries: number-ok
    add("ario aria ari arie", "ari", 3)  # boundaries: number-ok
    add("ese esi", "es", 3)  # boundaries: number-ok
    add("ore ori", "or", 2)
    # verbs
    add("erebbero erebbe eranno eremo erete erai erei", verb, 3)  # boundaries: number-ok
    add("irebbero irebbe iranno iremo irete irai irei", verb, 3)  # boundaries: number-ok
    add("iscono isce isci isca ischi", verb, 3)  # boundaries: number-ok
    add("avamo avate avano ava avo avi", verb, 3)  # boundaries: number-ok
    add("evamo evate evano eva evo evi", verb, 4)  # boundaries: number-ok
    add("arono erono iamo ando endo", verb, 3)  # boundaries: number-ok
    add("ano ono", verb, 3)  # present, third plural: controllano, partono  # boundaries: number-ok
    add("are ere ire", verb, 3)  # boundaries: number-ok
    add("ato ata ati ate ito iti", verb, 3)  # boundaries: number-ok
    add("uto uta uti ute", verb, 4)  # boundaries: number-ok
    return tuple(sorted(rules, key=lambda rule: -len(rule[0])))


_RULES = _suffix_rules()
_ADVERB = "mente"
_ADVERB_MIN = 4  # boundaries: number-ok
_SPELLING = (("che", "ca"), ("chi", "co"), ("ghe", "ga"), ("ghi", "go"))
_VERB_SUFFIXES = frozenset(rule[0] for rule in _RULES if rule[1] == "a")
_E_NOUNS = frozenset(fold(w) for w in E_NOUNS_IT.split())


def _verb_root(root: str) -> str:
    """``mangi`` (from ``mangiare``) and ``mang`` (from ``mangiamo``) meet."""
    if root.endswith("i") and len(root) > _MIN_WORD - 1:
        return root[:-1]
    return root


def _gender_class(word: str) -> str:
    if len(word) < _MIN_WORD:
        return word
    if word in _E_NOUNS:
        return word
    if word.endswith("i") and word[:-1] + "e" in _E_NOUNS:
        return word[:-1] + "e"
    for ending, replacement in _SPELLING:
        # not after another c/g: ``occhi`` must still meet ``occhio``
        if word.endswith(ending) and len(word) - 3 >= 2 and word[-4:-3] not in "cg":  # boundaries: number-ok
            return word[: -len(ending)] + replacement
    if len(word) - 2 >= _MIN_STEM:
        if word.endswith(("ia", "ie")):
            return word[:-2] + "a"
        if word.endswith(("io", "ii")):
            return word[:-2] + "o"
    last = word[-1]
    if last in "ae":
        return word[:-1] + "a"
    if last in "oi":
        return word[:-1] + "o"
    return word


@lru_cache(maxsize=65536)
def _stem(word: str) -> str:
    if len(word) < _MIN_WORD or not word.isalpha():
        return word
    if word in _E_NOUNS or (word.endswith("i") and word[:-1] + "e" in _E_NOUNS):
        return _gender_class(word)
    if word.endswith(_ADVERB) and len(word) - len(_ADVERB) >= _ADVERB_MIN:
        base = word[: -len(_ADVERB)]
        if base.endswith("a"):  # rapidamente -> rapido
            base = base[:-1] + "o"
        return _stem(base)
    for suffix, replacement, minimum in _RULES:
        if word.endswith(suffix) and len(word) - len(suffix) >= minimum:
            root = word[: -len(suffix)]
            if suffix in _VERB_SUFFIXES:
                root = _verb_root(root)
            return root + replacement
    return _gender_class(word)


class Italian(LanguageUnit):
    code = "it"
    messages = MESSAGES

    def tokenize(self, text: str) -> list[str]:
        """Elided articles and prepositions are split from the word:
        ``dell'Università`` -> ``["dell", "universita"]`` (both apostrophes)."""
        words: list[str] = []
        for word in raw_words(self.fold(text)):
            words.extend(part for part in word.split(APOSTROPHE) if part)
        return words

    def stem(self, word: str) -> str:
        return _stem(self.fold(word))

    def stopwords(self) -> frozenset[str]:
        return _STOPWORDS

    def sensitive_folder_names(self) -> frozenset[str]:
        return _SENSITIVE

    def date_patterns(self):
        return DATES_IT

    def where_left_patterns(self):
        return WHERE_LEFT_IT

    def auto_search_ignored_words(self):
        return AUTO_SEARCH_IGNORED_IT

    def secret_vocabulary(self) -> SecretVocabulary:
        return _SECRETS


# "chiave" alone is not a name ("la chiave del problema"); "parola" alone
# means "word". Only these phrases name a secret.
_SECRETS = SecretVocabulary(
    password_names=("parola d'ordine", "codice di accesso"),
    secret_names=("chiave API", "chiave segreta"),
    credential_names=("credenziali",),
    copulas=("è",),
)

_STOPWORDS = frozenset(fold(w) for w in STOPWORDS_IT.split())
_SENSITIVE = frozenset(" ".join(fold(line).split()) for line in SENSITIVE_IT.splitlines() if line.strip())

ITALIAN = Italian()
