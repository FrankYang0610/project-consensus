from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404

from ..models import CourseReview, CourseReviewReply
from .course_aggregates import recompute_review_replies_count

User = get_user_model()


@transaction.atomic
def delete_course_review_reply(user: User, reply: CourseReviewReply) -> None:
    """Lock in the same review -> reply order as creation."""
    if reply.author_id != user.pk:
        raise PermissionError("You can only delete your own replies")
    review = get_object_or_404(CourseReview.objects.select_for_update(no_key=True), pk=reply.review_id)
    changed = review.replies.filter(pk=reply.pk, author=user, is_deleted=False).update(is_deleted=True, content="")
    if changed:
        recompute_review_replies_count(review=review)
