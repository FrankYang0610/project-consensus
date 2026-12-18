from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.services import decrement_course_reviews_count

from ..models import CourseReview
from .course_aggregates import recompute_course_aggregates_after_review_change
from .course_image_cleanup import delete_review_images

User = get_user_model()


def delete_course_review(user: User, review: CourseReview) -> None:
    """Delete a course review with business logic.
    
    Args:
        user: The user deleting the review
        review: The review to delete
        
    Raises:
        PermissionError: If user is not the author
    """
    # Check permissions
    if review.author_id != user.pk:
        raise PermissionError("You can only delete your own reviews")

    with transaction.atomic():
        review = get_object_or_404(CourseReview.objects.select_for_update(), pk=review.pk, author=user)
        course = review.course
        delete_review_images(review=review)
        review.delete()
        decrement_course_reviews_count(user_id=user.pk)
        course.increment_deleted_reviews_count()
        recompute_course_aggregates_after_review_change(course=course)
