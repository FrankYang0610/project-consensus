from __future__ import annotations

from typing import Any

from ..models import Course
from .course_get_teachers import teacher_summaries


def get_other_teacher_courses_for_course(course: Course) -> list[dict[str, Any]]:
    """
    Compute "other teacher courses" for a given course.

    - Same ``subject_code`` as the given course
    - Different ``course_id``
    - Ranked by score, review count and recency, then course UUID for ties
    - Prefetches ``teachers`` to avoid N+1 queries
    - For each related course, chooses a teacher who is not already
      teaching the current course when possible.
    """
    # Use the already-prefetched teachers on the current course when available
    # to avoid an extra database hit. If not prefetched, this will be a single
    # additional query, not an N+1.
    current_teacher_ids = {t.id for t in course.teachers.all()}

    others_qs = (
        Course.objects.filter(subject_code=course.subject_code)
        .exclude(course_id=course.course_id)
        .only(
            "course_id", "rating_score", "rating_reviews_count",
            "attr_difficulty", "attr_workload", "attr_grading", "attr_gain",
        )
        .order_by("-rating_score", "-rating_reviews_count", "-last_updated", "course_id")
        .prefetch_related(teacher_summaries())
    )

    other_teacher_courses: list[dict[str, Any]] = []

    for c in others_qs:
        teachers = list(c.teachers.all())
        co_teachers: list[dict[str, Any]] = []
        if teachers:
            chosen = next((t for t in teachers if t.id not in current_teacher_ids), teachers[0])
            teacher_name = chosen.name
            teacher_avatar = chosen.avatar_url or None

            co_teachers = [{"id": str(t.id), "name": t.name} for t in teachers if t.id != chosen.id]
        else:
            teacher_name = ""
            teacher_avatar = None

        other_teacher_courses.append(
            {
                "courseId": str(c.course_id),
                "teacherName": teacher_name,
                "teacherAvatarUrl": teacher_avatar,
                "coTeachers": co_teachers,
                "rating": {
                    "score": c.rating_score,
                    "reviewsCount": c.rating_reviews_count,
                },
                "attributes": {
                    "difficulty": c.attr_difficulty or None,
                    "workload": c.attr_workload or None,
                    "grading": c.attr_grading or None,
                    "gain": c.attr_gain or None,
                },
            }
        )

    return other_teacher_courses

