from __future__ import annotations

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Greatest
from django.utils.crypto import get_random_string

from accounts.models import Profile


def legacy_display_name():
    """Users created outside registration have no profile. Never expose their login."""
    return "Member-" + get_random_string(8)


@transaction.atomic
def _change_count(user_id: int, field_name: str, delta: int) -> None:
    value = F(field_name) + delta
    changes = {field_name: Greatest(value, 0) if delta < 0 else value}
    profiles = Profile.objects.filter(user_id=user_id)
    if not profiles.update(**changes):
        Profile.objects.get_or_create(user_id=user_id, defaults={"nickname": legacy_display_name})
        profiles.update(**changes)


def increment_forum_posts_count(*, user_id: int, delta: int = 1) -> None:
    """Increment forum posts count for a user."""
    _change_count(user_id, "forum_posts_count", delta)


def decrement_forum_posts_count(*, user_id: int, delta: int = 1) -> None:
    """Decrement forum posts count for a user."""
    _change_count(user_id, "forum_posts_count", -delta)


def increment_forum_post_comments_count(*, user_id: int, delta: int = 1) -> None:
    """Increment forum post comments count for a user."""
    _change_count(user_id, "forum_post_comments_count", delta)


def decrement_forum_post_comments_count(*, user_id: int, delta: int = 1) -> None:
    """Decrement forum post comments count for a user."""
    _change_count(user_id, "forum_post_comments_count", -delta)


def increment_course_reviews_count(*, user_id: int, delta: int = 1) -> None:
    """Increment course reviews count for a user."""
    _change_count(user_id, "course_reviews_count", delta)


def decrement_course_reviews_count(*, user_id: int, delta: int = 1) -> None:
    """Decrement course reviews count for a user."""
    _change_count(user_id, "course_reviews_count", -delta)


