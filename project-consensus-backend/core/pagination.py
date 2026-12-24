from __future__ import annotations

from rest_framework.pagination import PageNumberPagination


class BasePageNumberPagination(PageNumberPagination):
    """
    Base pagination class for all apps.
    """
    page_size_query_param = "page_size"
    max_page_size = 100
