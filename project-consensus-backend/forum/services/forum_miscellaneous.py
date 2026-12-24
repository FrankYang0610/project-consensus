"""Forum content mutations. Storage cleanup runs only after the database commits."""
from collections import Counter

from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.services import decrement_forum_posts_count, decrement_forum_post_comments_count
from core.utils import cleanup_removed_images
from ..models import ForumPost, ForumPostComment


@transaction.atomic
def delete_post_and_cleanup_images(*, post: ForumPost) -> None:
    post = get_object_or_404(ForumPost.objects.select_for_update(), pk=post.pk, author_id=post.author_id)
    comments = post.comments.select_for_update().order_by("pk").values_list("author_id", "content", "is_deleted")
    cleanup_removed_images(post.content, "", owner_user_id=post.author_id)
    counts = Counter()
    for author_id, html, deleted in comments.iterator():
        if not deleted:
            counts[author_id] += 1
            if "<img" in html:
                cleanup_removed_images(html, "", owner_user_id=author_id)

    post.delete()
    # Always visit profiles in the same order, including the post author.
    for author_id in sorted(set(counts) | {post.author_id}):
        if author_id == post.author_id:
            decrement_forum_posts_count(user_id=author_id)
        if counts[author_id]:
            decrement_forum_post_comments_count(user_id=author_id, delta=counts[author_id])


def cleanup_removed_images_for_post(*, before_html: str, post_after_update: ForumPost) -> None:
    cleanup_removed_images(before_html, post_after_update.content, owner_user_id=post_after_update.author_id)


@transaction.atomic
def soft_delete_comment_and_cleanup_images(*, comment: ForumPostComment) -> None:
    changed = ForumPostComment.objects.filter(pk=comment.pk, is_deleted=False).update(is_deleted=True, content="")
    if changed:
        decrement_forum_post_comments_count(user_id=comment.author_id)
        cleanup_removed_images(comment.content, "", owner_user_id=comment.author_id)


def mark_post_edited_if_fields_changed(*, post: ForumPost, incoming_keys: set[str]) -> None:
    if incoming_keys & {"title", "content", "tags", "is_anonymous"}:
        post.is_edited = True
