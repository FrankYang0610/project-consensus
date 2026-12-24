from __future__ import annotations

import re
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password as dj_validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from core.validators import validate_https_url_in_allowed_hosts
from accounts import error_codes
from .models import Profile


User = get_user_model()


def validate_and_sanitize_nickname(value: str) -> str:
    """Store a plain display name, not HTML entities."""
    name = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", value).strip()
    if not name:
        raise serializers.ValidationError(error_codes.NICKNAME_REQUIRED)
    if len(name) > 15:
        raise serializers.ValidationError(error_codes.NICKNAME_TOO_LONG)
    if "<" in name or ">" in name:
        raise serializers.ValidationError("validation.nickname.invalidCharacters")
    return name


def validate_password_with_django(value: str, user: User | None = None) -> str:
    """
    Validate password strength using Django's validators and map errors
    to API-level i18n error codes.
    """
    try:
        dj_validate_password(value, user=user)
    except DjangoValidationError as e:
        raise serializers.ValidationError(error_codes.password_error_keys(e)) from e
    return value


class AuthorSerializer(serializers.Serializer):
    """Generic serializer for the frontend Author type.

    Fields:
    - id: str
    - name: str
    - avatar: str | null
    """

    id = serializers.CharField()
    name = serializers.CharField()
    avatar = serializers.CharField(allow_null=True, allow_blank=True, required=False)


class ProfileSerializer(serializers.ModelSerializer):
    """Serializer for the Profile model (for user profile APIs)."""

    # Allow empty string for avatar_url so users can clear it
    # and avoid validation errors when only updating pronouns.
    nickname = serializers.CharField(required=False, max_length=100)
    avatar_url = serializers.URLField(required=False, allow_blank=True)
    user_id = serializers.IntegerField(source="user.id", read_only=True)

    class Meta:
        model = Profile
        fields = ["user_id", "nickname", "avatar_url", "pronouns", "show_forum_posts_publicly", "show_forum_post_comments_publicly", "show_course_reviews_publicly"]
    
    def validate_avatar_url(self, value: str) -> str:
        return validate_https_url_in_allowed_hosts(value)

    def validate_nickname(self, value):
        """Validate and sanitize nickname field, check uniqueness."""
        # Always sanitize and validate when field is present in input.
        sanitized_value = validate_and_sanitize_nickname(value)

        # Check uniqueness (exclude current user's profile)
        request = self.context.get('request')
        if not request:
            raise serializers.ValidationError(error_codes.AUTHENTICATION_REQUIRED)

        current_user = request.user
        if not current_user or not current_user.is_authenticated:
            raise serializers.ValidationError(error_codes.AUTHENTICATION_REQUIRED)

        if Profile.objects.filter(nickname=sanitized_value).exclude(user=current_user).exists():
            raise serializers.ValidationError(error_codes.NICKNAME_ALREADY_TAKEN)

        return sanitized_value


class SendCodeSerializer(serializers.Serializer):
    """Request body for sending a verification code."""

    email = serializers.EmailField(
        max_length=254,
        error_messages={
            "invalid": error_codes.EMAIL_INVALID,
            "required": error_codes.EMAIL_REQUIRED,
        }
    )


def validate_username(value: str) -> str:
    """
    Validate username for registration/login.
    
    Rules:
    - Required (non-empty)
    - Min length: 5 characters
    - Max length: 30 characters
    - No whitespace allowed
    - Only ASCII letters, digits, underscore (_), and period (.)
    - Periods cannot appear at start or end (prevents confusion like ".username" or "username.")
    - No consecutive periods (prevents confusion like "user..name")
    """

    value = value.strip()

    if not value:
        raise serializers.ValidationError(error_codes.USERNAME_REQUIRED)
    
    if len(value) < 5:
        raise serializers.ValidationError(error_codes.USERNAME_TOO_SHORT)
    
    if len(value) > 30:
        raise serializers.ValidationError(error_codes.USERNAME_TOO_LONG)
    
    # Check for whitespace
    if re.search(r'\s', value):
        raise serializers.ValidationError(error_codes.USERNAME_INVALID)
    
    # Validate username format (ASCII letters, digits, underscore, period only)
    if not re.match(r'^[A-Za-z0-9_.]+$', value):
        raise serializers.ValidationError(error_codes.USERNAME_INVALID)
    
    # Check for period at start or end
    if value.startswith('.') or value.endswith('.'):
        raise serializers.ValidationError(error_codes.USERNAME_INVALID_PERIOD_FORMAT)
    
    # Check for consecutive periods
    if '..' in value:
        raise serializers.ValidationError(error_codes.USERNAME_INVALID_PERIOD_FORMAT)
    
    return value


class RegisterSerializer(serializers.Serializer):
    """Request body for the register endpoint.

    Fields:
    - username: unique username (no spaces, max 30 chars)
    - nickname: nickname (max 15 characters after sanitization)
    - email: email address (optional, but requires verification_code if provided)
    - verification_code: required if email is provided
    - password: password
    """

    username = serializers.CharField(max_length=30, required=True)
    nickname = serializers.CharField(max_length=100, required=True)
    email = serializers.EmailField(
        max_length=254,
        required=False,
        allow_blank=True,
        error_messages={
            "invalid": error_codes.EMAIL_INVALID,
        },
    )
    verification_code = serializers.RegexField(
        regex=r"^[0-9]{6}$",
        max_length=6,
        min_length=6,
        required=False,
        allow_blank=True,
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)
    
    def validate_username(self, value):
        """Validate username format and check uniqueness."""
        validated_value = validate_username(value)
        
        # Check uniqueness for registration
        if User.objects.filter(username=validated_value).exists():
            raise serializers.ValidationError(error_codes.USERNAME_ALREADY_TAKEN)
        
        return validated_value
    
    def validate_nickname(self, value):
        """Validate and sanitize nickname, check uniqueness."""
        # Validate and sanitize
        sanitized_value = validate_and_sanitize_nickname(value)
        
        # Check uniqueness for registration
        if Profile.objects.filter(nickname=sanitized_value).exists():
            raise serializers.ValidationError(error_codes.NICKNAME_ALREADY_TAKEN)
        
        return sanitized_value

    def validate(self, attrs):
        password = attrs.get('password')
        password_confirm = attrs.get('password_confirm')
        if password_confirm != password:
            raise serializers.ValidationError({"password_confirm": error_codes.PASSWORD_MISMATCH})
        
        # If email is provided, verification_code is required
        # Note: Email format validation happens at field level (EmailField),
        # so only valid emails (or empty strings) reach this point
        email = attrs.get('email', '').strip()
        try:
            validate_password_with_django(password, User(username=attrs["username"], email=email))
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"password": exc.detail}) from exc
        verification_code = attrs.get('verification_code', '').strip()
        if email and not verification_code:
            raise serializers.ValidationError({
                "verification_code": error_codes.VERIFICATION_CODE_REQUIRED
            })
        
        return attrs


class LoginSerializer(serializers.Serializer):
    """Request body for login endpoint.

    Fields:
    - username_or_email: user username or email
    - password: user password
    """

    username_or_email = serializers.CharField(
        max_length=150,
        error_messages={
            "required": error_codes.USERNAME_REQUIRED,
        },
        trim_whitespace=True
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class PasswordResetRequestSerializer(serializers.Serializer):
    """Request body for password reset request endpoint.
    
    Fields:
    - email: user email
    
    Note: This serializer does not check if the email exists in the database
    to prevent user enumeration attacks. The view will handle this silently.
    """
    
    email = serializers.EmailField(
        max_length=254,
        required=True,
        error_messages={
            "invalid": error_codes.EMAIL_INVALID,
            "required": error_codes.EMAIL_REQUIRED,
        },
    )


class PasswordResetConfirmSerializer(serializers.Serializer):
    """Request body for password reset confirmation endpoint.
    
    Fields:
    - uid: base64 encoded user ID
    - token: password reset token
    - session_id: per-request session identifier from the reset email link
    - new_password: new password
    - new_password_confirm: password confirmation
    """
    
    uid = serializers.CharField(max_length=32)
    token = serializers.RegexField(r"^[a-z0-9]+-[a-f0-9]+$", max_length=80)
    session_id = serializers.CharField(max_length=64)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)
    
    def validate(self, attrs):
        """Validate that both passwords match."""
        new_password = attrs.get('new_password')
        new_password_confirm = attrs.get('new_password_confirm')
        
        if new_password != new_password_confirm:
            raise serializers.ValidationError({
                "new_password_confirm": error_codes.PASSWORD_MISMATCH
            })
        
        return attrs


class PasswordChangeSerializer(serializers.Serializer):
    """
    Request body for authenticated password change endpoint.
    
    Fields:
    - current_password: user's existing password (for verification)
    - new_password: new password
    - new_password_confirm: password confirmation
    """

    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_current_password(self, value: str) -> str:
        if not self.context["user"].check_password(value):
            raise serializers.ValidationError("auth.invalidCredentials")
        return value

    def validate_new_password(self, value: str) -> str:
        return validate_password_with_django(value, self.context["user"])

    def validate(self, attrs):
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError({"new_password_confirm": error_codes.PASSWORD_MISMATCH})
        if attrs["new_password"] == attrs["current_password"]:
            raise serializers.ValidationError({"new_password": error_codes.PASSWORD_SAME_AS_OLD})
        return attrs


class UserDetailSerializer(serializers.ModelSerializer):
    """
    Read-only serializer for the current user, matching the frontend `User` type.
    Produces the same shape as the previous `build_user_payload` helper.
    """

    id = serializers.CharField(source="pk", read_only=True)
    username = serializers.SerializerMethodField()
    email = serializers.SerializerMethodField()
    nickname = serializers.SerializerMethodField()
    avatar = serializers.SerializerMethodField()
    pronouns = serializers.SerializerMethodField()
    showForumPostsPublicly = serializers.SerializerMethodField()
    showForumPostCommentsPublicly = serializers.SerializerMethodField()
    showCourseReviewsPublicly = serializers.SerializerMethodField()
    isAccountActive = serializers.SerializerMethodField()
    lastProfileUpdatedAt = serializers.SerializerMethodField()
    daysUntilNextUpdate = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "nickname", "avatar", "pronouns",
            "showForumPostsPublicly", "showForumPostCommentsPublicly",
            "showCourseReviewsPublicly", "isAccountActive",
            "lastProfileUpdatedAt", "daysUntilNextUpdate", "stats",
        ]
        read_only_fields = fields

    def _get_profile(self, obj: User) -> Profile | None:
        """Return related profile if present, otherwise None."""
        try:
            return obj.profile
        except Profile.DoesNotExist:
            return None

    def get_username(self, obj: User) -> str:
        """Return the user's username. Required field set at registration."""
        return obj.get_username()

    def get_email(self, obj: User) -> str | None:
        """Return email if set, otherwise None."""
        return obj.email or None

    def get_nickname(self, obj: User) -> str:
        """Return the user's nickname. Required field set at registration."""
        profile = self._get_profile(obj)
        return profile.nickname if profile else "?"

    def get_avatar(self, obj: User) -> str | None:
        profile = self._get_profile(obj)
        if not profile:
            return None
        return profile.avatar_url or None

    def get_pronouns(self, obj: User) -> str | None:
        """Return pronouns, or None if empty/not set."""
        profile = self._get_profile(obj)
        pronouns = profile.pronouns.strip() if profile and profile.pronouns else None
        return pronouns or None

    def get_showForumPostsPublicly(self, obj: User) -> bool:
        profile = self._get_profile(obj)
        return profile.show_forum_posts_publicly if profile else True

    def get_showForumPostCommentsPublicly(self, obj: User) -> bool:
        profile = self._get_profile(obj)
        return profile.show_forum_post_comments_publicly if profile else True

    def get_showCourseReviewsPublicly(self, obj: User) -> bool:
        profile = self._get_profile(obj)
        return profile.show_course_reviews_publicly if profile else True

    def get_isAccountActive(self, obj: User) -> bool:
        profile = self._get_profile(obj)
        return profile.is_account_active if profile else True

    def get_lastProfileUpdatedAt(self, obj: User) -> str | None:
        profile = self._get_profile(obj)
        last_updated = profile.last_nickname_updated_at if profile else None
        return last_updated.isoformat() if last_updated else None

    def get_daysUntilNextUpdate(self, obj: User) -> int | None:
        """
        Return remaining days before nickname can be updated again.
        Mirrors the cooldown rule previously implemented in the view.
        """
        profile = self._get_profile(obj)
        if not profile:
            return None

        return profile.days_until_nickname_update_allowed()
    
    def get_stats(self, obj: User) -> dict:
        """
        Return per-user activity stats from the profile.
        """
        profile = self._get_profile(obj)
        forum_posts_count = profile.forum_posts_count if profile else 0
        forum_post_comments_count = profile.forum_post_comments_count if profile else 0
        course_reviews_count = profile.course_reviews_count if profile else 0

        joined_days = 0
        if obj.date_joined:
            joined_days = (timezone.now() - obj.date_joined).days

        return {
            "forumPostsCount": forum_posts_count,
            "forumPostCommentsCount": forum_post_comments_count,
            "courseReviewsCount": course_reviews_count,
            "joinedDays": joined_days,
        }


class PublicUserSerializer(UserDetailSerializer):
    """
    Read-only serializer for public user profile responses.
    Only counts public, attributed content. Requires public_activity_counts() annotations.
    """

    def get_stats(self, obj: User) -> dict:
        return {
            "forumPostsCount": obj.public_posts,
            "forumPostCommentsCount": obj.public_comments,
            "courseReviewsCount": obj.public_reviews,
            "joinedDays": (timezone.now() - obj.date_joined).days,
        }

    class Meta(UserDetailSerializer.Meta):
        model = User
        fields = [
            "id", "nickname", "avatar", "pronouns",
            "showForumPostsPublicly", "showForumPostCommentsPublicly",
            "showCourseReviewsPublicly", "stats",
        ]
        read_only_fields = fields
