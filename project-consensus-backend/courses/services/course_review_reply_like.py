from __future__ import annotations

from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.services.privacy_service import visible_reviews

from .course_notification import emit_notification_for_reply_like

from ..models import (
    CourseReviewReply,
    CourseReviewReplyLike,
)



@transaction.atomic
def toggle_course_review_reply_like(*, user, reply: CourseReviewReply) -> bool:
    """Serialize toggles on the reply so the count and the user's like always agree."""
    reply = get_object_or_404(
        CourseReviewReply.objects.select_for_update(of=("self",), no_key=True).filter(
            visible_reviews(user, "review__"), is_deleted=False,
        ),
        pk=reply.pk,
    )
    like, created = CourseReviewReplyLike.objects.get_or_create(reply=reply, user=user)
    if created:
        reply.increment_like()
        emit_notification_for_reply_like(reply=reply, user=user, like=like)
    else:
        like.delete()
        reply.decrement_like()
    return created
