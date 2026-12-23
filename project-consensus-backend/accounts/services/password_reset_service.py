"""Single-use password reset links, verified against a locked user row."""
import hmac
import secrets
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.translation import get_language_from_request

from accounts import error_codes
from accounts.services.auth_service import email_key
from accounts.tasks import deliver_mail, send_password_reset_email_async

User = get_user_model()


class PasswordResetRequestError(Exception):
    pass


class PasswordResetError(Exception):
    def __init__(self, code: str, password_errors: list[str] | None = None):
        self.code = code
        self.password_errors = password_errors or []
        super().__init__(code)


class PasswordResetService:
    def request_reset(self, request, email: str) -> None:
        email = email.lower()
        throttle_key = f"accounts:pwdreset:throttle:{email_key(email)}"
        if not cache.add(throttle_key, True, timeout=settings.PASSWORD_RESET_REQUEST_INTERVAL_SECONDS):
            raise PasswordResetRequestError

        try:
            user = User.objects.get(email__iexact=email, is_active=True)
        except (User.DoesNotExist, User.MultipleObjectsReturned):
            # Never pick an account by row order or reveal the lookup result.
            return
        if not user.has_usable_password():
            return

        sid = secrets.token_urlsafe(16)
        cache.set(f"accounts:pwdreset:session:{user.pk}", sid, timeout=settings.PASSWORD_RESET_TIMEOUT)
        params = urlencode({
            "uid": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
            "sid": sid,
        })
        # The fragment stays in the browser and out of HTTP request logs.
        link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password#{params}"
        deliver_mail(
            send_password_reset_email_async, email=user.email, reset_link=link,
            language=get_language_from_request(request), timeout_hours=settings.PASSWORD_RESET_TIMEOUT // 3600,
        )

    @transaction.atomic
    def confirm_reset(self, *, uid: str, token: str, session_id: str, new_password: str) -> None:
        try:
            user_id = User._meta.pk.clean(urlsafe_base64_decode(uid), model_instance=None)
            user = User.objects.select_for_update().get(pk=user_id, is_active=True)
        except (ValueError, OverflowError, ValidationError, User.DoesNotExist):
            raise PasswordResetError("invalid_or_expired") from None

        expected = cache.get(f"accounts:pwdreset:session:{user.pk}")
        if not expected or not hmac.compare_digest(expected.encode(), session_id.encode()):
            raise PasswordResetError("invalid_or_expired")
        if not default_token_generator.check_token(user, token):
            raise PasswordResetError("invalid_or_expired")
        try:
            validate_password(new_password, user=user)
        except ValidationError as exc:
            codes = error_codes.password_error_keys(exc)
            raise PasswordResetError("weak_password", codes) from exc

        # Both Django's reset token and all existing sessions depend on this hash.
        # Let the session key expire so we cannot delete a newer reset request.
        user.set_password(new_password)
        user.save(update_fields=["password"])
