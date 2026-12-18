"""Validation shared by rich text, avatar URLs and object storage."""
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from rest_framework import serializers

https_url = URLValidator(schemes=["https"])


def storage_host() -> str | None:
    domain = settings.STORAGES["default"].get("OPTIONS", {}).get("custom_domain")
    if not domain:
        return None
    return urlsplit(domain if "://" in domain else f"https://{domain}").hostname


def get_allowed_image_hosts() -> set[str]:
    hosts = {host.lower().rstrip(".") for host in settings.ALLOWED_IMAGE_HOSTS}
    if domain := storage_host():
        hosts.add(domain)
    return hosts


def is_host_in_allowed(host: str, allowed_hosts: set[str]) -> bool:
    return host in allowed_hosts or any(
        pattern.startswith("*.") and host.endswith(pattern[1:]) for pattern in allowed_hosts
    )


def is_image_url(value: str, hosts: set[str]) -> bool:
    try:
        https_url(value)
        url = urlsplit(value)
        return (
            url.username is None and url.port in (None, 443)
            and "\\" not in value and is_host_in_allowed(url.hostname, hosts)
        )
    except (ValidationError, ValueError):
        return False


def validate_https_url_in_allowed_hosts(value: str) -> str:
    if value and not is_image_url(value, get_allowed_image_hosts()):
        raise serializers.ValidationError("Use an HTTPS URL on an allowed image host.")
    return value
