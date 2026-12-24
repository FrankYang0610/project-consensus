"""Release checks for shared account state and optional services."""
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


@register(Tags.security, deploy=True)
def deployment_services(app_configs, **kwargs):
    issues = []
    if settings.CACHES["default"]["BACKEND"].endswith(".LocMemCache"):
        issues.append(Warning(
            "Account rate limits, email codes and password reset sessions are local to each process.",
            hint="Use a private shared CACHE_URL for all web workers.",
            id="core.W001",
        ))
    if settings.EMAIL_ENABLED:
        if not settings.RESEND_API_KEY:
            issues.append(Error("Email delivery requires RESEND_API_KEY.", id="core.E001"))
        if settings.EMAIL_USE_CELERY and not settings.CELERY_BROKER_URL:
            issues.append(Error("Email workers require CELERY_BROKER_URL.", id="core.E002"))
        if not settings.FRONTEND_BASE_URL.startswith("https://"):
            issues.append(Error("Password reset links require HTTPS.", id="core.E003"))
    if settings.NOTIFICATIONS_SSE_ENABLED and not settings.NOTIFICATIONS_REDIS_URL:
        issues.append(Error("Real-time notifications require NOTIFICATIONS_REDIS_URL.", id="core.E004"))
    if settings.TRUST_REAL_IP and settings.REST_FRAMEWORK["NUM_PROXIES"]:
        issues.append(Error("Select X-Real-IP or TRUSTED_PROXY_COUNT, not both.", id="core.E005"))
    return issues
