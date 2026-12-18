from __future__ import annotations

from functools import partial
from typing import Any, Mapping

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Profile
from accounts.services.user_stats_service import legacy_display_name
from accounts import error_codes
from rest_framework import serializers
from accounts.serializers import ProfileSerializer
from core.utils import delete_storage_object_by_url


User = get_user_model()


class NicknameRateLimitError(Exception):
    """Raised when a user attempts to change nickname before cooldown expires."""

    def __init__(self, days_remaining: int) -> None:
        self.days_remaining = days_remaining
        super().__init__(
            f"Nickname can only be updated once every {Profile.NICKNAME_COOLDOWN_DAYS} days. "
            f"Please wait {days_remaining} more day(s)."
        )


class ProfileService:
    """Encapsulate profile update business logic.

    Responsibilities:
    - Enforce nickname cooldown rule
    - Validate and persist profile fields via serializer
    - Clean up old avatar object in storage when avatar_url changes
    - Return a fresh user instance annotated with stats for response payloads
    """

    def update_profile(self, *, request, data: Mapping[str, Any]) -> User | None:
        user = request.user
        if not user or not user.is_authenticated:
            return None

        with transaction.atomic():
            profile, _ = Profile.objects.select_for_update().get_or_create(
                user=user, defaults={"nickname": legacy_display_name},
            )
            serializer = ProfileSerializer(profile, data=data, partial=True, context={"request": request})
            serializer.is_valid(raise_exception=True)
            changes = serializer.validated_data

            if changes.get("nickname", profile.nickname) != profile.nickname:
                remaining = profile.days_until_nickname_update_allowed()
                if remaining and remaining > 0:
                    raise NicknameRateLimitError(days_remaining=remaining)
                changes["last_nickname_updated_at"] = timezone.now()

            old_avatar = profile.avatar_url
            for field, value in changes.items():
                setattr(profile, field, value)
            try:
                with transaction.atomic():
                    profile.save(update_fields=changes.keys())
            except IntegrityError as error:
                if "nickname" in changes and Profile.objects.filter(nickname=profile.nickname).exclude(pk=profile.pk).exists():
                    raise serializers.ValidationError({"nickname": [error_codes.NICKNAME_ALREADY_TAKEN]}) from error
                raise

            if old_avatar and old_avatar != profile.avatar_url:
                transaction.on_commit(partial(delete_storage_object_by_url, old_avatar, owner_user_id=user.pk))

        return User.objects.select_related("profile").get(pk=user.pk)
