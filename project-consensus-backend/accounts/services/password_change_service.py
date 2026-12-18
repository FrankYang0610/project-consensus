from django.conf import settings
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.core.cache import cache
from django.db import transaction

from accounts.serializers import PasswordChangeSerializer


class PasswordChangeRateLimitError(Exception):
    pass


class PasswordChangeService:
    @transaction.atomic
    def change_password(self, *, request, data):
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        key = f"accounts:pwdchange:throttle:{user.pk}"
        if cache.get(key):
            raise PasswordChangeRateLimitError

        serializer = PasswordChangeSerializer(data=data, context={"user": user})
        serializer.is_valid(raise_exception=True)
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        # Django invalidates all other sessions by their password-derived hashes.
        update_session_auth_hash(request, user)
        cache.set(key, True, timeout=settings.PASSWORD_CHANGE_COOLDOWN_SECONDS)
