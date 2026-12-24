from __future__ import annotations

from django.conf import settings

from django.contrib.auth import (
    authenticate,
    get_user_model,
    login as django_login,
    logout as django_logout,
)
from django.db.models import Q
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle

from accounts import error_codes
from accounts.models import Profile
from .services.public_activity import public_activity_counts
from .serializers import (
    LoginSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PublicUserSerializer,
    RegisterSerializer,
    SendCodeSerializer,
    UserDetailSerializer,
)
from .services.auth_service import AuthService, RegistrationError, VerificationThrottleError
from .services.password_reset_service import (
    PasswordResetError,
    PasswordResetRequestError,
    PasswordResetService,
)
from .services.profile_service import (
    NicknameRateLimitError,
    ProfileService,
)
from .services.password_change_service import (
    PasswordChangeRateLimitError,
    PasswordChangeService,
)


User = get_user_model()

# Service instances (stateless; safe to reuse per-process)
auth_service = AuthService()
password_reset_service = PasswordResetService()
profile_service = ProfileService()
password_change_service = PasswordChangeService()


class AccountThrottle(SimpleRateThrottle):
    """Apply per-client limits to public account endpoints, including existing sessions."""

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginRateThrottle(AccountThrottle):
    scope = "login"


class RegisterRateThrottle(AccountThrottle):
    scope = "register"


class VerificationCodeRateThrottle(AccountThrottle):
    scope = "verification"


class PasswordChangeRateThrottle(UserRateThrottle):
    scope = "password_change"


class PasswordResetRequestRateThrottle(AccountThrottle):
    scope = "password_reset"


class PasswordResetConfirmRateThrottle(AccountThrottle):
    scope = "password_reset_confirm"


@api_view(["POST"])
@throttle_classes([VerificationCodeRateThrottle])
@csrf_protect
def send_verification_code(request):
    """
    Generate a verification code and store it in cache (TTL), then (in real life) send email.

    Body: { "email": string }
    """
    if not settings.EMAIL_ENABLED:
        return Response({"message": "auth.errorGeneric"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    serializer = SendCodeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    email = serializer.validated_data["email"].lower()

    try:
        result = auth_service.send_verification_code(request=request, email=email)
    except VerificationThrottleError:
        # Use i18n error code; frontend maps 429 to a localized message as well
        return Response(
            {"message": "auth.errorTooManyAttempts"},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    return Response(
        {
            "success": True,
            "email": result.email,
            "resend_after_seconds": result.resend_after_seconds,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@throttle_classes([RegisterRateThrottle])
@csrf_protect
def register(request):
    """
    Create user + profile with username-based registration.

    Body: { username, nickname, email (optional), verification_code (required if email), password }
    """
    serializer = RegisterSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    data = serializer.validated_data
    try:
        user = auth_service.register_user(
            username=data["username"],
            nickname=data["nickname"],
            email=data.get("email", ""),
            verification_code=data.get("verification_code", ""),
            password=data["password"],
        )
    except RegistrationError as e:
        if e.reason == "nickname_already_taken":
            return Response({"nickname": [error_codes.NICKNAME_ALREADY_TAKEN]}, status=status.HTTP_400_BAD_REQUEST)
        if e.reason == "username_already_taken":
            return Response(
                {"username": ["validation.username.alreadyTaken"]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if e.reason == "email_already_registered":
            return Response(
                {"email": ["validation.email.alreadyRegistered"]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if e.reason == "too_many_attempts":
            return Response(
                {"message": "validation.verificationCode.tooManyAttempts"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        if e.reason == "invalid_or_expired":
            return Response(
                {"verification_code": ["validation.verificationCode.invalidOrExpired"]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if e.reason == "verification_code_required":
            return Response(
                {"verification_code": ["validation.verificationCode.required"]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Fallback generic error (should not normally happen)
        return Response({"message": "auth.errorGeneric"}, status=status.HTTP_400_BAD_REQUEST)

    # Log the user in to establish a server-side session
    django_login(request, user)
    return Response(
        {"success": True, "user": UserDetailSerializer(user).data},
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
@never_cache
@ensure_csrf_cookie
def csrf(request):
    """Return a masked token for clients on a different trusted subdomain."""
    return Response({"success": True, "csrfToken": get_token(request)})


@api_view(["POST"])
@throttle_classes([LoginRateThrottle])
@csrf_protect
def login_view(request):
    """
    Username/password login supporting both username and email.

    Body: { username_or_email, password }
    
    The `username_or_email` field accepts either:
    - A username
    - An email address (for legacy users and future users whose username == email)
    """
    serializer = LoginSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    username_or_email = serializer.validated_data["username_or_email"]
    password = serializer.validated_data["password"]

    # A legacy email-shaped username may also be the user's contact address.
    username = username_or_email
    if "@" in username:
        try:
            username = User.objects.values_list("username", flat=True).get(
                Q(username=username) | Q(email__iexact=username)
            )
        except User.DoesNotExist:
            # Django performs its normal password timing work for an unknown username.
            pass
        except User.MultipleObjectsReturned:
            return Response({"message": "auth.invalidCredentials"}, status=status.HTTP_400_BAD_REQUEST)
    user = authenticate(request=request, username=username, password=password)
    if not user:
        return Response({"message": "auth.invalidCredentials"}, status=status.HTTP_400_BAD_REQUEST)

    profile = getattr(user, "profile", None)
    if profile and not profile.is_account_active:
        return Response({
            "message": "auth.errorAccountDisabled",
            "account_disabled": True
        }, status=status.HTTP_403_FORBIDDEN)

    # Success; establish session and return profile payload.
    django_login(request, user)
    return Response({"success": True, "user": UserDetailSerializer(user).data})


@api_view(["POST"])
@csrf_protect
def logout_view(request):
    django_logout(request)
    return Response({"success": True})


@api_view(["GET"])
def me(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    
    return Response(UserDetailSerializer(request.user).data)


@api_view(["PATCH"])
def update_profile(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    try:
        # Delegate all business logic (nickname cooldown, avatar cleanup, etc.)
        user_with_stats = profile_service.update_profile(
            request=request,
            data=request.data,
        )
    except NicknameRateLimitError as e:
        return Response(
            {
                "message": (
                    f"Nickname can only be updated once every {Profile.NICKNAME_COOLDOWN_DAYS} days. "
                    f"Please wait {e.days_remaining} more day(s)."
                ),
                "days_remaining": e.days_remaining,
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    if not user_with_stats:
        return Response({"message": "User not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response({"success": True, "user": UserDetailSerializer(user_with_stats).data})


@api_view(["GET"])
def public_user(request, user_id):
    """Get public profile information for a specific user."""
    user = (
        User.objects.select_related("profile")
        .annotate(**public_activity_counts("pk"))
        .filter(pk=user_id).first()
    )
    if not user:
        return Response({"message": "User not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(PublicUserSerializer(user).data)


@api_view(["POST"])
@throttle_classes([PasswordResetRequestRateThrottle])
@csrf_protect
def request_password_reset(request):
    """
    Request a password reset by email.
    
    Body: { "email": string }
    
    Always returns success to prevent user enumeration.
    If the email exists, a reset link is sent.
    """
    if not settings.EMAIL_ENABLED:
        return Response({"message": "auth.errorGeneric"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    serializer = PasswordResetRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    email = serializer.validated_data["email"].lower()

    try:
        password_reset_service.request_reset(request=request, email=email)
    except PasswordResetRequestError:
        return Response(
            {"message": error_codes.AUTH_TOO_MANY_ATTEMPTS},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    # Always return success to prevent user enumeration
    return Response({
        "success": True,
        "message": error_codes.PASSWORD_RESET_EMAIL_SENT
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@throttle_classes([PasswordResetConfirmRateThrottle])
@csrf_protect
def confirm_password_reset(request):
    """
    Confirm password reset with token and set new password.
    
    Body: { "uid": string, "token": string, "new_password": string, "new_password_confirm": string }
    """
    serializer = PasswordResetConfirmSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    uid = serializer.validated_data["uid"]
    token = serializer.validated_data["token"]
    session_id = serializer.validated_data["session_id"]
    new_password = serializer.validated_data["new_password"]

    try:
        password_reset_service.confirm_reset(
            uid=uid,
            token=token,
            session_id=session_id,
            new_password=new_password,
        )
    except PasswordResetError as e:
        if e.code == "invalid_or_expired":
            return Response(
                {"message": error_codes.PASSWORD_RESET_INVALID_OR_EXPIRED},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if e.code == "weak_password":
            return Response(
                {"new_password": e.password_errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {"message": error_codes.PASSWORD_RESET_INVALID_OR_EXPIRED},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return Response(
        {
            "success": True,
            "message": error_codes.PASSWORD_RESET_SUCCESS,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([PasswordChangeRateThrottle])
def change_password(request):
    """
    Allow an authenticated user to change their password by providing the
    current password and a new password.
    """
    try:
        password_change_service.change_password(
            request=request,
            data=request.data,
        )
    except PasswordChangeRateLimitError:
        return Response(
            {"message": error_codes.AUTH_TOO_MANY_ATTEMPTS},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    return Response({"success": True}, status=status.HTTP_200_OK)

