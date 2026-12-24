"""Small isolated unit test databases; full seed initialization is tested separately."""
import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403
from .settings import DATABASES, STORAGES

TEST_RUNNER = "core.test_runner.CatalogUnitTestRunner"
test_name = os.environ.get("CATALOG_TEST_DATABASE", "test_catalog_units")
if test_name == DATABASES["default"]["NAME"]:
    raise ImproperlyConfigured("CATALOG_TEST_DATABASE must be separate from DATABASE_URL.")
DATABASES["default"]["TEST"] = {"NAME": test_name}
os.environ.setdefault("CATALOG_TARGET_REALM", "isolated-unit-tests:" + test_name)
EMAIL_ENABLED = False
EMAIL_USE_CELERY = False
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# Django's test client uses HTTP. Exercise redirects separately with override_settings.
SECURE_SSL_REDIRECT = False
# Form tests can render the admin before collectstatic. Deployment tests use
# the production manifest storage and build its assets separately.
STORAGES = {**STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
