from notifications.events import DomainEvent, emit
from notifications.models import Notification

from ..models import CourseReview, CourseReviewReply


def _metadata(review: CourseReview, reply: CourseReviewReply | None = None) -> dict:
    data = {
        "courseId": str(review.course_id),
        "courseReviewId": str(review.pk),
        "courseTitle": f"{review.course.subject_code} {review.course.title}",
    }
    if reply:
        data["courseReviewReplyId"] = str(reply.pk)
    return data


def emit_notifications_for_new_reply(*, reply: CourseReviewReply, actor) -> None:
    review = reply.review
    parent = reply.reply_to or review
    if parent.author_id == actor.pk:
        return
    kind = Notification.Type
    emit(DomainEvent(
        type=kind.COURSE_REVIEW_REPLY_REPLIED if reply.reply_to_id else kind.COURSE_REVIEW_REPLIED,
        recipient_id=parent.author_id,
        actor_id=actor.pk,
        actor_is_anonymous=reply.is_anonymous,
        target_app="courses",
        target_model="CourseReviewReply",
        target_id=str(reply.pk),
        route=f"/courses/{review.course_id}#reply-{reply.pk}",
        metadata=_metadata(review, reply),
        content_preview=reply.content,
        referenced_content_preview=parent.content,
        created_at=reply.created_at,
    ))


def emit_notification_for_review_like(*, review: CourseReview, user, like) -> None:
    if user.pk == review.author_id:
        return
    meta = _metadata(review)
    emit(DomainEvent(
        type=Notification.Type.COURSE_REVIEW_LIKED,
        recipient_id=review.author_id,
        actor_id=user.pk,
        target_app="courses",
        target_model="CourseReview",
        target_id=str(review.pk),
        route=f"/courses/{review.course_id}#review-{review.pk}",
        metadata=meta,
        referenced_content_preview=meta["courseTitle"],
        created_at=like.created_at,
    ))


def emit_notification_for_reply_like(*, reply: CourseReviewReply, user, like) -> None:
    if user.pk == reply.author_id:
        return
    emit(DomainEvent(
        type=Notification.Type.COURSE_REVIEW_REPLY_LIKED,
        recipient_id=reply.author_id,
        actor_id=user.pk,
        target_app="courses",
        target_model="CourseReviewReply",
        target_id=str(reply.pk),
        route=f"/courses/{reply.review.course_id}#reply-{reply.pk}",
        metadata=_metadata(reply.review, reply),
        referenced_content_preview=reply.content,
        created_at=like.created_at,
    ))
