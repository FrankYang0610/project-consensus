"""
Search utility functions.
"""

import re
from .exceptions import (
    SearchQueryEmptyError,
    SearchQueryTooLongError,
    SearchQueryMaliciousError,
)

# Search query validation
MAX_QUERY_LENGTH = 500       # Maximum characters in search query


def build_search_result(result_type: str, obj_id: str, title: str, snippet: str, url: str, metadata: dict) -> dict:
    """Helper function to build consistent search result objects."""
    return {
        'type': result_type,
        'id': str(obj_id),
        'title': title,
        'snippet': snippet,
        'url': url,
        'metadata': metadata
    }


def truncate_content(content: str, max_length: int = 200) -> str:
    """Helper function to truncate content with ellipsis."""
    if len(content) <= max_length:
        return content
    return content[:max_length] + '...'


def validate_and_sanitize_search_query(query: str) -> str:
    """Validate plain search text before using it in parameterized ORM queries."""
    if len(query) > MAX_QUERY_LENGTH:
        raise SearchQueryTooLongError(f"Search query too long (max {MAX_QUERY_LENGTH} characters)")
    normalized = " ".join(query.split())
    if not normalized:
        raise SearchQueryEmptyError("Search query cannot be empty")
    if re.search(r"[<>\x00-\x1f\x7f]", normalized):
        raise SearchQueryMaliciousError("Search query must be plain text")
    return normalized
