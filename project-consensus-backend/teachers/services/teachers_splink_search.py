"""Bounded, deterministic directory search behind the legacy search-splink API.

Search candidates are not identity matches.  No record-linkage probabilities,
training data, source bindings or catalog writes are involved.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata

from teachers.models import Teacher

_TITLE_PREFIXES = {
    "prof", "professor", "dr", "mr", "mrs", "ms", "miss",
    "assoc", "associate", "asst", "assistant", "ir", "capt",
}
_MAX_QUERY_CHARACTERS = 256
_MAX_QUERY_TOKENS = 12
_MAX_MATCH_STATES = 2048


def _text_tokens(raw: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", raw or "").casefold()
    return tuple(re.findall(r"[^\W_]+", text))


def _normalize_name(raw: str) -> str:
    return " ".join(t for t in _text_tokens(raw) if t not in _TITLE_PREFIXES)


def _one_edit_apart(left: str, right: str) -> bool:
    """One insertion, deletion, substitution or adjacent transposition."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        differences = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        if len(differences) == 1:
            return True
        if len(differences) == 2:
            a, b = differences
            return b == a + 1 and left[a] == right[b] and left[b] == right[a]
        return False
    shorter, longer = sorted((left, right), key=len)
    i = 0
    while i < len(shorter) and shorter[i] == longer[i]:
        i += 1
    return shorter[i:] == longer[i + 1:]


def _token_cost(query: str, candidate: str, *, typo: bool) -> int | None:
    if query == candidate:
        return 0
    # A single Latin initial must be a whole token. Chinese names may be
    # searched by a literal surname inside an unsegmented name token.
    if any("\u3400" <= c <= "\u9fff" for c in query) and query in candidate:
        return 1
    if len(query) >= 2 and candidate.startswith(query):
        return 1
    if typo and min(len(query), len(candidate)) >= 4 and _one_edit_apart(query, candidate):
        return 3
    return None


def _match_tokens(query: tuple[str, ...], candidate: tuple[str, ...], *, typo: bool):
    """Cover every query token without reusing candidate tokens.

    Adjacent groups of up to three words can join on either side, allowing
    Xiao-lin / Xiao lin / Xiaolin. Groups can match in any order. At most one
    group may use a spelling edit; department/tags never use spelling edits.
    Work is bounded for unusually long or repeated input.
    """
    if not query or not candidate:
        return None
    spans = [
        ("".join(candidate[start:start + size]), ((1 << size) - 1) << start)
        for start in range(len(candidate))
        for size in range(1, min(3, len(candidate) - start) + 1)
    ]
    # The common one-word case has no remaining words to assign.
    if len(query) == 1:
        matches = (
            (cost, mask.bit_count()) for word, mask in spans
            if (cost := _token_cost(query[0], word, typo=typo)) is not None
        )
        return min(matches, key=lambda pair: (pair[0], -pair[1]), default=None)

    visited = 0

    @lru_cache(maxsize=_MAX_MATCH_STATES)
    def visit(position, used, edited):
        nonlocal visited
        visited += 1
        if position == len(query):
            return 0, used.bit_count()
        best = None
        for size in range(1, min(3, len(query) - position) + 1):
            group = query[position:position + size]
            word = "".join(group)
            joined_initials = size > 1 and any(len(t) == 1 and t.isascii() and t.isalpha() for t in group)
            for field_word, mask in spans:
                if visited >= _MAX_MATCH_STATES:
                    return best
                if used & mask:
                    continue
                cost = _token_cost(word, field_word, typo=typo and not edited)
                if cost is None:
                    continue
                if joined_initials and cost != 0:
                    continue
                rest = visit(position + size, used | mask, edited or cost == 3)
                if rest is None:
                    continue
                result = cost + rest[0], rest[1]
                if best is None or (result[0], -result[1]) < (best[0], -best[1]):
                    best = result
                if best == (0, len(candidate)):
                    return best
        return best

    return visit(0, 0, False)


def _name_score(query, name):
    words = tuple(_normalize_name(name).split())
    if query == words:
        return 5000
    match = _match_tokens(query, words, typo=True)
    if match is None:
        return None
    cost, coverage = match
    if cost == 0:
        return 4000 if coverage == len(words) else 3500
    return (3000 if coverage == len(words) else 2500) - cost


def _literal_score(query, text, base):
    words = _text_tokens(text)
    match = _match_tokens(query, words, typo=False)
    if match is None:
        return None
    cost, coverage = match
    return base + (20 if query == words else 10 if cost == 0 else 0)


def _search_score(query, record, literal_score):
    # Name scores always outrank departments, which always outrank tags.
    score = _name_score(query, record["name"])
    if score is not None:
        return score
    score = literal_score(query, record["department"], 1000)
    if score is not None:
        return score

    tags = record["tags"]
    if isinstance(tags, str):
        tags = [tags]
    if isinstance(tags, (list, tuple)):
        scores = (literal_score(query, tag, 800) for tag in tags if isinstance(tag, str))
        return max((value for value in scores if value is not None), default=None)
    return None


@dataclass
class SplinkSearchResult:
    """Legacy response type; scores are search ranks, never probabilities."""
    teachers: list[Teacher]
    total_fetched: int
    has_more: bool


def _ranked_ids(query: str, *, ordering=None) -> list:
    cleaned = (query or "").strip()
    if not cleaned or len(cleaned) > _MAX_QUERY_CHARACTERS:
        return []
    tokens = tuple(_normalize_name(cleaned).split())
    if not tokens or len(tokens) > _MAX_QUERY_TOKENS:
        return []

    # Cache repeated departments and tags only for the duration of this request.
    literal_score = lru_cache(maxsize=1024)(_literal_score)
    ranked = []
    for record in Teacher.objects.values("id", "name", "department", "tags"):
        score = _search_score(tokens, record, literal_score)
        if score is not None:
            ranked.append((record["id"], score, record["name"]))

    if not ordering:
        ranked.sort(key=lambda row: (-row[1], _normalize_name(row[2]), row[0]))
    return ranked


def _raw_splink_query(query: str, top_k: int, *, ordering=None) -> list[tuple[Teacher, float]]:
    """Compatibility for offline callers requiring both teachers and ranks."""
    ranked = _ranked_ids(query, ordering=ordering)
    return _page(ranked, 0, top_k, ordering)


def _page(ranked, start, end, ordering):
    if start >= len(ranked) or end <= start:
        return []
    if ordering:
        scores = {pk: score for pk, score, _ in ranked}
        matches = Teacher.objects.filter(pk__in=scores).order_by(*ordering, "id")[start:min(end, len(ranked))]
        return [(teacher, float(scores[teacher.pk])) for teacher in matches]

    selected = ranked[start:end]
    teachers = Teacher.objects.in_bulk([pk for pk, _, _ in selected])
    return [(teachers[pk], float(score)) for pk, score, _ in selected if pk in teachers]


def search_teachers_with_splink(query: str, page: int = 1, page_size: int = 20, *, ordering=None) -> SplinkSearchResult:
    """Retain pagination and its conservative top-k count contract."""
    page = max(page, 1)
    page_size = max(page_size, 1)
    ranked = _ranked_ids(query, ordering=ordering)
    start = (page - 1) * page_size
    end = start + page_size
    return SplinkSearchResult(
        teachers=[teacher for teacher, _ in _page(ranked, start, end, ordering)],
        total_fetched=min(len(ranked), end + 1),
        has_more=len(ranked) > end,
    )
