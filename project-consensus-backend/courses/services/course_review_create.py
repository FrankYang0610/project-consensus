from __future__ import annotations

from django.db import transaction, IntegrityError
from psycopg.errors import UniqueViolation
from django.contrib.auth import get_user_model

from accounts.services import increment_course_reviews_count

from ..models import CourseReview, Course
from ..security.html import sanitize_course_review_html
from .course_exceptions import AlreadyReviewedError
from .course_aggregates import recompute_course_aggregates_after_review_change

User = get_user_model()


def create_course_review(user: User, course: Course, payload: dict) -> CourseReview:
    """Create a new course review with business logic.
    
    Args:
        user: The user creating the review
        course: The course being reviewed
        payload: Review data (content, rating, attributes, etc.)
        
    Returns:
        The created review instance
        
    Raises:
        AlreadyReviewedError: If user has already reviewed this course
    """
    # Sanitize content
    if "content" in payload:
        payload["content"] = sanitize_course_review_html(payload["content"])
    
    try:
        with transaction.atomic():
            # Both review endpoints can have read the URL before a catalog update committed.
            course = Course.objects.select_for_update(no_key=True).get(pk=Course.canonical_id(course.pk))
            if CourseReview.objects.filter(author=user, course=course).exists():
                raise AlreadyReviewedError("You have already reviewed this course.")
            instance = CourseReview.objects.create(
                author=user,
                course=course,
                **payload
            )
            increment_course_reviews_count(user_id=user.pk)
            recompute_course_aggregates_after_review_change(course=course)
            return instance
    except IntegrityError as e:
        if isinstance(e.__cause__, UniqueViolation) and e.__cause__.diag.constraint_name == "unique_course_review_per_user":
            raise AlreadyReviewedError("You have already reviewed this course.") from e
        raise


