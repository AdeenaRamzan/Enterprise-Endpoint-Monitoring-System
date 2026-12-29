"""
Offline Telemetry Queue.

SQLite-backed ring buffer for telemetry events when the server is unreachable.
Flushes in order on reconnect.

Constraints:
- Maximum 200 MB storage (configurable).
- Oldest-first eviction when the cap is hit.
- Thread-safe (single writer, via Python's sqlite3 module with WAL mode).
"""

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_MAX_SIZE_BYTES = 200 * 1024 * 1024  # 200 MB
DEFAULT_DB_PATH = os.path.join(
    os.environ.get("PROGRAMDATA", "."), "CyberMonitor", "offline_queue.db"
)
EVICTION_BATCH = 50  # Delete this many oldest rows per eviction pass


class OfflineQueue:
    """SQLite-backed offline telemetry queue with size-capped ring buffer."""

    def __init__(
        self,
        db_path: str | None = None,
        max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
    ):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.max_size_bytes = max_size_bytes
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

        # Ensure directory exists
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                size_bytes INTEGER NOT NULL
            )
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_queue_created ON queue (created_at)
        """)
        self._conn.commit()

    def enqueue(self, event_type: str, payload: dict[str, Any]) -> bool:
        """Add a telemetry event to the queue. Returns True on success."""
        data = json.dumps(payload)
        size = len(data.encode("utf-8"))
        now = datetime.now(UTC).isoformat()

        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO queue (event_type, payload, created_at, size_bytes) VALUES (?, ?, ?, ?)",
                    (event_type, data, now, size),
                )
                self._conn.commit()
                self._evict_if_needed()
                return True
            except Exception as e:
                print(f"[offline-queue] Enqueue error: {e}")
                return False

    def dequeue(self, limit: int = 100) -> list[dict[str, Any]]:
        """Retrieve and remove the oldest `limit` events (FIFO). Returns list of dicts."""
        with self._lock:
            try:
                cursor = self._conn.execute(
                    "SELECT id, event_type, payload, created_at FROM queue ORDER BY id ASC LIMIT ?",
                    (limit,),
                )
                rows = cursor.fetchall()
                if not rows:
                    return []

                results = []
                ids = []
                for row in rows:
                    ids.append(row[0])
                    results.append({
                        "id": row[0],
                        "event_type": row[1],
                        "payload": json.loads(row[2]),
                        "created_at": row[3],
                    })

                # Delete dequeued rows
                placeholders = ",".join("?" for _ in ids)
                self._conn.execute(
                    f"DELETE FROM queue WHERE id IN ({placeholders})",  # noqa: S608
                    ids,
                )
                self._conn.commit()
                return results
            except Exception as e:
                print(f"[offline-queue] Dequeue error: {e}")
                return []

    def peek(self, limit: int = 10) -> list[dict[str, Any]]:
        """Preview the oldest events without removing them."""
        with self._lock:
            cursor = self._conn.execute(
                "SELECT id, event_type, payload, created_at FROM queue ORDER BY id ASC LIMIT ?",
                (limit,),
            )
            return [
                {
                    "id": r[0],
                    "event_type": r[1],
                    "payload": json.loads(r[2]),
                    "created_at": r[3],
                }
                for r in cursor.fetchall()
            ]

    def count(self) -> int:
        """Number of events in the queue."""
        with self._lock:
            cursor = self._conn.execute("SELECT COUNT(*) FROM queue")
            return cursor.fetchone()[0]

    def total_size_bytes(self) -> int:
        """Total payload size in bytes."""
        with self._lock:
            cursor = self._conn.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM queue")
            return cursor.fetchone()[0]

    def _evict_if_needed(self) -> None:
        """Evict oldest entries if total size exceeds max_size_bytes."""
        while True:
            cursor = self._conn.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM queue")
            total = cursor.fetchone()[0]
            if total <= self.max_size_bytes:
                break

            # Delete oldest batch
            cursor = self._conn.execute(
                "SELECT id FROM queue ORDER BY id ASC LIMIT ?",
                (EVICTION_BATCH,),
            )
            ids = [r[0] for r in cursor.fetchall()]
            if not ids:
                break

            placeholders = ",".join("?" for _ in ids)
            self._conn.execute(
                f"DELETE FROM queue WHERE id IN ({placeholders})",  # noqa: S608
                ids,
            )
            self._conn.commit()
            evicted = len(ids)
            print(f"[offline-queue] Evicted {evicted} oldest events (size cap)")

    def clear(self) -> None:
        """Remove all events."""
        with self._lock:
            self._conn.execute("DELETE FROM queue")
            self._conn.commit()

    def close(self) -> None:
        """Close the database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None


def flush_queue_to_server(
    queue: OfflineQueue,
    send_fn,
    batch_size: int = 50,
) -> int:
    """Flush queued events to the server using `send_fn(event_type, payload)`.
    Returns the number of successfully sent events.

    If send_fn raises, we stop flushing (server probably went offline again)
    and the remaining events stay in the queue.
    """
    total_sent = 0
    while True:
        batch = queue.dequeue(limit=batch_size)
        if not batch:
            break
        for event in batch:
            try:
                send_fn(event["event_type"], event["payload"])
                total_sent += 1
            except Exception as e:
                # Re-queue the failed event and stop
                queue.enqueue(event["event_type"], event["payload"])
                print(f"[offline-queue] Flush stopped after {total_sent} events: {e}")
                return total_sent
    if total_sent:
        print(f"[offline-queue] Flushed {total_sent} events to server")
    return total_sent
