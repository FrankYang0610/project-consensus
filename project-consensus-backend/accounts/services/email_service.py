"""Transactional mail. Keep addresses, codes and links out of logs and task results."""
import logging

import resend
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import render_to_string
from django.utils.translation import get_supported_language_variant
from resend.exceptions import ResendError

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Transport failure without the provider's potentially sensitive response."""


def _template_language(language: str) -> str:
    try:
        variant = get_supported_language_variant(language)
    except LookupError:
        return "zh"
    return {"zh-hant": "zh-Hant", "en": "en"}.get(variant, "zh")


def send_email(*, template: str, email: str, language: str, **context) -> None:
    if not settings.EMAIL_ENABLED:
        logger.warning("Mail delivery disabled")
        return
    if not settings.RESEND_API_KEY:
        raise ImproperlyConfigured("RESEND_API_KEY is required for email delivery")

    lang = _template_language(language)

    def render(part: str, extension: str = "txt") -> str:
        return render_to_string(
            f"emails/{template}/{part}_{lang}.{extension}", {"email": email, **context}
        )

    payload = {
        "from": settings.EMAIL_FROM_ADDRESS,
        "to": [email],
        "subject": render("subject").strip(),
        "html": render("body", "html"),
        "text": render("body"),
        "reply_to": [settings.EMAIL_REPLY_TO],
        "tags": [
            {"name": "type", "value": "verification" if template == "verification_code" else template},
            {"name": "language", "value": lang},
        ],
    }
    resend.api_key = settings.RESEND_API_KEY
    try:
        resend.Emails.send(payload)
    except ResendError as exc:
        raise EmailDeliveryError(f"{template} delivery failed (HTTP {exc.code})") from None
    logger.info("Sent %s mail", template)
