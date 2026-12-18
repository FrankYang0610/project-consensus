"""Email verification and transactional registration."""
import hmac
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils.crypto import salted_hmac
from django.utils.translation import get_language_from_request

from accounts.models import Profile
from accounts.tasks import deliver_mail, send_verification_email_async

User = get_user_model()


@dataclass(frozen=True)
class VerificationCodeResult:
    email: str
    resend_after_seconds: int


class VerificationThrottleError(Exception):
    pass


class RegistrationError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def email_key(email: str) -> str:
    return salted_hmac("accounts.email", email, algorithm="sha256").hexdigest()


def _digest(key: str, code: str) -> str:
    return salted_hmac(f"accounts.verification.{key}", code, algorithm="sha256").hexdigest()


def _lock_address(key: str):
    # auth_user.email is not unique. Serialize registration and code reissue
    # even when there is no user row to lock yet.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ["signup:" + key])


def _address_taken(email: str) -> bool:
    return User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists()


class AuthService:
    def send_verification_code(self, request, email: str) -> VerificationCodeResult:
        email = email.lower()
        key = email_key(email)
        interval = settings.AUTH_VERIFICATION_REQUEST_INTERVAL_SECONDS
        if not cache.add(f"accounts:verify:throttle:{key}", True, timeout=interval):
            raise VerificationThrottleError

        result = VerificationCodeResult(email=email, resend_after_seconds=interval)
        with transaction.atomic():
            _lock_address(key)
            if _address_taken(email):
                return result
            code = f"{secrets.randbelow(10**6):06d}"
            ttl = settings.AUTH_VERIFICATION_CODE_TTL_SECONDS
            cache.set(f"accounts:verify:code:{key}", _digest(key, code), timeout=ttl)
        deliver_mail(
            send_verification_email_async, email=email, code=code,
            language=get_language_from_request(request), ttl_minutes=ttl // 60,
        )
        return result

    @staticmethod
    def _verify(email: str, code: str | None) -> None:
        if not code:
            raise RegistrationError("verification_code_required")
        key = email_key(email)
        code_key = f"accounts:verify:code:{key}"
        expected = cache.get(code_key)
        if not expected:
            raise RegistrationError("invalid_or_expired")

        # A reissued code has its own attempt budget. Redis increments atomically.
        attempts = f"accounts:verify:attempts:{expected}"
        cache.add(attempts, 0, timeout=settings.AUTH_VERIFICATION_CODE_TTL_SECONDS)
        if cache.incr(attempts) > settings.AUTH_VERIFICATION_MAX_ATTEMPTS:
            raise RegistrationError("too_many_attempts")
        if not hmac.compare_digest(expected, _digest(key, code)):
            raise RegistrationError("invalid_or_expired")
        if _address_taken(email):
            raise RegistrationError("email_already_registered")

    @transaction.atomic
    def register_user(self, *, username: str, nickname: str, email: str | None,
                      verification_code: str | None, password: str) -> User:
        email = (email or "").strip().lower()
        if email:
            _lock_address(email_key(email))
            self._verify(email, verification_code)
        try:
            with transaction.atomic():
                user = User.objects.create_user(username=username, email=email, password=password)
                Profile.objects.create(user=user, nickname=nickname)
        except IntegrityError:
            if User.objects.filter(username=username).exists():
                raise RegistrationError("username_already_taken") from None
            if Profile.objects.filter(nickname=nickname).exists():
                raise RegistrationError("nickname_already_taken") from None
            raise
        if email:
            cache.delete(f"accounts:verify:code:{email_key(email)}")
        return user
