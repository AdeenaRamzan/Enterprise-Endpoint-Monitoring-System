import asyncio
import json

from fastapi import WebSocket
from presence import PRESENCE_CHANNEL, r


class ConsoleConnectionManager:
    """Tracks connected console WebSocket clients and fans out presence updates."""

    def __init__(self):
        self.active: set[WebSocket] = set()
        self._pubsub_task = None

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket):
        self.active.discard(ws)

    async def broadcast(self, message: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def start_redis_listener(self):
        """Subscribes to Redis presence_updates and rebroadcasts to all consoles."""
        from presence import _use_redis
        if not _use_redis or r is None:
            print("[ws] Skipping Redis presence listener (using in-memory mode)")
            return
        try:
            pubsub = r.pubsub()
            pubsub.subscribe(PRESENCE_CHANNEL)
            loop = asyncio.get_event_loop()

            def _reader():
                for message in pubsub.listen():
                    if message["type"] == "message":
                        asyncio.run_coroutine_threadsafe(
                            self.broadcast(json.loads(message["data"])), loop
                        )

            loop.run_in_executor(None, _reader)
        except Exception as e:
            print(f"[ws] Redis listener disabled: {e}")


console_manager = ConsoleConnectionManager()


class RemoteSessionManager:
    """
    Relays screen frames from an agent to whichever console started the
    session, and input/blank-screen commands from console -> agent.
    One active session per employee_id at a time.
    """

    def __init__(self):
        self.agent_sockets: dict[str, WebSocket] = {}
        self.console_sockets: dict[str, WebSocket] = {}

    async def register_agent(self, employee_id: str, ws: WebSocket):
        await ws.accept()
        self.agent_sockets[employee_id] = ws

    async def register_console(self, employee_id: str, ws: WebSocket):
        await ws.accept()
        self.console_sockets[employee_id] = ws

    def unregister_agent(self, employee_id: str):
        self.agent_sockets.pop(employee_id, None)

    def unregister_console(self, employee_id: str):
        self.console_sockets.pop(employee_id, None)

    async def frame_to_console(self, employee_id: str, frame_bytes: bytes):
        ws = self.console_sockets.get(employee_id)
        if ws:
            await ws.send_bytes(frame_bytes)

    async def command_to_agent(self, employee_id: str, command: dict):
        ws = self.agent_sockets.get(employee_id)
        if ws:
            try:
                await ws.send_json(command)
            except Exception as e:
                print(f"[remote] failed to deliver command to agent {employee_id}: {e}")
                self.agent_sockets.pop(employee_id, None)


remote_manager = RemoteSessionManager()


class AgentConnectionManager:
    """Tracks active agent WebSocket connections by agent_id so that revoking
    an agent can immediately drop all its open sockets (Phase 1.3 / Phase 2)."""

    def __init__(self):
        self.connections: dict[str, set[WebSocket]] = {}

    def register(self, agent_id: str, ws: WebSocket):
        if agent_id not in self.connections:
            self.connections[agent_id] = set()
        self.connections[agent_id].add(ws)

    def unregister(self, agent_id: str, ws: WebSocket):
        if agent_id in self.connections:
            self.connections[agent_id].discard(ws)
            if not self.connections[agent_id]:
                self.connections.pop(agent_id, None)

    async def drop_agent(self, agent_id: str, code: int = 1008):
        """Immediately disconnect all open WebSockets for this agent_id."""
        sockets = list(self.connections.get(agent_id, set()))
        for ws in sockets:
            try:
                await ws.close(code=code)
            except Exception:
                pass
            self.unregister(agent_id, ws)


agent_manager = AgentConnectionManager()
