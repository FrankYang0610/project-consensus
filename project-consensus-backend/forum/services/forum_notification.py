from __future__ import annotations

from notifications.models import Notification
from notifications.events import DomainEvent, emit

from ..models import ForumPostComment

def emit_notifications_for_new_comment(*, comment: ForumPostComment, actor) -> None:
    parent = comment.reply_to
    recipient = parent.author_id if parent else comment.post.author_id
    if recipient == actor.pk:
        return

    emit(DomainEvent(
        type=(Notification.Type.FORUM_POST_COMMENT_REPLIED if parent else Notification.Type.FORUM_POST_COMMENTED),
        recipient_id=recipient,
        actor_id=actor.pk,
        target_app="forum",
        target_model="ForumPostComment",
        target_id=str(comment.pk),
        route=f"/post/{comment.post_id}#comment-{comment.pk}",
        metadata={
            "forumPostId": str(comment.post_id),
            "forumPostCommentId": str(comment.pk),
            "forumPostTitle": comment.post.title,
        },
        actor_is_anonymous=comment.is_anonymous,
        content_preview=comment.content,
        referenced_content_preview=parent.content if parent else comment.post.title,
        created_at=comment.created_at,
    ))


def emit_notification_for_post_like(*, post, user) -> None:
    """Emit notification for a forum post like."""
    if user.pk != post.author_id:
        emit(
            DomainEvent(
                type=Notification.Type.FORUM_POST_LIKED,
                recipient_id=post.author_id,
                actor_id=user.pk,
                target_app="forum",
                target_model="ForumPost",
                target_id=str(post.pk),
                route=f"/post/{post.pk}",
                metadata={
                    "forumPostId": str(post.pk),
                    "forumPostTitle": post.title,
                },
                referenced_content_preview=post.title,
            )
        )


def emit_notification_for_comment_like(*, comment, user) -> None:
    """Emit notification for a forum comment like."""
    if user.pk != comment.author_id:
        emit(
            DomainEvent(
                type=Notification.Type.FORUM_POST_COMMENT_LIKED,
                recipient_id=comment.author_id,
                actor_id=user.pk,
                target_app="forum",
                target_model="ForumPostComment",
                target_id=str(comment.pk),
                route=f"/post/{comment.post_id}#comment-{comment.pk}",
                metadata={
                    "forumPostId": str(comment.post_id),
                    "forumPostCommentId": str(comment.pk),
                    "forumPostTitle": comment.post.title,
                },
                referenced_content_preview=(comment.content if comment and comment.content else comment.post.title),
            )
        )
