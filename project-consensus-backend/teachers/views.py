from __future__ import annotations

from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.filters import SearchFilter, OrderingFilter
from core.ordering import StableOrderingFilter

from django.db.models import Prefetch, Q

from .models import Teacher
from .pagination import TeacherPagination
from .serializers import TeacherSerializer, TeacherCourseRefSerializer
from .services.teachers_splink_search import search_teachers_with_splink
from .services.teachers_build_search_response import build_teachers_splink_response
from .services import get_teacher_stats


class DirectorySearchThrottle(UserRateThrottle):
    scope = "directory_search"


class TeacherViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only endpoints for teachers.

    Endpoints:
    - GET /api/teachers/            (list, search via ?q=, paginated)
    - GET /api/teachers/{id}/       (detail)
    - GET /api/teachers/{id}/courses/  (courses taught by this teacher)
    """

    queryset = Teacher.objects.with_roster_source().order_by("name")
    serializer_class = TeacherSerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = TeacherPagination

    filter_backends = [SearchFilter, StableOrderingFilter]
    search_fields = ["name", "department"]
    ordering_fields = ["name", "department", "updated_at", "rating_overall", "rating_reviews_count"]

    def get_queryset(self):  # type: ignore[override]
        qs = super().get_queryset()
        q = self.request.query_params.get("q")
        if q:
            # Basic search across name and department; JSON fields vary by DB so keep simple
            qs = qs.filter(Q(name__icontains=q) | Q(department__icontains=q))
        return qs

    @action(detail=False, methods=["get"], url_path="search-splink", throttle_classes=[DirectorySearchThrottle])
    def search_splink(self, request):
        """
        Directory search using bounded name-token and literal keyword rules.
        The search-splink URL is retained for existing clients.

        Query params:
        - q: search text (required)
        - page: page number (optional; defaults to 1)
        - page_size: page size (optional; defaults to TeacherPagination.page_size)
        - ordering: supported directory fields; omitted uses relevance

        Results are search candidates, not teacher identity resolutions.
        """
        q = request.query_params.get("q", "").strip()
        if not q:
            return Response({"detail": "Missing query parameter 'q'"}, status=status.HTTP_400_BAD_REQUEST)

        # Resolve pagination params with DRF's paginator helpers
        paginator = self.pagination_class()

        # Page number: coerce to int and clamp to >= 1
        try:
            page = int(request.query_params.get("page", 1))
        except (TypeError, ValueError):
            page = 1
        page = max(page, 1)

        # Page size: let paginator enforce bounds (page_size_query_param, max_page_size)
        page_size = paginator.get_page_size(request)
        if not page_size:
            page_size = paginator.page_size

        ordering = OrderingFilter().get_ordering(request, Teacher.objects.all(), self)
        search_result = search_teachers_with_splink(q, page=page, page_size=page_size, ordering=ordering)

        response_data = build_teachers_splink_response(
            request=request,
            teachers=search_result.teachers,
            query=q,
            page=page,
            page_size=page_size,
            has_more=search_result.has_more,
            total_fetched=search_result.total_fetched,
            ordering=ordering,
        )

        return Response(response_data)

    @action(detail=True, methods=["get"], url_path="courses")
    def courses(self, request, pk=None):
        """
        Return lightweight course refs taught by the teacher via reverse relation.
        Uses the `teacher.courses` to fetch all courses associated with this teacher.

        Returns the current term (term_year/term_semester), historical terms list, 
        and co-teachers (other teachers of the same course).
        """
        teacher = self.get_object()  # automatically handle pk lookup and 404
        co_teachers = Prefetch("teachers", queryset=Teacher.objects.only("id", "name").order_by("pk"))
        qs = teacher.courses.order_by("subject_code", "pk").prefetch_related(co_teachers).only(
            "course_id",
            "subject_code",
            "title",
            "term_year",
            "term_semester",
            "terms",
        )
        serializer = TeacherCourseRefSerializer(qs, many=True, context={"current_teacher_id": teacher.id})
        return Response(serializer.data)

    @action(detail=False, methods=["GET"], url_path="stats")
    def stats(self, request):
        return Response(get_teacher_stats(), status=status.HTTP_200_OK)
