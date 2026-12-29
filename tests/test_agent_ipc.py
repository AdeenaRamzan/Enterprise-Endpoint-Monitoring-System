"""Unit tests for agent/ipc.py: message protocol, framing, socket & named pipe transports."""
import os
import sys
import time
from pathlib import Path

import pytest

_AGENT = Path(__file__).resolve().parents[1] / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))

from ipc import (  # noqa: E402
    IPC_VERSION,
    IPCMessage,
    SocketIPCClient,
    SocketIPCServer,
    create_ipc_client,
    create_ipc_server,
)


def test_ipc_message_envelope():
    msg = IPCMessage("test_type", {"key": "val"})
    assert msg.version == IPC_VERSION
    assert msg.type == "test_type"
    assert msg.payload == {"key": "val"}
    assert msg.id is not None
    assert msg.reply_to is None

    # Serialization roundtrip
    raw = msg.to_bytes()
    # 4 byte header + payload
    assert len(raw) > 4
    restored = IPCMessage.from_bytes(raw[4:])
    assert restored.version == msg.version
    assert restored.type == msg.type
    assert restored.payload == msg.payload
    assert restored.id == msg.id


def test_ipc_message_validation():
    # Unsupported version raises
    with pytest.raises(ValueError, match="Unsupported IPC protocol version"):
        IPCMessage.from_dict({"v": 999, "type": "ping", "payload": {}})

    # Missing type raises
    with pytest.raises(ValueError, match="missing required 'type'"):
        IPCMessage.from_dict({"v": 1, "type": "", "payload": {}})

    # Non-dict payload raises
    with pytest.raises(ValueError, match="'payload' must be a dictionary"):
        IPCMessage.from_dict({"v": 1, "type": "ping", "payload": "not-a-dict"})


def test_ipc_message_reply():
    msg = IPCMessage("ping", {"ts": 123})
    reply = msg.create_reply("pong", {"ts": 124})
    assert reply.type == "pong"
    assert reply.reply_to == msg.id
    assert reply.id != msg.id


def test_socket_ipc_roundtrip():
    received = []

    def on_server_msg(msg, server, client_sock):
        received.append(msg)
        if msg.type == "ping":
            server.send_to_client(client_sock, msg.create_reply("pong", {"echo": True}))

    server = SocketIPCServer(port=0)
    server.start(on_message=on_server_msg)

    client = SocketIPCClient(port=server.port)
    client_received = []
    assert client.connect(timeout=3.0) is True

    client.start_receiving(lambda m: client_received.append(m))

    client.send(IPCMessage("ping", {"msg": "hello"}))

    # Wait for exchange
    for _ in range(50):
        if client_received:
            break
        time.sleep(0.05)

    assert len(received) == 1
    assert received[0].type == "ping"
    assert received[0].payload == {"msg": "hello"}

    assert len(client_received) == 1
    assert client_received[0].type == "pong"
    assert client_received[0].reply_to == received[0].id

    client.close()
    server.stop()


@pytest.mark.skipif(
    sys.platform != "win32" or os.getenv("CI") or os.getenv("SANDBOX"),
    reason="Named pipes need a real Windows session (hangs in CI/sandbox)",
)
def test_named_pipe_roundtrip():
    import uuid

    from ipc import NamedPipeIPCClient, NamedPipeIPCServer

    test_pipe = rf"\\.\pipe\CyberMonitorIPC_Test_{uuid.uuid4().hex[:8]}"

    received = []

    def on_server_msg(msg, server, handle):
        received.append(msg)
        if msg.type == "ping":
            server.send_to_client(handle, msg.create_reply("pong", {"status": "ok"}))

    server = NamedPipeIPCServer(pipe_name=test_pipe)
    server.start(on_message=on_server_msg)

    client = NamedPipeIPCClient(pipe_name=test_pipe)
    client_received = []

    assert client.connect(timeout=5.0) is True
    client.start_receiving(lambda m: client_received.append(m))

    client.send(IPCMessage("ping", {"data": "test_pipe"}))

    for _ in range(50):
        if client_received:
            break
        time.sleep(0.05)

    assert len(received) == 1
    assert received[0].payload == {"data": "test_pipe"}
    assert len(client_received) == 1
    assert client_received[0].type == "pong"

    client.close()
    server.stop()


def test_create_ipc_helpers():
    # Force socket transport for cross-platform helper test
    server = create_ipc_server(session_id=999, force_socket=True, socket_port=0)
    assert isinstance(server, SocketIPCServer)
    server.start()

    client = create_ipc_client(session_id=999, force_socket=True, socket_port=server.port)
    assert isinstance(client, SocketIPCClient)
    assert client.connect(timeout=2.0) is True

    client.close()
    server.stop()
