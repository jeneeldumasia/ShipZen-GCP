"""The API's outbox relay against a real Postgres and Redis (needs Docker).

A deploy request writes a row to outbox_events in the same transaction as the
deployment, and the relay later copies it to the Redis stream the worker
reads. These tests pin down what that guarantee rests on: rows go out in
order and are then deleted, at most 10 per pass, nothing is lost when Redis
is down, and two API replicas never send the same row.
"""
import asyncio
import json
import os
import uuid

import psycopg2
import pytest
import redis

from _component import load
from _docker import is_docker_running

pytestmark = pytest.mark.skipif(not is_docker_running(), reason="Docker daemon is not running")


def _connect():
    return psycopg2.connect(os.environ["DATABASE_URL"])


@pytest.fixture
def relay(postgres_container, redis_container, monkeypatch):
    api = load("api")
    g = api.outbox_relay.__globals__  # api/background.py's namespace
    r = redis.Redis(host=redis_container.get_container_host_ip(),
                    port=int(redis_container.get_exposed_port(6379)), decode_responses=True)
    monkeypatch.setitem(g, "get_connection", _connect)
    monkeypatch.setitem(g, "get_redis", lambda: r)
    stream = f"deploys-{uuid.uuid4().hex[:8]}"
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE outbox_events RESTART IDENTITY")
    yield g, r, stream
    r.delete(stream)
    r.close()


def _add_events(stream, n):
    with _connect() as conn, conn.cursor() as cur:
        for i in range(n):
            cur.execute(
                "INSERT INTO outbox_events (stream_name, event_type, payload) VALUES (%s, 'deploy', %s)",
                (stream, json.dumps({"deployment_id": f"dep-{i}", "project_id": "p1"})))


def _outbox_count():
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM outbox_events")
        return cur.fetchone()[0]


def test_events_reach_the_stream_in_order_and_leave_the_outbox(relay):
    g, r, stream = relay
    _add_events(stream, 3)

    assert g["_relay_outbox_once"]() == 3

    entries = r.xrange(stream)
    assert [fields["deployment_id"] for _, fields in entries] == ["dep-0", "dep-1", "dep-2"]
    assert entries[0][1] == {"deployment_id": "dep-0", "project_id": "p1"}
    assert _outbox_count() == 0
    assert g["_relay_outbox_once"]() == 0


def test_one_pass_moves_at_most_ten(relay):
    g, r, stream = relay
    _add_events(stream, 12)

    assert g["_relay_outbox_once"]() == 10
    assert r.xlen(stream) == 10
    assert _outbox_count() == 2
    assert g["_relay_outbox_once"]() == 2
    assert r.xlen(stream) == 12


def test_rows_stay_when_redis_is_down(relay):
    g, r, stream = relay
    _add_events(stream, 2)
    down = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)
    g["get_redis"] = lambda: down

    with pytest.raises(redis.exceptions.ConnectionError):
        g["_relay_outbox_once"]()
    assert _outbox_count() == 2

    g["get_redis"] = lambda: r  # Redis is back: nothing was lost
    assert g["_relay_outbox_once"]() == 2
    assert r.xlen(stream) == 2


def test_rows_another_replica_is_sending_are_skipped(relay):
    g, r, stream = relay
    _add_events(stream, 2)
    other = _connect()
    try:
        with other.cursor() as cur:  # another replica is mid-relay on the first row
            cur.execute("SELECT id FROM outbox_events ORDER BY id LIMIT 1 FOR UPDATE")
        assert g["_relay_outbox_once"]() == 1
        assert [f["deployment_id"] for _, f in r.xrange(stream)] == ["dep-1"]
    finally:
        other.rollback()
        other.close()
    assert g["_relay_outbox_once"]() == 1
    assert r.xlen(stream) == 2


def test_the_loop_keeps_going_after_an_error(relay, monkeypatch):
    g, _, _ = relay
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database restarting")
        return 0

    async def fast_sleep(_seconds):
        if len(calls) >= 3:
            raise asyncio.CancelledError

    monkeypatch.setitem(g, "_relay_outbox_once", flaky)
    monkeypatch.setattr(g["asyncio"], "sleep", fast_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(g["outbox_relay"]())
    assert len(calls) == 3


def test_a_cache_eviction_event_reaches_this_replica(relay, redis_container, monkeypatch):
    import redis.asyncio as aioredis
    g, _, _ = relay
    evicted = []
    monkeypatch.setitem(g, "evict_user_token_cache", evicted.append)

    async def scenario():
        client = aioredis.Redis(host=redis_container.get_container_host_ip(),
                                port=int(redis_container.get_exposed_port(6379)))
        monkeypatch.setitem(g, "_aioredis_client", client)
        task = asyncio.create_task(g["cache_eviction_listener"]())
        try:
            for _ in range(50):  # wait until the listener has subscribed
                if (await client.pubsub_numsub("shipzen:events:cache_evict"))[0][1]:
                    break
                await asyncio.sleep(0.05)
            await client.publish("shipzen:events:cache_evict", "user-42")
            for _ in range(50):
                if evicted:
                    break
                await asyncio.sleep(0.05)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            # The listener closed its pubsub connection on the way out.
            assert (await client.pubsub_numsub("shipzen:events:cache_evict"))[0][1] == 0
            await client.aclose()

    asyncio.run(scenario())
    assert evicted == ["user-42"]
