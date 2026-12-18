"""Per-recipient unread counts over Redis pub/sub with Last-Event-ID replay."""
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import lru_cache

import redis
import redis.asyncio as redis_async
from django.conf import settings


def _options():
    return {
        "decode_responses": True,
        "socket_timeout": settings.NOTIFICATIONS_REDIS_SOCKET_TIMEOUT,
        "socket_connect_timeout": settings.NOTIFICATIONS_REDIS_SOCKET_CONNECT_TIMEOUT,
        "health_check_interval": settings.NOTIFICATIONS_REDIS_HEALTH_CHECK_INTERVAL,
    }


@lru_cache(maxsize=1)
def _publisher(url: str) -> redis.Redis:
    return redis.Redis.from_url(url, **_options())


# Allocate the ID and publish together. Otherwise concurrent publishers can
# deliver a later ID first and make Last-Event-ID skip unread events.
_PUBLISH = """
local id = redis.call('INCR', KEYS[1])
local event = '{"id":' .. id .. ',"payload":' .. ARGV[1] .. '}'
redis.call('ZADD', KEYS[2], id, event)
redis.call('ZREMRANGEBYRANK', KEYS[2], 0, -tonumber(ARGV[2]) - 1)
redis.call('PUBLISH', ARGV[3], event)
"""


def publish(user_id: str, msg: dict) -> None:
    client = _publisher(settings.NOTIFICATIONS_REDIS_URL)
    client.eval(
        _PUBLISH, 2,
        settings.NOTIFICATIONS_REDIS_SEQ_PREFIX + user_id,
        settings.NOTIFICATIONS_REDIS_BACKLOG_PREFIX + user_id,
        json.dumps(msg, ensure_ascii=False),
        settings.NOTIFICATIONS_REDIS_BACKLOG_SIZE,
        settings.NOTIFICATIONS_REDIS_CHANNEL_PREFIX + user_id,
    )


def _event(raw: str) -> tuple[int, str]:
    event = json.loads(raw)
    event_id = event.pop("id")
    # Older envelopes stored the payload fields alongside the ID.
    payload = event.get("payload", event)
    return event_id, f"id: {event_id}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def subscribe_async(
    user_id: str,
    last_event_id: int | None,
    unread_count: Callable[[], Awaitable[int | None]],
) -> AsyncIterator[str]:
    """Subscribe before replay so events arriving during catch-up are not lost."""
    async with redis_async.from_url(settings.NOTIFICATIONS_REDIS_URL, **_options()) as client:
        async with client.pubsub() as channel:
            await channel.subscribe(settings.NOTIFICATIONS_REDIS_CHANNEL_PREFIX + user_id)
            await channel.get_message(timeout=settings.NOTIFICATIONS_REDIS_SOCKET_TIMEOUT)  # subscription ack
            history = []
            if last_event_id is not None:
                backlog = settings.NOTIFICATIONS_REDIS_BACKLOG_PREFIX + user_id
                history = await client.zrangebyscore(backlog, f"({last_event_id}", "+inf")

            # Snapshot after reading history; later publishes are already queued.
            count = await unread_count()
            if count is None:
                return
            replayed = 0
            for raw in history:
                replayed, event = _event(raw)
                yield event

            # The database is authoritative even when older events have expired.
            yield f'data: {{"type": "notification", "unreadCount": {count}}}\n\n'

            while True:
                message = await channel.get_message(
                    ignore_subscribe_messages=True, timeout=settings.NOTIFICATIONS_SSE_KEEPALIVE_SECONDS
                )
                if message is None:
                    yield ": keep-alive\n\n"
                    continue
                event_id = json.loads(message["data"])["id"]
                if event_id <= replayed:
                    continue
                # Treat a live event as a change signal. Sessions can end and
                # simultaneous publishers may have counted before another commit.
                count = await unread_count()
                if count is None:
                    return
                replayed = event_id
                yield f'id: {event_id}\ndata: {{"type": "notification", "unreadCount": {count}}}\n\n'
