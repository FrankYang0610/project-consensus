"""Public counts shared by profile pages and global search."""
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce

from courses.models import CourseReview
from forum.models import ForumPost, ForumPostComment

from .privacy_service import visible_comments, visible_posts, visible_reviews


def public_activity_counts(author_field: str, *, include_comments: bool = True) -> dict:
    """Public counters must use the same visibility rules as the public activity lists."""
    def count(queryset):
        grouped = (
            queryset.filter(author_id=OuterRef(author_field), is_anonymous=False)
            .order_by().values("author_id").annotate(total=Count("pk")).values("total")
        )
        return Coalesce(Subquery(grouped), 0)

    counts = {
        "public_posts": count(ForumPost.objects.filter(visible_posts())),
        "public_reviews": count(CourseReview.objects.filter(visible_reviews())),
    }
    if include_comments:
        counts["public_comments"] = count(ForumPostComment.objects.filter(
            visible_comments(), visible_posts(prefix="post__"), is_deleted=False,
        ))
    return counts
