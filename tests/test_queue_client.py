"""The worker's Redis Streams queue against a real Redis (needs Docker).

Covers what the worker relies on: the consumer group is created once, a message
is delivered to one consumer and stays pending until acked, a failed message
moves to the dead-letter stream and leaves the pending list, a message left
pending by a crashed worker is reclaimed, and the queue gauges follow the
stream.
"""
import uuid

import pytest
import redis

from _component import load
from _docker import is_docker_running

pytestmark = pytest.mark.skipif(not is_docker_running(), reason="Docker daemon is not running")


@pytest.fixture
def queue(redis_container, monkeypatch):
    main = load("worker")
    # One stream per test so tests don't see each other's messages.
    monkeypatch.setattr(main.config, "REDIS_HOST", redis_container.get_container_host_ip())
    monkeypatch.setattr(main.config, "REDIS_PORT", int(redis_container.get_exposed_port(6379)))
    monkeypatch.setattr(main.config, "STREAM_NAME", f"deploys-{uuid.uuid4().hex[:8]}")
    monkeypatch.setattr(main.config, "CONSUMER_NAME", "worker-a")
    q = main.QueueClient()
    yield q
    q.r.delete(q.stream, q.dlq_stream)


def _gauges(q):
    g = q.update_metrics.__globals__
    return {
        "in_flight": g["shipzen_messages_in_flight"]._value.get(),
        "waiting": g["shipzen_queue_depth"]._value.get(),
        "dlq": g["shipzen_dlq_depth"]._value.get(),
    }


def _pending_ids(q):
    return [p["message_id"] for p in q.r.xpending_range(q.stream, q.group, "-", "+", 100)]


def test_creating_the_group_twice_is_fine(queue):
    # A restarted worker runs _ensure_group again: BUSYGROUP must be ignored.
    queue._ensure_group()
    groups = queue.r.xinfo_groups(queue.stream)
    assert [g["name"] for g in groups] == [queue.group]


def test_other_group_errors_are_raised(queue):
    queue.r.delete(queue.stream)
    queue.r.set(queue.stream, "not a stream")
    with pytest.raises(redis.exceptions.ResponseError):
        queue._ensure_group()


def test_message_stays_pending_until_acked(queue):
    msg_id = queue.r.xadd(queue.stream, {"deployment_id": "dep-1"})

    [[stream, messages]] = queue.get_messages(count=1, block_ms=100)
    assert stream == queue.stream
    assert messages == [(msg_id, {"deployment_id": "dep-1"})]
    assert _pending_ids(queue) == [msg_id]
    assert _gauges(queue)["in_flight"] == 1

    queue.ack_message(msg_id)
    assert _pending_ids(queue) == []
    # Nothing new to deliver: an empty read, and the gauges come back to zero.
    assert queue.get_messages(count=1, block_ms=100) == []
    assert _gauges(queue) == {"in_flight": 0, "waiting": 0, "dlq": 0}


def test_failed_message_moves_to_dlq(queue):
    msg_id = queue.r.xadd(queue.stream, {"deployment_id": "dep-2"})
    queue.get_messages(count=1, block_ms=100)

    queue.add_to_dlq(msg_id, {"deployment_id": "dep-2", "error": "build failed"})

    assert _pending_ids(queue) == []
    dlq = queue.r.xrange(queue.dlq_stream)
    assert [fields for _, fields in dlq] == [{"deployment_id": "dep-2", "error": "build failed"}]
    queue.update_metrics()
    assert _gauges(queue)["dlq"] == 1


def test_waiting_messages_are_counted(queue):
    for n in range(3):
        queue.r.xadd(queue.stream, {"deployment_id": f"dep-{n}"})
    queue.update_metrics()
    assert _gauges(queue)["waiting"] == 3


def test_messages_left_by_a_crashed_worker_are_reclaimed(queue, monkeypatch):
    ids = [queue.r.xadd(queue.stream, {"deployment_id": f"dep-{n}"}) for n in range(3)]
    # Another worker read them and died without acking.
    queue.r.xreadgroup(queue.group, "worker-dead", {queue.stream: ">"}, count=3)

    # Not stale yet: nothing is taken from a worker that may still be busy.
    assert queue.recover_pending_messages() == []

    main = load("worker")
    monkeypatch.setattr(main.config, "PENDING_MESSAGE_TIMEOUT_MS", 0)
    claimed = queue.recover_pending_messages()

    assert [msg_id for msg_id, _ in claimed] == ids
    owners = {p["consumer"] for p in queue.r.xpending_range(queue.stream, queue.group, "-", "+", 100)}
    assert owners == {"worker-a"}


def test_reclaim_follows_the_cursor_past_one_batch(queue, monkeypatch):
    # XAUTOCLAIM returns at most 100 per call; the loop must keep going.
    pipe = queue.r.pipeline()
    for n in range(150):
        pipe.xadd(queue.stream, {"n": str(n)})
    pipe.execute()
    queue.r.xreadgroup(queue.group, "worker-dead", {queue.stream: ">"}, count=200)

    main = load("worker")
    monkeypatch.setattr(main.config, "PENDING_MESSAGE_TIMEOUT_MS", 0)
    assert len(queue.recover_pending_messages()) == 150


def test_metrics_failure_is_logged_not_raised(queue, caplog):
    queue.r.delete(queue.stream)  # XINFO GROUPS on a missing key errors
    queue.update_metrics()
    assert "queue metrics" in caplog.text
