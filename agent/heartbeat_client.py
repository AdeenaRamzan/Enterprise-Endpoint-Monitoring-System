"""
Sends {employee_id, status, active_app} over the backend's
/ws/agent_heartbeat WebSocket every heartbeat_interval_seconds.
Runs in its own thread so it doesn't block the screenshot loop.

Enhanced with:
  - Idle state transition detection (5-minute threshold): emits
    {msg_type: "idle_state_change"} only when state transitions
    between active<->idle, not on every heartbeat.
  - Active window capture (every 60 seconds): emits
    {msg_type: "app_window"} with the current foreground window title.
  - Backward-compatible heartbeat: existing {employee_id, status,
    active_app} payload now includes msg_type: "heartbeat".
"""

import asyncio
import json
import threading
import time
from datetime import datetime, timezone

import websockets

from idle_tracking import (
    get_idle_seconds_safe,
    get_status,
    get_active_window_title_safe,
    IDLE_STATE_THRESHOLD_SECONDS_DEFAULT,
)


def _ws_url_from_http(backend_url: str) -> str:
    return backend_url.replace("https://", "wss://").replace("http://", "ws://") + "/ws/agent_heartbeat"


def _utc_now_iso() -> str:
    """ISO 8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


async def _heartbeat_loop(
    employee_id: str,
    backend_url: str,
    interval_seconds: int,
    idle_threshold_seconds: int,
    idle_state_threshold_seconds: int,
    window_poll_interval_seconds: int,
):
    ws_url = _ws_url_from_http(backend_url)

    # State tracking across reconnections
    previous_idle_state: str | None = None  # "idle" | "active" | None (unknown)
    last_window_poll: float = 0.0

    while True:
        try:
            async with websockets.connect(ws_url) as ws:
                while True:
                    now = time.time()
                    idle_seconds = get_idle_seconds_safe()
                    status = "idle" if idle_seconds >= idle_threshold_seconds else "active"
                    active_app = get_active_window_title_safe()

                    # --- 1. Standard heartbeat (every interval_seconds) ---
                    await ws.send(json.dumps({
                        "msg_type": "heartbeat",
                        "employee_id": employee_id,
                        "status": status,
                        "active_app": active_app,
                    }))

                    # --- 2. Idle state transition detection (5-min threshold) ---
                    current_idle_state = (
                        "idle" if idle_seconds >= idle_state_threshold_seconds else "active"
                    )
                    if previous_idle_state is not None and current_idle_state != previous_idle_state:
                        # State has transitioned — emit the change event
                        await ws.send(json.dumps({
                            "msg_type": "idle_state_change",
                            "employee_id": employee_id,
                            "state": current_idle_state,
                            "timestamp": _utc_now_iso(),
                            "idle_seconds": round(idle_seconds, 2),
                        }))
                        print(
                            f"[heartbeat] idle state transition: "
                            f"{previous_idle_state} -> {current_idle_state} "
                            f"(idle {idle_seconds:.0f}s)"
                        )
                    previous_idle_state = current_idle_state

                    # --- 3. Active window capture (every window_poll_interval_seconds) ---
                    if now - last_window_poll >= window_poll_interval_seconds:
                        window_title = get_active_window_title_safe()
                        if window_title:  # don't send empty titles
                            await ws.send(json.dumps({
                                "msg_type": "app_window",
                                "employee_id": employee_id,
                                "window_title": window_title,
                                "timestamp": _utc_now_iso(),
                            }))
                        last_window_poll = now

                    await asyncio.sleep(interval_seconds)

        except Exception as e:
            print(f"[heartbeat] connection lost ({e}), retrying in 5s")
            await asyncio.sleep(5)


def start_heartbeat_thread(
    employee_id: str,
    backend_url: str,
    interval_seconds: int = 7,
    idle_threshold_seconds: int = 60,
    idle_state_threshold_seconds: int = IDLE_STATE_THRESHOLD_SECONDS_DEFAULT,
    window_poll_interval_seconds: int = 60,
) -> threading.Thread:
    def _run():
        asyncio.run(_heartbeat_loop(
            employee_id,
            backend_url,
            interval_seconds,
            idle_threshold_seconds,
            idle_state_threshold_seconds,
            window_poll_interval_seconds,
        ))

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t
