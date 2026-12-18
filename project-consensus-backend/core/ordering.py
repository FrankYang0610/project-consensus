from rest_framework.filters import OrderingFilter


class StableOrderingFilter(OrderingFilter):
    """Retain requested ordering with a primary key tie-breaker for stable pagination."""

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view) or queryset.query.order_by or queryset.model._meta.ordering
        ordering = list(ordering or [])
        primary_key = queryset.model._meta.pk.name
        if not any(field.lstrip("-") in ("pk", primary_key) for field in ordering):
            ordering.append(primary_key)
        return queryset.order_by(*ordering)
