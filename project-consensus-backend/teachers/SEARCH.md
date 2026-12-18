# Teacher directory search

The existing `GET /api/teachers/search-splink/` URL and paginated response remain
compatible. The historical Python callable/result names also remain. The
implementation now uses explicit directory-search rules instead of untrained
Splink record-linkage probabilities and a silent substring fallback.

- Normalize Unicode width, case, punctuation and common name titles.
- Require every query word to match the same name, department or individual tag.
- Name groups may change order. Up to three adjacent words may join on either
  side, covering `Xiao-lin`, `Xiao lin` and `Xiaolin`.
- Permit word prefixes of at least two characters. Latin single letters only
  match complete initials; Chinese surname substrings remain searchable.
- Names permit at most one insertion, deletion, substitution or adjacent
  transposition in a group of at least four characters. Departments and tags
  use literal/prefix matches, never spelling edits.
- Rank complete normalized names first, then exact token coverage, then
  prefix/edited names, departments and tags. Ties use normalized name and UUID,
  giving stable pagination. Scores are ranks, not identity confidence.
- Explicit `ordering` uses the same allowed fields as the teacher list:
  `name`, `department`, `updated_at`, `rating_overall`, `rating_reviews_count`.
  It sorts the complete candidate set before pagination and adds a UUID tie
  breaker. Pagination links preserve valid ordering. Omitted/invalid ordering
  retains relevance ranking.
- Empty/title-only/punctuation-only queries do no SQL. Query work is limited
  to 256 characters and 12 words; longer queries return no candidates. A field
  stops at 2048 matching states, so unusually complex candidates can be
  conservatively omitted. No pinyin or unsupported alias is inferred.

A query first reads IDs, names, departments and tags. Repeated department
and tag comparisons are cached within that request. A second query fetches
full instances only for the requested page when it has matches. No index,
persistent cache or identity binding is written. Measure performance before
using this scan on a substantially larger directory.

`count` keeps its existing conservative top-k contract: with another page it
is the current page upper bound plus one; otherwise it is the fetched total.
The frontend forwards sorting for both list and search. Search failures stay
on the same endpoint and reach the existing error/retry UI; there is no silent
fallback to a different candidate set.

These rules produce search candidates only. Migration identity resolution
continues to require its independent reviewed identifiers and guards.
