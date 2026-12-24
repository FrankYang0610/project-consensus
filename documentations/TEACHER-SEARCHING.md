# Teacher directory search

Use `GET /api/teachers/search-splink/?q=TEXT&page=1&page_size=20` for a
directory query. The URL is preserved for clients. The implementation ranks
normalized candidates in Python and fetches the requested page from Django.
See [search rules and ordering](../project-consensus-backend/teachers/SEARCH.md)
for the exact semantics.

The response contains `count`, `next`, `previous` and `results`. While a
next page exists, `count` is a lower bound. Follow the paging contract
instead of treating this value as the size of the full directory.

For browsing, use `GET /api/teachers/`. A failed search should retry the
same query and sort order. Search scores cannot authorize a teacher binding.
The [reviewed synchronization process](../project-consensus-backend/teachers/INCREMENTAL_SYNC.md)
uses separate evidence and identity checks.
