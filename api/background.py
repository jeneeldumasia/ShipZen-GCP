"""Loops the API runs for its whole lifetime (started in main.lifespan)."""
import asyncio
import logging
import os

from psycopg2.extras import DictCursor

from auth import evict_user_token_cache
from database import get_connection
from platform_clients import _aioredis_client, get_redis
from pushes import start_pending_pushes_once

logger = logging.getLogger('api')


def _relay_outbox_once() -> int:
    """Move up to 10 outbox rows to Redis. Blocking I/O, so run it in a thread."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=DictCursor) as cur:
            cur.execute("""
                SELECT * FROM outbox_events
                ORDER BY id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 10;
            """)
            events = cur.fetchall()
            if events:
                r = get_redis()
                pipe = r.pipeline()
                for event in events:
                    pipe.xadd(event['stream_name'], event['payload'], maxlen=10000)
                pipe.execute()

                ids = tuple(event['id'] for event in events)
                cur.execute("DELETE FROM outbox_events WHERE id IN %s;", (ids,))
            conn.commit()
            return len(events)


async def outbox_relay():
    """Continuously poll the outbox_events table and forward to Redis.

    The DB and Redis calls are synchronous; running them directly in this
    coroutine froze the event loop (every websocket, SSE stream and async
    request on the replica) for the duration of each poll.
    """
    while True:
        try:
            moved = await asyncio.to_thread(_relay_outbox_once)
        except Exception as e:
            logger.error(f"Outbox relay error: {e}")
            await asyncio.sleep(5)
            continue
        if not moved:
            await asyncio.sleep(1)

async def pending_push_starter():
    """Deploy pushes that arrived during a deployment once it has finished
    (pushes.py). Checks every few seconds; the query is cheap when empty."""
    while True:
        try:
            await asyncio.to_thread(start_pending_pushes_once)
        except Exception as e:
            logger.error(f"Pending push starter error: {e}")
        await asyncio.sleep(5)


async def cache_eviction_listener():
    """Listen for cross-replica cache eviction events."""
    while True:
        pubsub = _aioredis_client.pubsub()
        try:
            await pubsub.subscribe("shipzen:events:cache_evict")
            async for message in pubsub.listen():
                if message["type"] == "message":
                    user_id = message["data"].decode("utf-8") if isinstance(message["data"], bytes) else message["data"]
                    evict_user_token_cache(user_id)
        except Exception as e:
            logger.error(f"Cache eviction listener error: {e}")
            await asyncio.sleep(5)
        finally:
            # Give the connection back before retrying; otherwise every Redis
            # hiccup left one more open pubsub connection behind.
            try:
                await pubsub.aclose()
            except Exception:
                pass


# The build-logs bucket deletes objects after this many days (lifecycle rule in
# terraform/main.tf). Build rows older than that point at nothing, so they go
# too, and the UI only offers logs it can still show.
BUILD_LOG_DAYS = int(os.getenv("BUILD_LOG_DAYS", "30"))


def _forget_expired_build_logs_once() -> int:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM builds WHERE started_at < NOW() - make_interval(days => %s);",
                        (BUILD_LOG_DAYS,))
            deleted = cur.rowcount
        conn.commit()
    return deleted


async def build_log_retention():
    """Once an hour, drop build records whose stored log has expired."""
    while True:
        try:
            deleted = await asyncio.to_thread(_forget_expired_build_logs_once)
            if deleted:
                logger.info(f"Removed {deleted} build record(s) older than {BUILD_LOG_DAYS} days.")
        except Exception as e:
            logger.error(f"Build log retention error: {e}")
        await asyncio.sleep(3600)
