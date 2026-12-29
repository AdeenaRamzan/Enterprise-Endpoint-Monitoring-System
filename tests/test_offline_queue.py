"""Tests for agent/offline_queue.py: enqueue, dequeue, eviction, flush."""
import sys
from pathlib import Path

import pytest

_AGENT = Path(__file__).resolve().parents[1] / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))

from offline_queue import OfflineQueue, flush_queue_to_server  # noqa: E402


@pytest.fixture()
def queue(tmp_path):
    db_path = str(tmp_path / "test_queue.db")
    q = OfflineQueue(db_path=db_path, max_size_bytes=10_000)
    yield q
    q.close()


def test_enqueue_dequeue(queue):
    assert queue.count() == 0
    queue.enqueue("heartbeat", {"status": "active"})
    queue.enqueue("screenshot", {"path": "/tmp/shot.png"})
    assert queue.count() == 2

    items = queue.dequeue(limit=1)
    assert len(items) == 1
    assert items[0]["event_type"] == "heartbeat"
    assert items[0]["payload"]["status"] == "active"
    assert queue.count() == 1

    items = queue.dequeue(limit=10)
    assert len(items) == 1
    assert items[0]["event_type"] == "screenshot"
    assert queue.count() == 0


def test_peek_does_not_remove(queue):
    queue.enqueue("test", {"key": "val"})
    peeked = queue.peek(limit=5)
    assert len(peeked) == 1
    assert queue.count() == 1  # Not removed


def test_fifo_order(queue):
    for i in range(5):
        queue.enqueue("event", {"seq": i})

    items = queue.dequeue(limit=5)
    assert [it["payload"]["seq"] for it in items] == [0, 1, 2, 3, 4]


def test_eviction_on_size_cap(queue):
    """When total size exceeds max_size_bytes, oldest entries are evicted."""
    # Each payload is ~30 bytes JSON, max is 10_000 bytes
    # Fill well over the cap
    for i in range(500):
        queue.enqueue("bulk", {"i": i, "data": "x" * 50})

    total = queue.total_size_bytes()
    assert total <= queue.max_size_bytes
    # Some entries should have been evicted
    assert queue.count() < 500


def test_clear(queue):
    for i in range(10):
        queue.enqueue("evt", {"i": i})
    assert queue.count() == 10
    queue.clear()
    assert queue.count() == 0


def test_flush_to_server(queue):
    for i in range(5):
        queue.enqueue("evt", {"i": i})

    sent = []

    def send_fn(event_type, payload):
        sent.append((event_type, payload))

    flushed = flush_queue_to_server(queue, send_fn, batch_size=3)
    assert flushed == 5
    assert queue.count() == 0
    assert len(sent) == 5
    assert sent[0][1]["i"] == 0  # FIFO order


def test_flush_stops_on_error(queue):
    for i in range(5):
        queue.enqueue("evt", {"i": i})

    call_count = 0

    def send_fn(event_type, payload):
        nonlocal call_count
        call_count += 1
        if call_count == 3:
            raise ConnectionError("Server down")

    flushed = flush_queue_to_server(queue, send_fn, batch_size=10)
    assert flushed == 2  # Only 2 succeeded before error
    # Remaining events should still be in queue (3rd was re-queued + 4th, 5th)
    assert queue.count() >= 1
