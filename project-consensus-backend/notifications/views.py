from __future__ import annotations

from functools import partial

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from django.db.models import Count, Exists, FilteredRelation, Q
from django.db.models.functions import Now
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.views.decorators.http import require_GET
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from .models import Notification
from .presentation import present_notifications
from .runtime import subscribe_async
from .signals import publish_unread_on_commit


def sse_enabled(request):
    # A WSGI server would try to consume the entire asynchronous stream.
    return settings.NOTIFICATIONS_SSE_ENABLED and "wsgi.version" not in request.META


class DefaultNotificationPageNumberPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


@api_view(["GET"])
def notifications_list(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    unread_only = request.query_params.get("unreadOnly") in {"1", "true", "True"}
    qs = (
        Notification.objects
        .select_related("actor__profile")
        .filter(recipient=request.user, is_deleted=False)
        .order_by("-created_at", "-id")
    )
    if unread_only:
        qs = qs.filter(is_read=False)
    paginator = DefaultNotificationPageNumberPagination()
    page = paginator.paginate_queryset(qs, request)
    return paginator.get_paginated_response(present_notifications(page, request.user))


@api_view(["GET"])
def notifications_unread_count(request):
    if not request.user.is_authenticated:
        return Response({"count": 0, "sseEnabled": False})
    cnt = Notification.objects.filter(recipient=request.user, is_read=False, is_deleted=False).count()
    return Response({"count": cnt, "sseEnabled": sse_enabled(request)})


class MarkReadSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


@api_view(["POST"])
def notifications_mark_read(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    serializer = MarkReadSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    nid = serializer.validated_data["id"]
    changed = Notification.objects.filter(
        recipient=request.user, id=nid, is_deleted=False, is_read=False
    ).update(is_read=True)
    if changed:
        publish_unread_on_commit(request.user.pk)
    return Response({"success": True})


@api_view(["POST"])
def notifications_mark_all_read(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    changed = Notification.objects.filter(recipient=request.user, is_read=False, is_deleted=False).update(is_read=True)
    if changed:
        publish_unread_on_commit(request.user.pk)
    return Response({"success": True, "unread": 0})


@api_view(["POST"])
def notifications_delete_read(request):
    if not request.user.is_authenticated:
        return Response({"message": "Not authenticated"}, status=status.HTTP_401_UNAUTHORIZED)
    Notification.objects.filter(recipient=request.user, is_read=True, is_deleted=False).update(is_deleted=True)
    return Response({"success": True})


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def notifications_sse_status(request):
    return Response({"sseEnabled": sse_enabled(request)})


@sync_to_async
def stream_unread(user, session_key):
    """Read an authorized count in one query, without holding a DB socket while idle.

    Django's database session is deleted on logout or session rotation. A
    password reset also invalidates the old credentials, even before expiry.
    """
    session = Session.objects.filter(session_key=session_key, expire_date__gt=Now())
    unread = Q(received_notifications__is_read=False, received_notifications__is_deleted=False)
    try:
        state = (
            get_user_model().objects.filter(Exists(session), pk=user.pk, is_active=True)
            .exclude(profile__is_account_active=False)
            .annotate(unread=FilteredRelation("received_notifications", condition=unread))
            .values("pk", "password").annotate(total=Count("unread")).order_by("pk").first()
        )
        if state is None or state["password"] != user.password:
            return None
        return state["total"]
    finally:
        close_old_connections()


@require_GET
async def notifications_stream(request: HttpRequest):
    if not sse_enabled(request):
        return HttpResponse("SSE is disabled on this server", status=503)
    user = await request.auser()
    if not user.is_authenticated:
        return HttpResponse("Unauthorized", status=401)

    raw_id = request.headers.get("Last-Event-ID") or request.GET.get("lastEventId")
    try:
        last_id = int(raw_id) if raw_id else None
    except ValueError:
        return HttpResponse("Invalid event ID", status=400)

    count = partial(stream_unread, user, request.session.session_key)
    stream = subscribe_async(str(user.pk), last_id, count)
    response = StreamingHttpResponse(stream, content_type="text/event-stream")
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response["X-Accel-Buffering"] = "no"
    return response
