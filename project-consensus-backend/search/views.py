"""
Search views for the global search functionality.

This module provides HTTP endpoints for global search.
Business logic is delegated to the service layer.
"""

from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle, AnonRateThrottle

from .services import SEARCH_TYPES, perform_global_search
from .exceptions import (
    SearchValidationError,
    SearchQueryEmptyError,
    SearchQueryTooLongError,
    SearchQueryMaliciousError,
)

# Result limits
MAX_PAGE_SIZE = 100          # Maximum results per page
DEFAULT_PAGE_SIZE = 20       # Default results per page


class SearchRateThrottle(UserRateThrottle):
    """Custom throttle for search endpoint to prevent abuse."""
    scope = 'search'
    rate = '100/hour'  # Allow 100 searches per hour per user


class SearchAnonThrottle(AnonRateThrottle):
    """Custom throttle for anonymous search requests."""
    scope = 'search_anon'
    rate = '50/hour'  # Allow 50 searches per hour for anonymous users


def _positive(value, default):
    try:
        return max(1, int(value))
    except ValueError:
        return default


@api_view(["GET"])
@throttle_classes([SearchRateThrottle, SearchAnonThrottle])
def search(request):
    params = request.query_params
    query = params.get("q", "").strip()
    empty = {"results": [], "total": 0, "page": 1, "page_size": DEFAULT_PAGE_SIZE}
    if not query:
        return Response(empty)

    types = params.get("types", "")
    selected = {item.strip() for item in types.split(",")} if types else set(SEARCH_TYPES)
    page = _positive(params.get("page", "1"), 1)
    page_size = min(_positive(params.get("page_size", "20"), DEFAULT_PAGE_SIZE), MAX_PAGE_SIZE)
    try:
        return Response(perform_global_search(query, selected, page, page_size))
    except SearchValidationError as exc:
        messages = {
            SearchQueryEmptyError: "Invalid search query",
            SearchQueryTooLongError: "Search query too long",
            SearchQueryMaliciousError: "Search query contains potentially malicious content",
        }
        return Response(
            {**empty, "error": messages[type(exc)], "details": str(exc)},
            status=status.HTTP_400_BAD_REQUEST,
        )
