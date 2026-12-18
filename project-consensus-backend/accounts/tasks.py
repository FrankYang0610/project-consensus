"""Keep the existing task names and payloads compatible across worker deployments."""
import logging

from celery import shared_task
from django.conf import settings
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from .services.email_service import EmailDeliveryError, send_email

logger = logging.getLogger(__name__)
MAIL_OPTIONS = {
    "ignore_result": True,
    "autoretry_for": (EmailDeliveryError,),
    "max_retries": 3,
    "retry_backoff": 60,
    "retry_backoff_max": 600,
    "retry_jitter": True,
}


@shared_task(**MAIL_OPTIONS)
def send_verification_email_async(email, code, language="zh-CN", ttl_minutes=15):
    send_email(template="verification_code", email=email, code=code,
               language=language, ttl_minutes=ttl_minutes)


@shared_task(**MAIL_OPTIONS)
def send_password_reset_email_async(email, reset_link, language="zh-CN", timeout_hours=1):
    send_email(template="password_reset", email=email, reset_link=reset_link,
               language=language, timeout_hours=timeout_hours)


def deliver_mail(task, **kwargs):
    if settings.EMAIL_USE_CELERY:
        try:
            task.apply_async(kwargs=kwargs, kwargsrepr="<redacted>")
            return
        except (OperationalError, RedisError):
            logger.warning("Mail broker unavailable, sending synchronously")

    try:
        task.run(**kwargs)
    except EmailDeliveryError as exc:
        # Public responses must not distinguish existing and unknown accounts.
        logger.error("%s", exc)
