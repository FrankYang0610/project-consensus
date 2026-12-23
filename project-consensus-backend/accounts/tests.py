from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils.http import urlsafe_base64_encode
from rest_framework.test import APIClient

from . import error_codes
from .models import Profile
from .services.auth_service import AuthService, RegistrationError
from .services.password_reset_service import PasswordResetError, PasswordResetService
from .tasks import send_verification_email_async

User = get_user_model()
HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # isolated test fixtures only
PASSWORD = "  Tulip928! River  "


def account():
    user = User.objects.create_user("garden", "one@example.org", PASSWORD)
    Profile.objects.create(user=user, nickname="Garden")
    return user


def reset_params(user):
    with patch("accounts.services.password_reset_service.deliver_mail") as delivery:
        PasswordResetService().request_reset(APIClient().get("/api/health/").wsgi_request, user.email)
    link = urlsplit(delivery.call_args.kwargs["reset_link"])
    assert not link.query
    params = parse_qs(link.fragment)
    return {"uid": params["uid"][0], "token": params["token"][0], "session_id": params["sid"][0]}


@override_settings(PASSWORD_HASHERS=HASHERS)
class AccountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = account()
        self.client = APIClient(enforce_csrf_checks=True)

    def csrf(self):
        response = self.client.get("/api/accounts/csrf/")
        self.client.credentials(HTTP_X_CSRFTOKEN=response.cookies["csrftoken"].value)

    def post(self, endpoint, data):
        return self.client.post(f"/api/accounts/{endpoint}/", data, format="json")

    def test_anonymous_account_writes_require_csrf(self):
        for name in ("login", "logout", "register", "send_verification_code",
                     "password-reset/request", "password-reset/confirm"):
            with self.subTest(name=name):
                self.assertEqual(self.post(name, {}).status_code, 403)

    def test_cookie_login_rotation_and_session_suspension(self):
        self.csrf()
        credentials = {"username_or_email": "ONE@EXAMPLE.ORG", "password": PASSWORD}
        result = self.post("login", credentials)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.post("logout", {}).status_code, 403)
        self.assertEqual(self.client.get("/api/accounts/me/").status_code, 200)
        Profile.objects.filter(user=self.user).update(is_account_active=False)
        self.assertEqual(self.client.get("/api/accounts/me/").status_code, 401)
        self.csrf()
        self.assertEqual(self.post("login", credentials).status_code, 403)

    def test_registration_without_email_and_logout(self):
        self.csrf()
        result = self.post("register", {
            "username": "glacier", "nickname": "Glacier",
            "password": PASSWORD, "password_confirm": PASSWORD,
        })
        self.assertEqual(result.status_code, 201)
        self.csrf()
        self.assertEqual(self.post("logout", {}).status_code, 200)
        self.assertEqual(self.client.get("/api/accounts/me/").status_code, 401)

    def test_email_disabled_returns_unavailable_without_minting_credentials(self):
        self.csrf()
        for name in ("password-reset/request", "send_verification_code"):
            self.assertEqual(self.post(name, {"email": self.user.email}).status_code, 503)
        self.assertIsNone(cache.get(f"accounts:pwdreset:session:{self.user.pk}"))

    @override_settings(EMAIL_ENABLED=True, EMAIL_USE_CELERY=True)
    def test_verification_delivery_redaction_cooldown_and_one_time_use(self):
        self.csrf()
        data = {"email": "new@example.org"}
        with patch.object(send_verification_email_async, "apply_async") as send:
            self.assertEqual(self.post("send_verification_code", data).status_code, 200)
            self.assertEqual(self.post("send_verification_code", data).status_code, 429)
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs["kwargsrepr"], "<redacted>")
        code = send.call_args.kwargs["kwargs"]["code"]
        result = self.post("register", {
            **data, "username": "cypress", "nickname": "Tree",
            "password": PASSWORD, "password_confirm": PASSWORD, "verification_code": code,
        })
        self.assertEqual(result.status_code, 201)
        with self.assertRaisesMessage(RegistrationError, "invalid_or_expired"):
            AuthService()._verify(data["email"], code)

    @override_settings(EMAIL_ENABLED=True, RESEND_API_KEY="test")
    def test_mail_templates_render_without_sensitive_logs(self):
        from .services.email_service import send_email
        with patch("resend.Emails.send") as send, self.assertLogs("accounts", level="INFO") as logs:
            for language in ("en", "zh-Hans", "zh-Hant"):
                send_email(template="verification_code", email=self.user.email, language=language,
                           ttl_minutes=15, code="045672")
                send_email(template="password_reset", email=self.user.email, language=language,
                           timeout_hours=1, reset_link="https://example.org/#private")
        self.assertEqual(send.call_count, 6)
        for value in ("045672", "private", self.user.email):
            self.assertNotIn(value, str(logs.output))

    @override_settings(EMAIL_ENABLED=True)
    def test_reset_request_does_not_select_an_ambiguous_address(self):
        self.csrf()
        User.objects.create_user("second", self.user.email.upper(), PASSWORD)
        with patch("accounts.services.password_reset_service.deliver_mail") as send:
            responses = [self.post("password-reset/request", {"email": email})
                         for email in ("unknown@example.org", self.user.email)]
        self.assertEqual(responses[0].status_code, 200)
        self.assertEqual(responses[0].json(), responses[1].json())
        send.assert_not_called()

    def test_change_keeps_current_session_and_revokes_other_session(self):
        other = APIClient()
        other.force_login(self.user)
        self.client.force_login(self.user)
        self.csrf()
        password = "new password Lunar! 442"
        data = {"current_password": PASSWORD, "new_password": password, "new_password_confirm": password}
        self.assertEqual(self.post("password-change", data).status_code, 200)
        self.assertEqual(self.client.get("/api/accounts/me/").status_code, 200)
        self.assertEqual(other.get("/api/accounts/me/").status_code, 401)
        self.assertEqual(self.post("password-change", data).status_code, 429)

    def test_plain_nickname_and_conflict_codes(self):
        self.client.force_login(self.user)
        self.csrf()
        Profile.objects.create(user=User.objects.create(username="another"), nickname="Taken")
        def change(nickname):
            return self.client.patch("/api/accounts/profile/", {"nickname": nickname}, format="json")

        self.assertEqual(change("Taken").json()["nickname"], ["validation.nickname.alreadyTaken"])
        self.assertEqual(change("<b>Text</b>").status_code, 400)
        self.assertEqual(change("R&D").json()["user"]["nickname"], "R&D")

    def test_password_change_throttles_failed_requests_per_account(self):
        self.client.force_login(self.user)
        self.csrf()
        with patch("accounts.views.PasswordChangeRateThrottle.rate", "1/minute", create=True):
            self.assertEqual(self.post("password-change", {}).status_code, 400)
            self.assertEqual(self.post("password-change", {}).status_code, 429)
            self.client.force_login(User.objects.create_user("second"))
            self.csrf()
            self.assertEqual(self.post("password-change", {}).status_code, 400)

    def test_password_errors_are_codes_in_each_language(self):
        from django.utils.translation import override
        from rest_framework.exceptions import ValidationError
        from .serializers import validate_password_with_django

        for locale in ("zh-hans", "zh-hant", "en"):
            with self.subTest(language=locale), override(locale), self.assertRaises(ValidationError) as error:
                validate_password_with_django("1234", self.user)
            self.assertIn("validation.password.tooShort", error.exception.detail)
            self.assertIn("validation.password.entirelyNumeric", error.exception.detail)

    def test_users_without_profiles_can_create_content_without_exposing_login(self):
        from .services import increment_forum_posts_count

        for i in range(2):
            user = User.objects.create(username=f"private{i}@example.org")
            increment_forum_posts_count(user_id=user.pk)
            self.assertEqual(user.profile.forum_posts_count, 1)
            self.assertNotIn("private", user.profile.nickname)
            self.assertTrue(user.profile.nickname)

    def test_reset_invalidates_old_sessions_and_cannot_replay(self):
        self.client.force_login(self.user)
        self.csrf()
        data = reset_params(self.user)
        password = "Fresh spring! 928"
        data.update(new_password=password, new_password_confirm=password)
        self.assertEqual(self.post("password-reset/confirm", data).status_code, 200)
        self.assertEqual(self.client.get("/api/accounts/me/").status_code, 401)
        self.assertEqual(self.post("password-reset/confirm", data).status_code, 400)

    def test_reset_rejects_invalid_and_out_of_range_ids_before_user_lookup(self):
        self.csrf()
        data = reset_params(self.user)
        password = "Fresh spring! 928"
        data.update(new_password=password, new_password_confirm=password)
        with patch.object(User.objects, "select_for_update", wraps=User.objects.select_for_update) as lookup:
            for value in ("invalid", 2**31, -(2**31) - 1, 2**63):
                with self.subTest(value=value):
                    uid = urlsafe_base64_encode(str(value).encode())
                    response = self.post("password-reset/confirm", data | {"uid": uid})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json(), {"message": error_codes.PASSWORD_RESET_INVALID_OR_EXPIRED})
            lookup.assert_not_called()
        self.assertEqual(self.post("password-reset/confirm", data).status_code, 200)


@override_settings(PASSWORD_HASHERS=HASHERS)
class ConcurrentAccountTests(TransactionTestCase):
    def test_verified_email_cannot_register_two_different_accounts(self):
        self.addCleanup(cache.clear)
        email = "duplicate@example.org"
        with patch("accounts.services.auth_service.deliver_mail") as delivery:
            AuthService().send_verification_code(APIClient().get("/api/health/").wsgi_request, email)
        code = delivery.call_args.kwargs["code"]
        barrier = Barrier(2)

        def register(index):
            try:
                barrier.wait(timeout=10)
                AuthService().register_user(
                    username=f"river{index}", nickname=f"Tree{index}", email=email.upper(),
                    password=PASSWORD, verification_code=code,
                )
                return "ok"
            except RegistrationError as exc:
                return exc.reason
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(register, i) for i in range(2)]
            self.assertCountEqual([f.result(timeout=15) for f in attempts], ["ok", "invalid_or_expired"])
        self.assertEqual(User.objects.filter(email=email).count(), 1)

    def test_same_link_can_only_commit_once(self):
        user = account()
        params = reset_params(user)
        barrier = Barrier(2)

        def reset():
            try:
                barrier.wait(timeout=10)
                PasswordResetService().confirm_reset(**params, new_password="Fresh snow! 884")
                return "ok"
            except PasswordResetError as exc:
                return exc.code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(reset) for _ in range(2)]
            self.assertCountEqual([f.result(timeout=15) for f in attempts], ["ok", "invalid_or_expired"])
        cache.clear()
