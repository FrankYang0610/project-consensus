from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.services.privacy_service import visible_reviews
from ..models import CourseReview, CourseReviewReply
from ..security.html import sanitize_course_text_html
from .course_aggregates import recompute_review_replies_count
from .course_exceptions import ReplyNotFoundError, ReviewNotFoundError
from .course_notification import emit_notifications_for_new_reply

User = get_user_model()


@transaction.atomic
def create_course_review_reply(user: User, review_id: UUID, payload: dict) -> CourseReviewReply:
    """Check the visible thread and create the reply under the same parent lock."""
    reviews = CourseReview.objects.filter(visible_reviews(user)).select_related("course")
    try:
        review = reviews.select_for_update(of=("self",), no_key=True).get(pk=review_id)
    except CourseReview.DoesNotExist:
        raise ReviewNotFoundError("Invalid review.") from None

    parent = None
    target = payload.get("reply_to_id")
    if target is not None:
        try:
            parent = review.replies.select_for_update(no_key=True).get(pk=target, is_deleted=False)
        except CourseReviewReply.DoesNotExist:
            raise ReplyNotFoundError("Invalid reply target for this review.") from None

    reply = CourseReviewReply.objects.create(
        author=user, review=review, reply_to=parent, is_anonymous=payload.get("is_anonymous", False),
        content=sanitize_course_text_html(payload["content"]),
    )
    recompute_review_replies_count(review=review)
    emit_notifications_for_new_reply(reply=reply, actor=user)
    return reply
