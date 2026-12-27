from __future__ import annotations

from django.db.models import Q, QuerySet
from rest_framework import serializers

from courses.models import Course
from .course_queries import NUMBERED_LEVELS


class CourseFilter:
    """Encapsulate parsing/validation of course list query params and apply to queryset."""

    def __init__(self, params):
        self.params = params

    def _collect_multi(self, key: str) -> list[str]:
        values = list(self.params.getlist(key))
        flat: list[str] = []
        for v in values:
            if v is None:
                continue
            s = str(v).strip()
            if not s:
                continue
            if "," in s:
                flat.extend([x.strip() for x in s.split(",") if x.strip()])
            else:
                flat.append(s)
        return flat

    def apply(self, qs: QuerySet) -> QuerySet:
        # Basic filters aligned with frontend CourseFilterBar
        subject_code = self.params.get("subjectCode")
        if subject_code:
            qs = qs.filter(subject_code=subject_code)

        teacher_id = self.params.get("teacherId")
        if teacher_id:
            qs = qs.filter(teachers__id=serializers.UUIDField().run_validation(teacher_id)).distinct()

        # selection_category support removed

        course_categories = self._collect_multi("courseCategory") or self._collect_multi("categories")
        if course_categories:
            qs = qs.filter(course_category__in=course_categories)

        teaching_types = self._collect_multi("teachingType")
        if teaching_types:
            qs = qs.filter(teaching_type__in=teaching_types)

        departments = self._collect_multi("departments")
        if departments:
            MAX_DEPARTMENTS = 20
            MAX_DEPT_LENGTH = 200
            departments = [
                d[:MAX_DEPT_LENGTH]
                for d in departments[:MAX_DEPARTMENTS]
                if d and len(d.strip()) > 0
            ]
            if departments:
                q = Q()
                for d in departments:
                    q |= Q(department__iexact=d)
                qs = qs.filter(q)

        levels = self._collect_multi("level") or self._collect_multi("levels")
        if levels:
            selected = {level.lstrip("0") for level in levels} & NUMBERED_LEVELS
            matching = Q(level__in=selected)
            if "Other" in levels:
                matching |= ~Q(level__in=NUMBERED_LEVELS) & ~Q(level="")
            if selected or "Other" in levels:
                qs = qs.filter(matching)

        return qs


class CourseReviewFilter:
    """Encapsulate parsing/validation of course review list query params.
    
    Supported params:
    - courseId: UUID of course
    - mine: truthy to filter current user's reviews
    - minRating|maxRating: numeric range filters
    - termYear, termSemester: term filters
    """

    def __init__(self, params, user=None):
        self.params = params
        self.user = user

    def _get(self, key: str):
        return self.params.get(key)

    def apply(self, qs: QuerySet) -> QuerySet:
        course_uuid = self._get("courseId")
        if course_uuid:
            pk = serializers.UUIDField().run_validation(course_uuid)
            qs = qs.filter(course_id=Course.canonical_id(pk))

        if serializers.BooleanField().run_validation(self.params.get("mine", False)):
            qs = qs.filter(author_id=getattr(self.user, "pk", None))

        for key, lookup in (("minRating", "overall_rating__gte"), ("maxRating", "overall_rating__lte")):
            value = self._get(key)
            if value is not None:
                qs = qs.filter(**{lookup: serializers.FloatField().run_validation(value)})

        term_year = self._get("termYear")
        if term_year:
            qs = qs.filter(term_year=serializers.IntegerField().run_validation(term_year))
        term_semester = self._get("termSemester")
        if term_semester:
            qs = qs.filter(term_semester=term_semester)

        return qs
