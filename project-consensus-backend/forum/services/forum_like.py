from __future__ import annotations

from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.services.privacy_service import visible_comments, visible_posts

from .forum_notification import emit_notification_for_post_like, emit_notification_for_comment_like

from ..models import ForumPostCommentLike, ForumPost, ForumPostComment, ForumPostLike


@transaction.atomic
def toggle_forum_post_like(*, user, post: ForumPost) -> bool:
    """Serialize toggles on the post so the count and the user's like always agree."""
    post = get_object_or_404(
        ForumPost.objects.select_for_update(of=("self",), no_key=True).filter(
            visible_posts(user),
        ),
        pk=post.pk,
    )
    like, created = ForumPostLike.objects.get_or_create(post=post, user=user)
    if created:
        post.increment_like()
        emit_notification_for_post_like(post=post, user=user)
    else:
        like.delete()
        post.decrement_like()
    return created


@transaction.atomic
def toggle_forum_comment_like(*, user, comment: ForumPostComment) -> bool:
    """Serialize toggles on the comment so the count and the user's like always agree."""
    comment = get_object_or_404(
        ForumPostComment.objects.select_for_update(of=("self",), no_key=True).filter(
            visible_comments(user), visible_posts(user, "post__"), is_deleted=False,
        ),
        pk=comment.pk,
    )
    like, created = ForumPostCommentLike.objects.get_or_create(comment=comment, user=user)
    if created:
        comment.increment_like()
        emit_notification_for_comment_like(comment=comment, user=user)
    else:
        like.delete()
        comment.decrement_like()
    return created
