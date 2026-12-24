from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.exceptions import SuspiciousOperation
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from accounts.middleware import TrustedRealIPMiddleware

from .checks import deployment_services
from .test_runner import CatalogUnitTestRunner


class DeploymentTests(SimpleTestCase):
    @override_settings(
        EMAIL_ENABLED=True, RESEND_API_KEY="", FRONTEND_BASE_URL="http://example.com",
        EMAIL_USE_CELERY=True, CELERY_BROKER_URL="", NOTIFICATIONS_SSE_ENABLED=True,
        NOTIFICATIONS_REDIS_URL="", TRUST_REAL_IP=False,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    )
    def test_deploy_check_reports_missing_services(self):
        self.assertCountEqual(
            [issue.id for issue in deployment_services(None)],
            ["core.W001", "core.E001", "core.E002", "core.E003", "core.E004"],
        )

    def test_trusted_proxy_uses_only_its_single_real_ip(self):
        middleware = TrustedRealIPMiddleware(lambda request: None)
        request = RequestFactory().get("/", HTTP_X_REAL_IP="192.0.2.1", HTTP_X_FORWARDED_FOR="192.0.2.2")
        middleware.process_request(request)
        self.assertEqual(request.META["REMOTE_ADDR"], "192.0.2.1")
        with self.assertRaises(SuspiciousOperation):
            middleware.process_request(RequestFactory().get("/", HTTP_X_REAL_IP="not an address"))

    @override_settings(SECURE_SSL_REDIRECT=True, SECURE_HSTS_SECONDS=300,
                       SECURE_HSTS_INCLUDE_SUBDOMAINS=False, SECURE_HSTS_PRELOAD=False,
                       SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
    def test_only_health_skips_tls_redirect_and_proxied_https_does_not_loop(self):
        self.assertEqual(self.client.get("/api/accounts/csrf/").status_code, 301)
        self.assertEqual(self.client.get("/api/health/").status_code, 200)
        response = self.client.get("/api/accounts/csrf/", HTTP_X_FORWARDED_PROTO="https")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Strict-Transport-Security"], "max-age=300")
        self.assertIn("no-store", response["Cache-Control"])


class AccountCacheTests(TestCase):
    def test_authenticated_api_is_not_shared(self):
        user = get_user_model().objects.create(username="my-private-login")
        self.client.force_login(user)
        response = self.client.get("/api/accounts/me/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("private", response["Cache-Control"])
        self.assertIn("no-store", response["Cache-Control"])



class DisposableDatabaseTests(SimpleTestCase):
    @patch("django.test.runner.DiscoverRunner.setup_databases")
    def test_locks_are_isolated_only_on_new_test_tables(self, setup):
        setup.return_value = []
        self.assertEqual(CatalogUnitTestRunner().setup_databases(), [])

        primary = MagicMock(vendor="postgresql")
        mirror = MagicMock(vendor="postgresql")
        setup.return_value = [(primary, "original", True), (mirror, "original", False)]
        CatalogUnitTestRunner(keepdb=True).setup_databases()
        primary.cursor.assert_not_called()
        CatalogUnitTestRunner().setup_databases()
        mirror.cursor.assert_not_called()
        self.assertEqual(primary.cursor.return_value.__enter__.return_value.execute.call_count, 3)
