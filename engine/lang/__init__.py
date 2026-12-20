"""Language unit (layer 0). Messages are Italian only; search speaks Italian
and English.

Main API: :func:`get` (unit by code), :func:`message` (render a catalogue
entry), :func:`fold`, the units' ``tokenize``, ``stem``, ``stopwords`` and
``terms``, and :func:`is_sensitive_folder`.
"""

from __future__ import annotations

import string
from collections.abc import Iterable
from typing import Any

from engine.lang.base import LanguageUnit, fold
from engine.lang.en import ENGLISH
from engine.lang.it import ITALIAN

MESSAGE_LANGUAGE = ITALIAN
SEARCH_LANGUAGES: tuple[LanguageUnit, ...] = (ITALIAN, ENGLISH)

_UNITS = {unit.code: unit for unit in SEARCH_LANGUAGES}
_FORMATTER = string.Formatter()

__all__ = [
    "ENGLISH",
    "auto_search_ignored",
    "ITALIAN",
    "LanguageUnit",
    "MESSAGE_LANGUAGE",
    "SEARCH_LANGUAGES",
    "fold",
    "get",
    "is_sensitive_folder",
    "message",
    "message_fields",
]


def get(code: str) -> LanguageUnit:
    """Language unit for an ISO 639-1 code (KeyError if not supported)."""
    return _UNITS[code]


def is_sensitive_folder(
    folder_name: str, added: Iterable[str] = (), removed: Iterable[str] = ()
) -> bool:
    """Is a folder with this name sensitive? The built-in words of every
    search language (the English ones apply whatever the language), matched
    by whole word, plus the user's ``added`` and ``removed`` names
    (see :meth:`LanguageUnit.is_sensitive_folder`)."""
    builtin = frozenset().union(*(unit.sensitive_folder_names() for unit in SEARCH_LANGUAGES))
    return MESSAGE_LANGUAGE.is_sensitive_folder(folder_name, added, removed, builtin)


def auto_search_ignored() -> frozenset[str]:
    """Folded words that are not meaningful in the automatic search: every
    search language's list (the English one applies whatever the language)."""
    return frozenset(fold(word) for unit in SEARCH_LANGUAGES for word in unit.auto_search_ignored_words())


def message_fields(key: str) -> frozenset[str]:
    """Named fields a catalogue template expects."""
    template = MESSAGE_LANGUAGE.messages[key]
    return frozenset(name for _, name, _, _ in _FORMATTER.parse(template) if name)


def message(message_key: str, /, **params: Any) -> str:
    """Render catalogue entry ``message_key``. Unknown keys and missing or
    surplus parameters raise KeyError, so a broken call never ships half a
    sentence."""
    template = MESSAGE_LANGUAGE.messages[message_key]
    expected = message_fields(message_key)
    given = frozenset(params)
    if expected != given:
        raise KeyError(f"message {message_key!r} expects {sorted(expected)}, got {sorted(given)}")
    return template.format(**params)
