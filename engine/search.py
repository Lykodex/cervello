"""Search (layer 3).

Word matching only: no model, no network. Language rules come from the
language unit through :class:`engine.index.Analyzer`: a query is read in
each search language (Italian, English) and every reading is scored; a
section keeps its best reading. Extra queries (other words, other language)
are more readings of the same search.

Two ways in:

* :func:`auto_search`, the message-context path (called for every user message): strict.
  A message that is too short, or holds only stop words, is not searched
  (TOO_SHORT). A section is a *meaningful* match only when it covers enough
  of the query (weighted by word rarity), matches at least two query words
  when the query has two or more, and, for a one-word query, has the word in
  the title, an alias or the heading, or the word is rare. Otherwise the
  result is empty.
* :func:`find`, the explicit search command: looser (any matching word
  counts), list view, extra queries, archived notes on request; "not found"
  is its own status.

Ranking (author's choice; numbers in ``settings``): for every query word
``idf × (title weight [in title/alias/file name] + heading weight [in the
section heading] + BM25 body part)``, summed, times the weighted share of
query words matched. Sections are delivered whole (heading to next heading),
cut around the best line when longer than the limit.

Visibility and state on every path: private notes are never
in the index's text, so they cannot match and their existence cannot change
any output (the empty result is byte for byte the same with or without
them). Archived and retired notes are left out of automatic search; the
explicit search shows them only on request, marked as not live. A note
changed since it was indexed is not delivered until refreshed.

Change marks: lines carrying a mark (``mdfile.change_marks``) are not
delivered as current: the line is replaced by a short note from the
catalogue that says it changed and gives the new text with its link; for an
"updated" research line the new finding comes first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from engine import index as index_mod
from engine import lang, mdfile, settings
from engine.lang import vault_words
from engine.settings import Notice

FOUND = "found"
NOT_FOUND = "not_found"
TOO_SHORT = "too_short"  # automatic search only: the message is not searched
WEAK = "weak"  # automatic search with abstention on: only weak matches, no section given

AUTO = "auto"  # automatic search: any shared meaningful word, ranked
STRICT = "strict"  # automatic search, abstention on: only meaningful matches
FIND = "find"

_MARK_MESSAGES = {
    vault_words.MARK_CHANGED: "search.mark_changed",
    vault_words.MARK_OBSOLETE: "search.mark_obsolete",
    vault_words.MARK_UPDATED: "search.mark_updated",
    vault_words.MARK_CONFLICT: "search.mark_conflict",
}


@dataclass(frozen=True)
class Change:
    """A change mark in a delivered section. ``line`` is the line number of
    the old statement in the note; ``note`` the Italian text delivered in
    its place."""

    kind: str
    date: Optional[str]
    line: Optional[int]
    new_text: str
    links: tuple[str, ...]
    note: str
    on_heading: bool = False  # the old statement is the section heading itself
    old: str = ""  # the old statement (in ``note`` only, never as current text)


@dataclass(frozen=True)
class Hit:
    path: str
    title: str
    heading: Optional[str]  # the section the piece starts in
    parents: tuple[str, ...]  # headings of the enclosing sections, outermost first
    headings: tuple[str, ...]  # every section heading the piece holds or starts in
    level: int
    line: int
    date: Optional[str]
    state: str
    text: str
    truncated: bool
    changes: tuple[Change, ...]
    notices: tuple[Notice, ...]
    heading_changed: bool  # the heading is an old statement (a change mark under it)
    score: float  # for ordering only; not part of any output


@dataclass(frozen=True)
class Result:
    status: str
    hits: tuple[Hit, ...] = ()
    notice: Optional[Notice] = None


@dataclass
class _Candidate:
    unit: index_mod.UnitRow
    file: index_mod.FileRow
    score: float
    coverage: float
    matched: tuple[str, ...]


# ===========================================================================
# public entry points
# ===========================================================================
def auto_search(index: index_mod.Index, message: str, *, abstention: Optional[bool] = None) -> Result:
    """Sections for a user message (message-context path), or an empty
    result. Every section sharing a meaningful word with the message is a
    candidate; the best ones come back (owner decision, 2026-12-09). With
    abstention on (setting ``abstention``, default off) only meaningful
    matches are given; when there are only weak ones the result is WEAK with
    the one-line "no reliable match" notice instead of sections."""
    values = index.settings.values
    if len(lang.fold(message).strip()) < values["auto_search_min_message_chars"]:
        return Result(TOO_SHORT)
    readings = _without_ignored(index, _readings(index, [message]))
    if not readings:
        return Result(TOO_SHORT)
    limit = values["auto_search_max_results"]
    if values["abstention"] if abstention is None else abstention:
        hits = _search(index, readings, STRICT, include_archived=False, limit=limit)
        if hits:
            return Result(FOUND, hits)
        if _search(index, readings, AUTO, include_archived=False, limit=1):
            return Result(WEAK, notice=Notice("search.no_reliable_match", {}))
        return Result(NOT_FOUND)
    hits = _search(index, readings, AUTO, include_archived=False, limit=limit)
    return Result(FOUND, hits) if hits else Result(NOT_FOUND)


def find(index: index_mod.Index, queries: Sequence[str], *, include_archived: bool = False,
         limit: Optional[int] = None, one_per_note: bool = False) -> Result:
    """Explicit search: one query plus any extra queries (other words or
    another language). NOT_FOUND is a result of its own."""
    values = index.settings.values
    readings = _readings(index, queries)
    if not readings:
        return Result(NOT_FOUND, notice=Notice("search.no_terms", {}))
    hits = _search(index, readings, FIND, include_archived=include_archived,
                   limit=values["find_max_results"] if limit is None else limit,
                   per_note=1 if one_per_note else None)
    if not hits:
        return Result(NOT_FOUND, notice=Notice("search.not_found", {}))
    return Result(FOUND, hits)


# ===========================================================================
# scoring
# ===========================================================================
def _readings(index: index_mod.Index, queries: Sequence[str]) -> list[tuple[str, ...]]:
    readings: list[tuple[str, ...]] = []
    for query in queries:
        for reading in index.analyzer.interpretations(query):
            if any(not term.split(":", 1)[1].isdigit() for term in reading) and reading not in readings:
                readings.append(reading)
    return readings


def _without_ignored(index: index_mod.Index, readings: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """Automatic search only (owner decision, 2026-12-09, trial round): the
    product's own words and question-pattern words (``lang.auto_search_ignored``)
    are not meaningful: they leave every reading, so they count neither for
    the two-shared-words rule nor in the coverage denominator. A message left
    with no meaningful word is not searched."""
    analyzer = index.analyzer
    words = " ".join(sorted(lang.auto_search_ignored()))
    ignored = {term for unit in analyzer.languages for term in analyzer.words(unit, words)}
    out: list[tuple[str, ...]] = []
    for reading in readings:
        kept = tuple(term for term in reading if term not in ignored)
        if any(not term.split(":", 1)[1].isdigit() for term in kept) and kept not in out:
            out.append(kept)
    return out


def _idf(units: int, df: int) -> float:
    return math.log(1.0 + (units - df + 0.5) / (df + 0.5))  # boundaries: number-ok (BM25 idf)


def _search(index: index_mod.Index, readings: list[tuple[str, ...]], mode: str, *,
            include_archived: bool, limit: int, per_note: Optional[int] = None) -> tuple[Hit, ...]:
    values = index.settings.values
    terms = list(dict.fromkeys(term for reading in readings for term in reading))
    # Only words the vault holds count, and at most the rarest
    # ``search_max_query_terms`` of them: a very long message stays fast.
    df = index.frequencies(terms)
    named = index.title_terms_present(terms)
    present = [term for term in terms if df.get(term, 0) or term in named]
    present.sort(key=lambda term: df.get(term, 0))
    selected = set(present[: values["search_max_query_terms"]])
    if not selected:
        return ()
    postings = index.postings(selected)
    titles = index.title_matches(selected)
    total = max(1, index.unit_count())
    in_unit: dict[int, dict[str, tuple[int, int]]] = {}
    for term, unit_id, body, heading in postings:
        in_unit.setdefault(unit_id, {})[term] = (body, heading)
    in_title: dict[int, set[str]] = {}
    for term, file_id in titles:
        in_title.setdefault(file_id, set()).add(term)
    first = index.first_units(in_title)
    units = index.units(set(in_unit) | set(first.values()))
    files = index.files({u.file_id for u in units.values()})
    allowed = {index_mod.LIVE} | ({index_mod.ARCHIVED, index_mod.RETIRED} if include_archived else set())
    idf = {term: _idf(total, df.get(term, 0)) for term in selected}
    k1, b = values["search_bm25_k1"], values["search_bm25_b"]
    w_title, w_head = values["search_weight_title"], values["search_weight_heading"]
    average = index.average_length()
    rare_df = max(1.0, values["strict_rare_max_share"] * total)
    plans = []  # per reading: its selected words, their weight, how many words it has
    for reading in readings:
        mine = frozenset(term for term in reading if term in selected)
        if mine:
            plans.append((mine, sum(idf[term] for term in mine), len(reading)))

    candidates: list[_Candidate] = []
    for unit in units.values():
        row = files.get(unit.file_id)
        if row is None or row.visibility == index_mod.PRIVATE or row.state not in allowed:
            continue
        if mode != FIND and row.visibility not in index_mod.AUTO_VISIBLE:
            continue
        found = in_unit.get(unit.id, {})
        title_terms = in_title.get(unit.file_id, set()) if first.get(unit.file_id) == unit.id or found else set()
        here = set(found) | title_terms
        best: Optional[_Candidate] = None
        for mine, weight, words in plans:
            matched = sorted(here & mine)
            if not matched:
                continue
            score = matched_weight = 0.0
            strong = False
            for term in matched:
                body, heading = found.get(term, (0, 0))
                in_head, in_name = heading > 0, term in title_terms
                matched_weight += idf[term]
                strong = strong or in_head or in_name or df.get(term, 0) <= rare_df
                part = body * (k1 + 1) / (body + k1 * (1 - b + b * unit.length / average)) if body else 0.0
                score += idf[term] * (w_title * in_name + w_head * in_head + part)
            coverage = matched_weight / weight
            if mode == STRICT and not _meaningful(values, words, len(matched), coverage, strong):
                continue
            if mode == AUTO and not _shared_enough(values, words, len(matched)):
                continue
            candidate = _Candidate(unit, row, score * coverage, coverage, tuple(matched))
            if best is None or candidate.score > best.score:
                best = candidate
        if best is not None:
            candidates.append(best)
    candidates.sort(key=lambda c: (-c.score, c.file.relpath, c.unit.ord))
    # Only deliverable notes count, also for the thresholds: a note changed
    # since indexed (or unreadable, or waiting for a download) is skipped
    # before anything is measured against it.
    current: dict[int, bool] = {}
    good_notes = 0
    deliverable: list[_Candidate] = []
    for candidate in candidates:
        file_id = candidate.file.id
        if file_id not in current:
            if good_notes >= limit:
                break  # enough distinct notes to fill the result
            current[file_id] = index.current(candidate.file)
            good_notes += current[file_id]
        if current[file_id]:
            deliverable.append(candidate)
    if mode == STRICT and deliverable:
        floor = deliverable[0].score * values["strict_relative_floor"]
        deliverable = [c for c in deliverable if c.score >= floor]
    # Variety first: the best section of each note, in score order, then the
    # second sections (a note's sections do not crowd the first places).
    rank: dict[int, int] = {}
    order = []
    for candidate in deliverable:
        position = rank.get(candidate.file.id, 0)
        rank[candidate.file.id] = position + 1
        order.append((position, len(order), candidate))
    cap = values["search_units_per_note"] if per_note is None else per_note
    hits = [_hit(index, c) for position, _seq, c in sorted(order, key=lambda item: item[:2]) if position < cap]
    return tuple(hits[:limit])


def _shared_enough(values, words: int, shared: int) -> bool:
    """The gate of automatic search (owner decision, 2026-12-09); both tests
    must pass. Overlap: ``shared`` meaningful words in common, at least
    ``auto_search_min_shared_words`` of them (a single one when the message
    has only one). Coverage: the shared words over the message's length,
    at least ``auto_search_min_coverage``, where the length counts as no
    more than ``auto_search_coverage_cap_words`` words: a long message is
    judged by what it shares, not penalised for how much it says."""
    if shared < min(words, values["auto_search_min_shared_words"]):
        return False
    return shared / min(words, values["auto_search_coverage_cap_words"]) >= values["auto_search_min_coverage"]


def _meaningful(values, words: int, matched: int, coverage: float, strong: bool) -> bool:
    """Automatic search: is this section a meaningful match? ``coverage`` is
    the rarity-weighted share of the query words the vault holds that this
    section matches; ``matched / words`` the plain share of all query words
    (words the vault does not hold count here: a query about something
    absent stays unmatched)."""
    if coverage < values["strict_min_coverage"]:
        return False
    if matched / words < values["strict_min_word_share"]:
        return False
    if words >= 2:
        return matched >= 2
    return strong


# ===========================================================================
# delivery: change marks, cutting
# ===========================================================================
def _hit(index: index_mod.Index, candidate: _Candidate) -> Hit:
    unit, row = candidate.unit, candidate.file
    text, marks = index.unit_content(unit.id)
    text, changes = render_marks(text, marks)
    text, truncated = _cut(index, text, set(candidate.matched),
                           index.settings.values["search_section_max_chars"])
    notices = (Notice("index.status_conflict", {"path": row.relpath}),) if row.status_conflict else ()
    heading_changed = any(change.on_heading and change.line == unit.line for change in changes)
    return Hit(row.relpath, row.title or "", unit.heading, unit.parents, unit.headings, unit.level, unit.line,
               row.note_date,
               row.state, text, truncated, changes, notices, heading_changed, candidate.score)


def render_changes(text: str, first_line: int = 1) -> tuple[str, tuple[Change, ...]]:
    """``text`` (a whole note or section) with every marked statement
    replaced by its catalogue note, and the marks found. ``first_line`` is
    the note line ``text`` starts at."""
    rows = []
    for span in mdfile.mark_spans(text):
        mark = span.mark
        rows.append((mark.kind, mark.date.isoformat() if mark.date else None, mark.date_text,
                     mark.line + first_line - 1, mark.own_line,
                     span.heading if span.heading is not None else mark.statement, mark.new_text,
                     span.start, span.end, span.lead, span.heading is not None))
    return render_marks(text, tuple(rows))


def _span_order(row: tuple) -> tuple:
    _kind, _date, _text, line, _own, _old, _new, start, *_rest = row
    return start, line


def render_marks(text: str, rows: tuple) -> tuple[str, tuple[Change, ...]]:
    """Replace the stored mark spans of a piece (``index._piece_marks``; the
    marks were found on the whole note, so a piece cut inside a code block
    or a long line is rendered right) by their catalogue notes."""
    if not rows:
        return text, ()
    changes: list[Change] = []
    out: list[str] = []
    cursor = 0
    for kind, date_iso, date_text, line, _own, old, new, start, end, lead, on_heading in sorted(
            rows, key=_span_order):
        date = date_iso or date_text or lang.message("search.mark_no_date")
        note = lang.message(_MARK_MESSAGES[kind], date=date, old=old, new=new)
        links = tuple(link.target for link in mdfile.parse(new).links)
        changes.append(Change(kind, date_iso, line, new, links, note, on_heading, old))
        if start < cursor:  # a second mark on the same statement
            out.append(" " + note)
        else:
            out.append(text[cursor:start] + lead + note)
        cursor = max(cursor, end)
    out.append(text[cursor:])
    return "".join(out), tuple(changes)


def _cut(index: index_mod.Index, text: str, matched: set[str], limit: int) -> tuple[str, bool]:
    """The section as is, or a window of whole lines around the line with
    the most matched words when it is longer than ``limit``."""
    if len(text) <= limit:
        return text, False
    lines = text.split("\n")
    scores = [len(matched.intersection(index.analyzer.counts(line))) for line in lines]
    best = max(range(len(lines)), key=lambda i: (scores[i], -i))
    start = end = best
    size = len(lines[best])
    while True:
        grown = False
        if start > 0 and size + len(lines[start - 1]) + 1 <= limit:
            start -= 1
            size += len(lines[start]) + 1
            grown = True
        if end + 1 < len(lines) and size + len(lines[end + 1]) + 1 <= limit:
            end += 1
            size += len(lines[end]) + 1
            grown = True
        if not grown:
            break
    window = "\n".join(lines[start:end + 1])
    if start > 0 and lines[0].lstrip().startswith("#"):
        window = lines[0] + "\n" + window  # keep the heading
    return window[: limit + len(lines[0]) + 1], True
