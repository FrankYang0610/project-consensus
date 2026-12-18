"""Resolve notification visibility once per page, including pre-anonymity records."""
from uuid import UUID

from accounts.presentation import public_author
from accounts.services.privacy_service import visible_comments, visible_posts, visible_reviews
from core.rich_text import plain_text
from courses.models import CourseReview, CourseReviewReply
from forum.models import ForumPost, ForumPostComment

from .models import Notification

Kind = Notification.Type
COMMENTS = {Kind.FORUM_POST_COMMENTED, Kind.FORUM_POST_COMMENT_REPLIED}
REPLIES = {Kind.COURSE_REVIEW_REPLIED, Kind.COURSE_REVIEW_REPLY_REPLIED}


TARGET_KEYS = {
    Kind.FORUM_POST_LIKED: "forumPostId",
    Kind.FORUM_POST_COMMENT_LIKED: "forumPostCommentId",
    Kind.COURSE_REVIEW_LIKED: "courseReviewId",
    Kind.COURSE_REVIEW_REPLY_LIKED: "courseReviewReplyId",
    **dict.fromkeys(COMMENTS, "forumPostCommentId"),
    **dict.fromkeys(REPLIES, "courseReviewReplyId"),
}


def _target(notification):
    key = TARGET_KEYS[notification.type]
    # Historical target_id was a generic string, not a foreign key.
    try:
        return key, UUID(str(notification.metadata.get(key) or notification.target_id))
    except ValueError:
        return key, None


def present_notifications(items, viewer):
    targets = [_target(n) for n in items]
    sources = {
        "forumPostId": ForumPost.objects.filter(visible_posts(viewer)),
        "forumPostCommentId": ForumPostComment.objects.filter(
            visible_comments(viewer), visible_posts(viewer, "post__"), is_deleted=False,
        ),
        "courseReviewId": CourseReview.objects.filter(visible_reviews(viewer)),
        "courseReviewReplyId": CourseReviewReply.objects.filter(
            visible_reviews(viewer, "review__"), is_deleted=False,
        ),
    }
    byline = {}
    for key, queryset in sources.items():
        ids = [pk for kind, pk in targets if kind == key and pk]
        for pk, anonymous in queryset.filter(pk__in=ids).values_list("pk", "is_anonymous"):
            byline[key, pk] = anonymous

    return [
        _serialize(n, visible=target in byline, anonymous_source=byline.get(target))
        for n, target in zip(items, targets, strict=True)
    ]


def _serialize(n, *, visible, anonymous_source):
    # A like's actor is the voter, not the (possibly anonymous) content author.
    anonymous = n.actor_is_anonymous or (n.type in COMMENTS | REPLIES and anonymous_source)
    actor = None
    if n.actor_id and visible:
        actor = ({"id": "anonymous", "name": "Anonymous", "avatar": None}
                 if anonymous else public_author(n.actor))
    meta = n.metadata if visible else {}
    return {
        "id": n.id,
        "type": n.type,
        "isRead": n.is_read,
        "createdAt": n.created_at.isoformat(),
        "actor": actor,
        "forumPostId": meta.get("forumPostId"),
        "forumPostCommentId": meta.get("forumPostCommentId"),
        "courseReviewId": meta.get("courseReviewId"),
        "courseReviewReplyId": meta.get("courseReviewReplyId"),
        "courseId": meta.get("courseId"),
        "forumPostTitle": meta.get("forumPostTitle"),
        "courseTitle": meta.get("courseTitle"),
        "contentPreview": plain_text(n.content_preview)[:200] if visible else "",
        "referencedContentPreview": plain_text(n.referenced_content_preview)[:200] if visible else "",
    }
