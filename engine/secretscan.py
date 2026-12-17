"""Recognise secret values in text.

Layer 1; imports ``settings`` (thresholds, the filter setting), ``paths``
(where a request comes from) and ``lang`` (how each language names secrets)
from layer 0. :func:`scan` finds the spans of
recognised secrets; :func:`mask` replaces them with a placeholder the caller
supplies (its text comes from the language catalogue). Nothing here ever
returns, logs or formats a secret value: a :class:`Finding` carries only the
kind, the span and the line.

Recognised kinds: private key
PEM blocks, cloud access keys (AWS, Google API), code-hosting tokens (GitHub,
GitLab), AI API keys (Anthropic, OpenAI), chat tokens (Slack token and
webhook, Telegram bot token), Stripe keys, JWTs, bearer tokens, passwords in
URLs, and key-value assignments (``password: ...``, ``api_key=...``).
A format that is not in this list is not caught; that is documented, not
guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

from engine import lang, paths, settings
from engine.lang.base import APOSTROPHES

PRIVATE_KEY = "private_key"
AWS_ACCESS_KEY = "aws_access_key"
GOOGLE_API_KEY = "google_api_key"
GITHUB_TOKEN = "github_token"
GITLAB_TOKEN = "gitlab_token"
ANTHROPIC_API_KEY = "anthropic_api_key"
OPENAI_API_KEY = "openai_api_key"
SLACK_TOKEN = "slack_token"
SLACK_WEBHOOK = "slack_webhook"
TELEGRAM_BOT_TOKEN = "telegram_bot_token"
STRIPE_KEY = "stripe_key"
JWT = "jwt"
BEARER_TOKEN = "bearer_token"
URL_PASSWORD = "url_password"
PASSWORD = "password"  # key-value with a password-like key
SECRET_ASSIGNMENT = "secret_assignment"  # key-value with a token/secret-like key

# Characters a token is made of; a token ends where they end.
_T = r"A-Za-z0-9_\-"
_NOT_BEFORE = rf"(?<![{_T}])"
_NOT_AFTER = rf"(?![{_T}])"
# Mixed case and a digit somewhere in the token that follows (real keys have
# all three; words and slugs do not).
_MIXED = rf"(?=[{_T}]*[0-9])(?=[{_T}]*[A-Z])(?=[{_T}]*[a-z])"

_PEM_LABEL = r"(?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?"

# A Telegram bot token starts with the bot's number (8 to 10 digits) and a
# colon. The number begins a word, or comes straight after "bot", as in the
# address the bot API is called at (``.../bot<number>:<token>/...``).
_TELEGRAM_ID = r"(?:(?<![A-Za-z0-9_])|(?<=bot))[0-9]{8,10}:"
# kind -> pattern; the whole match (or the ``value`` group) is the secret.
_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # An unclosed block runs to the end of the text (fail closed).
    (PRIVATE_KEY, re.compile(rf"-----BEGIN {_PEM_LABEL}-----.*?(?:-----END {_PEM_LABEL}-----|\Z)", re.S)),
    (AWS_ACCESS_KEY, re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Za-z0-9])")),
    (GOOGLE_API_KEY, re.compile(rf"{_NOT_BEFORE}AIza[{_T}]{{35}}{_NOT_AFTER}")),
    (GITHUB_TOKEN, re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})"
                              r"(?![A-Za-z0-9_])")),
    (GITLAB_TOKEN, re.compile(rf"{_NOT_BEFORE}glpat-[{_T}]{{20,}}{_NOT_AFTER}")),
    (ANTHROPIC_API_KEY, re.compile(rf"{_NOT_BEFORE}sk-ant-[{_T}]{{20,}}{_NOT_AFTER}")),
    (OPENAI_API_KEY, re.compile(rf"{_NOT_BEFORE}sk-(?!ant-){_MIXED}[{_T}]{{20,}}{_NOT_AFTER}")),
    (SLACK_TOKEN, re.compile(r"(?<![A-Za-z0-9_\-])(?:xox[abposr]|xapp)-[A-Za-z0-9\-]{10,}(?![A-Za-z0-9_\-])")),
    (SLACK_WEBHOOK, re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9_/\-]{20,}")),
    (TELEGRAM_BOT_TOKEN, re.compile(_TELEGRAM_ID + rf"[{_T}]{{35}}{_NOT_AFTER}")),
    (STRIPE_KEY, re.compile(r"(?<![A-Za-z0-9_])(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}(?![A-Za-z0-9_])")),
    (JWT, re.compile(rf"{_NOT_BEFORE}eyJ[{_T}]{{8,}}\.eyJ[{_T}]{{8,}}\.[{_T}]{{8,}}{_NOT_AFTER}")),
    (BEARER_TOKEN, re.compile(r"(?i:\bbearer)[ \t]+(?P<value>[A-Za-z0-9_\-.=+/~]{20,})")),
    # The password runs to the last "@" before the host (it may hold "@").
    (URL_PASSWORD, re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]{0,31}://[^\s:/@]{1,256}:(?P<value>[^\s/]+)@[^\s/@]")),
)

# Key-value assignments: ``key: value``, ``key = "value"``, ``"key": "value"``,
# ``DB_PASSWORD=value``, ``**password**: value``. Keys are matched whole
# (``passwordless`` is not a key); up to four prefix parts ending in ``_``,
# ``-`` or ``.`` are allowed (``my_api_key``), bounded so long ``a_a_a...``
# chains stay linear. The value runs to the next white space or line end, or
# to the closing quote when it is quoted. An unquoted value also stops before
# ``;``, ``,``, ``&`` or ``|`` when a new ``name=`` follows (connection
# strings, query strings, tables); a separator not followed by one stays in
# the value, so a password that holds ``,`` or ``;`` is masked whole.
# English technical names, always known whatever the language of the notes;
# the language units add their own (``lang``: ``chiave API``...). The name may
# also end a camelCase identifier: lower-case letters and digits, then the
# name with a capital first letter (``smtpPassword``, ``webhookSecret``,
# ``sessionToken``). Italian "parola" is no name: alone it means "word".
_PASSWORD_KEYS = r"password|passwd|pwd|passphrase"
_SECRET_KEYS = (r"client[_\-]?secret|secret[_\-]?key|secret|api[_\-]?key|apikey|access[_\-]?key"
                r"|private[_\-]?key")
_TOKEN_KEYS = r"access[_\-]?token|auth[_\-]?token|refresh[_\-]?token|token"


def _phrase(name: str) -> str:
    """Regex of a name from a language unit: a space also matches ``_`` and
    ``-`` (or nothing), an apostrophe every apostrophe spelling."""
    words = []
    for word in name.split():
        words.append("".join(f"[{APOSTROPHES}]" if ch in APOSTROPHES else re.escape(ch) for ch in word))
    return r"[ \t_\-]?".join(words)


def _names(builtin: str, field: str) -> str:
    extra = [_phrase(n) for unit in lang.SEARCH_LANGUAGES for n in getattr(unit.secret_vocabulary(), field)]
    return "|".join(sorted(extra, key=len, reverse=True) + [builtin])


_VOCABULARIES = [unit.secret_vocabulary() for unit in lang.SEARCH_LANGUAGES]
_COPULAS = "|".join(re.escape(c) for v in _VOCABULARIES for c in v.copulas) or r"(?!)"
_CREDENTIAL_NAMES = "|".join(_phrase(n) for v in _VOCABULARIES for n in v.credential_names) or r"(?!)"
_BARE_VALUE = (r"(?P<bare>(?:[^\s;,&|]|[;,&|](?![ \t]?[A-Za-z_][A-Za-z0-9_.\-]*(?: [A-Za-z_][A-Za-z0-9_.\-]*)?"
               r"[ \t]*=))+)")
_ASSIGNMENT = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z0-9]{1,64}[_\-.]){0,4}(?:[a-z][A-Za-z0-9]{0,63}(?=[A-Z]))?"
    rf"(?i:(?P<pw>{_names(_PASSWORD_KEYS, 'password_names')})|(?P<sec>{_names(_SECRET_KEYS, 'secret_names')})"
    rf"|(?P<tok>{_TOKEN_KEYS}))"
    r"(?![A-Za-z0-9])[*_`\"']{0,3}"
    rf"(?:[ \t]*[:=：][ \t]*|[ \t]+(?P<cop>(?i:{_COPULAS}))[ \t]+)"
    r"(?:\"(?P<dq>[^\"\n]*)\"|'(?P<sq>[^'\n]*)'|" + _BARE_VALUE + ")"
)
# ``credenziali: utente / password``: only the password part is a secret.
_CREDENTIALS = re.compile(
    rf"(?<![A-Za-z0-9])(?i:{_CREDENTIAL_NAMES})(?![A-Za-z0-9])[*_`\"']{{0,3}}[ \t]*[:=：][ \t]*"
    r"(?:[^\s/:]{1,256}[ \t]*[/:][ \t]*)?(?P<value>\S+)"
)
# Placeholders are recognised only by these exact shapes (the whole value).
# ``$NAME`` only without digits: ``$HUNTER2XYZ`` may be a password.
_PLACEHOLDER = re.compile(
    r"\$\{[^{}\n]*\}|<[^<>\n]*>|\{\{[^{}\n]*\}\}|\$[A-Z_]+|%[A-Za-z_]+%"
    r"|([*xX#•.\-_])\1{2,}|(?i:none|null|nil|undefined|true|false|empty|redacted)"
)
# Code, not a value: a dotted name (``config.secret``, ``process.env.KEY``)
# or a name followed by a call or an index (``os.getenv(...)``,
# ``os.environ[...]``, ``get_password()``).
_DOTTED_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_CALL_OR_INDEX = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*[(\[]")
# A bracketed placeholder may hold spaces (``<inserisci la password>``).
_BRACKETED = re.compile(r"\$\{[^{}\n]*\}|<[^<>\n]*>|\{\{[^{}\n]*\}\}")


@dataclass(frozen=True)
class Finding:
    """A recognised secret: its kind, its span in the text, its line (1-based).
    Never the value."""

    kind: str
    start: int
    end: int
    line: int


KINDS: tuple[str, ...] = tuple(kind for kind, _ in _TOKEN_PATTERNS) + (PASSWORD, SECRET_ASSIGNMENT)


def _looks_secret(value: str, strong: bool) -> bool:
    if _PLACEHOLDER.fullmatch(value):
        return False
    if strong:
        return len(value) >= settings.default("secret_value_min_chars")
    if len(value) < settings.default("token_value_min_chars") or any(ch.isspace() for ch in value):
        return False
    return any(ch.isdigit() for ch in value) and any(ch.isalpha() for ch in value)


def _bracketed_placeholder(text: str, start: int) -> bool:
    """A ``<...>``, ``${...}`` or ``{{...}}`` value that ends the value."""
    match = _BRACKETED.match(text, start)
    return match is not None and (match.end() == len(text) or text[match.end()].isspace())


def _looks_like_code(value: str) -> bool:
    return _DOTTED_NAME.fullmatch(value) is not None or _CALL_OR_INDEX.match(value) is not None


def _assignments(text: str, placeholders: tuple[str, ...]) -> Iterable[tuple[str, int, int]]:
    """Key-value secrets. The search goes on from the end of each value, which
    stops before a separator that starts a new ``name=``, so a rejected value
    (``token=abc&password=...``) never hides the next assignment. Each
    character is passed once: linear."""
    pos = 0
    while True:
        match = _ASSIGNMENT.search(text, pos)
        if match is None:
            return
        group = next(g for g in ("dq", "sq", "bare") if match.group(g) is not None)
        start, value = match.start(group), match.group(group)
        pos = max(match.end(group), start + 1)
        mark = next((p for p in placeholders if text.startswith(p, start)), None)
        if mark is not None:  # our own mask, written earlier
            pos = start + len(mark)
            continue
        if group == "bare" and (_bracketed_placeholder(text, start) or _looks_like_code(value)):
            continue
        if match.group("cop") is not None and not any(ch.isdigit() for ch in value):
            continue  # "la password è cambiata": prose, not a value
        if _looks_secret(value, match.group("tok") is None):
            yield (PASSWORD if match.group("pw") is not None else SECRET_ASSIGNMENT), start, match.end(group)


def _credentials(text: str, placeholders: tuple[str, ...]) -> Iterable[tuple[str, int, int]]:
    for match in _CREDENTIALS.finditer(text):
        value = match.group("value")
        if any(text.startswith(p, match.start("value")) for p in placeholders):
            continue  # our own mask, written earlier
        if not _PLACEHOLDER.fullmatch(value) and not _bracketed_placeholder(text, match.start("value")) \
                and _looks_secret(value, True):
            yield PASSWORD, match.start("value"), match.end("value")


def _candidates(text: str, placeholders: tuple[str, ...]) -> Iterable[tuple[str, int, int]]:
    for kind, pattern in _TOKEN_PATTERNS:
        for match in pattern.finditer(text):
            if "value" in pattern.groupindex:
                yield kind, match.start("value"), match.end("value")
            else:
                yield kind, match.start(), match.end()
    yield from _assignments(text, placeholders)
    yield from _credentials(text, placeholders)


def scan(text: str, *, placeholders: Iterable[str] = ()) -> tuple[Finding, ...]:
    """Recognised secrets in ``text``, in order, never overlapping (where two
    recognitions overlap the one that starts first, then the longer, wins).
    A value that starts with one of ``placeholders`` (the masks the caller
    writes) is not a secret, so masked text is not masked again."""
    marks = tuple(p for p in placeholders if p)
    found = sorted(_candidates(text, marks), key=lambda c: (c[1], -(c[2] - c[1])))
    result: list[Finding] = []
    end, line, counted = -1, 1, 0
    for kind, start, stop in found:
        if start < end or stop <= start:
            continue
        line += text.count("\n", counted, start)  # one pass: lines counted as we go
        counted = start
        result.append(Finding(kind, start, stop, line))
        end = stop
    return tuple(result)


def mask(text: str, findings: Iterable[Finding], placeholder: Callable[[str], str]) -> str:
    """``text`` with every finding replaced by ``placeholder(kind)`` (findings
    must not overlap, as :func:`scan` returns them)."""
    pieces: list[str] = []
    cursor = 0
    for finding in sorted(findings, key=lambda f: f.start):
        pieces.append(text[cursor:finding.start])
        pieces.append(placeholder(finding.kind))
        cursor = finding.end
    pieces.append(text[cursor:])
    return "".join(pieces)


# ---------------------------------------------------------------------------
# The secret rule for system writes (topics, receipts, lesson
# candidates). One definition shared by layer 2
# writers that may not call each other. The
# behaviour is the one ``notes`` applies.
# ---------------------------------------------------------------------------
MASKED = "masked"
REFUSED = "refused"

# A full session key (``session.derive_key``: the card prefix, a hyphen, the
# rest of the digest). The full key is never written into the
# vault, in any form; a text carrying one is refused whatever the filter
# setting. The shape is checked against ``session`` by a test (this layer
# cannot import it).
SESSION_KEY_KIND = "session_key"
_SESSION_KEY = re.compile(r"(?<![0-9A-Za-z-])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{24}(?![0-9A-Za-z-])")


def has_session_key(text: str) -> bool:
    """True when ``text`` holds something shaped like a full session key."""
    return bool(_SESSION_KEY.search(text))


def session_key_lines(text: str) -> list[int]:
    """1-based lines of ``text`` that hold a full session key."""
    return [i for i, line in enumerate(text.split("\n"), 1) if _SESSION_KEY.search(line)]

# Settings notices that leave the filter setting in doubt: the vault settings
# file cannot be read or is newer, or the filter entry is not a valid one.
_FILE_DOUBT = ("settings.file_unreadable", "settings.format_newer")
_ENTRY_DOUBT = ("settings.invalid_value", "settings.wrong_file", "settings.not_adjustable")


@dataclass(frozen=True)
class Place:
    """Where a recognised secret was: request field, line in it, kind. Never the value."""

    field: str
    line: int
    kind: str
    action: str  # MASKED or REFUSED


@dataclass(frozen=True)
class Guarded:
    """What a guarded request writes.

    ``texts``: the texts in the order given, masked when the filter is on.
    ``refused``: the filter is off, the request comes from outside the vault
    and carries a secret; nothing may be written. ``notices``: settings
    notices, the "filter assumed on" notice and the masked/refused notice.
    """

    texts: tuple[str, ...]
    places: tuple[Place, ...]
    refused: bool
    notices: tuple[settings.Notice, ...]


def filter_setting(vault: str, workspace: "paths.Workspace | None" = None
                   ) -> "tuple[bool, tuple[settings.Notice, ...]]":
    """(filter on, notices). The privacy side closes on bad input: when the setting cannot be
    known it counts as on and
    ``secretscan.filter_assumed`` says so."""
    loaded = settings.load_for(vault, workspace)
    vault_file = paths.vault_layout(vault).vault_settings
    doubt = any((n.key in _FILE_DOUBT and n.params.get("path") == vault_file)
                or (n.key in _ENTRY_DOUBT and n.params.get("key") == "secret_filter")
                for n in loaded.notices)
    if not doubt:
        return bool(loaded["secret_filter"]), loaded.notices
    try:
        shown = paths.to_vault_relpath(vault, vault_file)
    except ValueError:
        shown = vault_file
    return True, loaded.notices + (settings.Notice("secretscan.filter_assumed", {"path": shown}),)


def from_inside(vault: str, cwd: "str | None") -> bool:
    """A request comes from inside the vault when the calling process works in
    the vault or a folder inside it (links resolved). Unknown: outside
    (this prevents accidents, it is no security boundary)."""
    if not cwd:
        return False
    try:
        return paths.within_vault(vault, cwd)
    except (OSError, ValueError):
        return False


def _mask_text(kind: str) -> str:
    return lang.message("secretscan.mask", kind=kind)


def guard(vault: str, texts: "Iterable[tuple[str, str]]", *, cwd: "str | None", path: str,
          workspace: "paths.Workspace | None" = None) -> Guarded:
    """Apply the secret rule to ``(field, text)``
    pairs a request would write into ``path`` (an in-vault path, for the
    notices). Filter on: values are masked. Filter off: a request from
    outside the vault that carries a secret is refused; from inside it is
    written as given."""
    texts = list(texts)
    filter_on, notices = filter_setting(vault, workspace)
    keyed = tuple(Place(name, line, SESSION_KEY_KIND, REFUSED)
                  for name, text in texts for line in session_key_lines(text))
    if keyed:  # never written, filter on or off, inside or outside
        where = ", ".join(f"{p.field}:{p.line}" for p in keyed)
        return Guarded(tuple(t for _n, t in texts), keyed, True,
                       notices + (settings.Notice("secretscan.session_key", {"path": path, "where": where}),))
    masks = tuple(_mask_text(kind) for kind in KINDS)
    out: list[str] = []
    places: list[Place] = []
    for name, text in texts:
        found = scan(text, placeholders=masks)
        places += [Place(name, f.line, f.kind, MASKED if filter_on else REFUSED) for f in found]
        out.append(mask(text, found, _mask_text) if filter_on and found else text)
    placed = tuple(places)
    where = ", ".join(f"{p.field}:{p.line} {p.kind}" for p in placed)
    if not placed:
        return Guarded(tuple(out), (), False, notices)
    if filter_on:
        return Guarded(tuple(out), placed, False,
                       notices + (settings.Notice("secretscan.masked", {"path": path, "where": where}),))
    if from_inside(vault, cwd):
        return Guarded(tuple(out), (), False, notices)
    return Guarded(tuple(out), placed, True,
                   notices + (settings.Notice("secretscan.refused", {"path": path, "where": where}),))
