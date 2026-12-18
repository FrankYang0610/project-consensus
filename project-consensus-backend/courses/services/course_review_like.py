from __future__ import annotations

from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.services.privacy_service import visible_reviews

from .course_notification import emit_notification_for_review_like

from ..models import (
    CourseReview,
    CourseReviewLike,
)



@transaction.atomic
def toggle_course_review_like(*, user, review: CourseReview) -> bool:
    """Serialize toggles on the review so the count and the user's like always agree."""
    review = get_object_or_404(
        CourseReview.objects.select_for_update(of=("self",), no_key=True).filter(
            visible_reviews(user),
        ),
        pk=review.pk,
    )
    like, created = CourseReviewLike.objects.get_or_create(review=review, user=user)
    if created:
        review.increment_like()
        emit_notification_for_review_like(review=review, user=user, like=like)
    else:
        like.delete()
        review.decrement_like()
    return created
