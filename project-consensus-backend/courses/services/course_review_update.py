from __future__ import annotations

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model

from ..models import CourseReview
from ..security.html import sanitize_course_review_html
from ..validators import RATING_FIELDS
from .course_exceptions import InvalidOperationError
from .course_aggregates import (
    recompute_course_aggregates_after_review_change,
)
from .course_image_cleanup import (
    cleanup_removed_images_for_review,
)

User = get_user_model()


def mark_review_edited_if_fields_changed(*, review: CourseReview, incoming_keys: set[str]) -> None:
    """Mark review as edited when editable fields are changed.

    Editable fields include textual content, anonymity, onlyText flag, rating,
    attribute fields, and term fields.
    """
    editable_fields = {
        "content",
        "is_anonymous",
        "only_text",
        "overall_rating",
        "attr_difficulty",
        "attr_workload",
        "attr_grading",
        "attr_gain",
        "term_year",
        "term_semester",
    }
    if incoming_keys & editable_fields:
        # Set on the instance so a subsequent save() persists it without
        # being overwritten by instance state.
        review.is_edited = True


def update_course_review(user: User, review: CourseReview, payload: dict) -> CourseReview:
    if review.author_id != user.pk:
        raise PermissionError("You can only update your own reviews")
    if "content" in payload:
        payload["content"] = sanitize_course_review_html(payload["content"])

    with transaction.atomic():
        validated_mode = review.only_text
        review = get_object_or_404(CourseReview.objects.select_for_update(no_key=True), pk=review.pk, author=user)
        if review.only_text != validated_mode:
            raise InvalidOperationError("Rating mode changed. Reload the review before editing.")

        before_html = review.content
        changed = {name for name, value in payload.items() if getattr(review, name) != value}
        if changed:
            for key in changed:
                setattr(review, key, payload[key])
            mark_review_edited_if_fields_changed(review=review, incoming_keys=changed)
            review.save(update_fields=changed | {"is_edited", "updated_at"})
        if "content" in changed:
            cleanup_removed_images_for_review(before_html=before_html, review_after_update=review)
        if changed & (RATING_FIELDS | {"overall_rating", "only_text"}):
            recompute_course_aggregates_after_review_change(course=review.course)

    return review
