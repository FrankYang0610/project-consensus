import logging
from functools import partial

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from redis.exceptions import RedisError

from .models import Notification
from .runtime import publish

logger = logging.getLogger(__name__)


def publish_unread_on_commit(recipient_id: int) -> None:
    if settings.NOTIFICATIONS_SSE_ENABLED:
        transaction.on_commit(partial(_publish_unread, recipient_id))


def _publish_unread(recipient_id: int) -> None:
    unread = Notification.objects.filter(recipient_id=recipient_id, is_read=False, is_deleted=False).count()
    try:
        publish(str(recipient_id), {"type": "notification", "unreadCount": unread})
    except RedisError:
        logger.warning("Live notification unavailable. Stored notifications remain readable.")


@receiver(post_save, sender=Notification)
def _on_notification_created(sender, instance: Notification, created: bool, **kwargs):
    if created:
        publish_unread_on_commit(instance.recipient_id)
