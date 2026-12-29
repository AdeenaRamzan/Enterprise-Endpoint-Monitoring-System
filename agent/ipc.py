"""
CyberMonitor Inter-Process Communication (IPC).
Connects cm-service (running as SYSTEM) and cm-helper (running in the user session).

Features:
- Windows Named Pipe implementation with explicit ACL (SYSTEM + Authenticated Users).
- Loopback Socket fallback for non-Windows systems (Linux CI) and unit testing.
- 4-byte big-endian length-prefixed framing.
- Versioned JSON envelope: { v: 1, type: str, id: str, reply_to: str|None, payload: dict }.
"""

import json
import os
import socket
import struct
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

# Protocol version
IPC_VERSION = 1

DEFAULT_PIPE_PREFIX = r"\\.\pipe\CyberMonitorIPC_"


class IPCMessage:
    """Versioned JSON message envelope for CyberMonitor IPC."""

    def __init__(
        self,
        msg_type: str,
        payload: dict[str, Any] | None = None,
        msg_id: str | None = None,
        reply_to: str | None = None,
        version: int = IPC_VERSION,
    ):
        self.version = version
        self.type = msg_type
        self.payload = payload if payload is not None else {}
        self.id = msg_id or str(uuid.uuid4())
        self.reply_to = reply_to

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.version,
            "type": self.type,
            "id": self.id,
            "reply_to": self.reply_to,
            "payload": self.payload,
        }

    def to_bytes(self) -> bytes:
        data = json.dumps(self.to_dict()).encode("utf-8")
        # 4-byte length prefix (big-endian)
        header = struct.pack("!I", len(data))
        return header + data

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "IPCMessage":
        v = d.get("v", 1)
        if v != IPC_VERSION:
            raise ValueError(f"Unsupported IPC protocol version: {v}")
        msg_type = d.get("type")
        if not msg_type or not isinstance(msg_type, str):
            raise ValueError("IPC message missing required 'type' string")
        payload = d.get("payload", {})
        if not isinstance(payload, dict):
            raise ValueError("IPC message 'payload' must be a dictionary")
        return cls(
            msg_type=msg_type,
            payload=payload,
            msg_id=d.get("id"),
            reply_to=d.get("reply_to"),
            version=v,
        )

    @classmethod
    def from_bytes(cls, raw: bytes) -> "IPCMessage":
        d = json.loads(raw.decode("utf-8"))
        return cls.from_dict(d)

    def create_reply(self, msg_type: str, payload: dict[str, Any] | None = None) -> "IPCMessage":
        return IPCMessage(
            msg_type=msg_type,
            payload=payload,
            reply_to=self.id,
        )

    def __repr__(self) -> str:
        return f"<IPCMessage type={self.type!r} id={self.id[:8]} v={self.version}>"


def _read_exact(sock_or_handle, num_bytes: int, is_socket: bool = True) -> bytes:
    """Reads exactly num_bytes from a socket or file handle."""
    buf = bytearray()
    while len(buf) < num_bytes:
        if is_socket:
            chunk = sock_or_handle.recv(num_bytes - len(buf))
            if not chunk:
                raise ConnectionError("Connection closed while reading")
            buf.extend(chunk)
        else:
            import win32file

            hr, chunk = win32file.ReadFile(sock_or_handle, num_bytes - len(buf))
            if hr != 0 or not chunk:
                raise ConnectionError(f"Named pipe read error (hr={hr})")
            buf.extend(chunk)
    return bytes(buf)


def _read_framed_message(sock_or_handle, is_socket: bool = True) -> IPCMessage | None:
    """Reads a 4-byte length prefix followed by JSON payload."""
    try:
        header = _read_exact(sock_or_handle, 4, is_socket=is_socket)
    except ConnectionError:
        return None
    except Exception:
        return None

    (length,) = struct.unpack("!I", header)
    if length > 16 * 1024 * 1024:  # 16 MB sanity cap
        raise ValueError(f"IPC frame size {length} exceeds maximum safety limit")

    data = _read_exact(sock_or_handle, length, is_socket=is_socket)
    return IPCMessage.from_bytes(data)


def _write_framed_message(sock_or_handle, msg: IPCMessage, is_socket: bool = True) -> None:
    data = msg.to_bytes()
    if is_socket:
        sock_or_handle.sendall(data)
    else:
        import win32file

        win32file.WriteFile(sock_or_handle, data)


# ==============================================================================
# Socket-based IPC (Cross-platform & Testing)
# ==============================================================================

class SocketIPCServer:
    """Localhost TCP socket IPC server."""

    def __init__(self, port: int = 0, host: str = "127.0.0.1"):
        self.host = host
        self.requested_port = port
        self.port = 0
        self.running = False
        self._server_sock: socket.socket | None = None
        self._clients: list[socket.socket] = []
        self._client_lock = threading.Lock()
        self._message_handler: Callable[[IPCMessage, SocketIPCServer, socket.socket], None] | None = None
        self._thread: threading.Thread | None = None

    def start(self, on_message: Callable[[IPCMessage, "SocketIPCServer", socket.socket], None] | None = None) -> None:
        self._message_handler = on_message
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind((self.host, self.requested_port))
        self.port = self._server_sock.getsockname()[1]
        self._server_sock.listen(5)
        self.running = True

        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="SocketIPCServer")
        self._thread.start()

    def _accept_loop(self) -> None:
        while self.running and self._server_sock:
            try:
                client_sock, _ = self._server_sock.accept()
                with self._client_lock:
                    self._clients.append(client_sock)
                t = threading.Thread(
                    target=self._client_handler,
                    args=(client_sock,),
                    daemon=True,
                    name=f"SocketClientHandler-{client_sock.fileno()}",
                )
                t.start()
            except Exception:
                if not self.running:
                    break

    def _client_handler(self, client_sock: socket.socket) -> None:
        while self.running:
            try:
                msg = _read_framed_message(client_sock, is_socket=True)
                if msg is None:
                    break
                if self._message_handler:
                    self._message_handler(msg, self, client_sock)
            except Exception:
                break
        with self._client_lock:
            if client_sock in self._clients:
                self._clients.remove(client_sock)
        try:
            client_sock.close()
        except Exception:
            pass

    def send_to_client(self, client_sock: socket.socket, msg: IPCMessage) -> None:
        _write_framed_message(client_sock, msg, is_socket=True)

    def broadcast(self, msg: IPCMessage) -> None:
        with self._client_lock:
            clients = list(self._clients)
        for c in clients:
            try:
                self.send_to_client(c, msg)
            except Exception:
                pass

    def stop(self) -> None:
        self.running = False
        with self._client_lock:
            for c in self._clients:
                try:
                    c.close()
                except Exception:
                    pass
            self._clients.clear()
        if self._server_sock:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None


class SocketIPCClient:
    """Localhost TCP socket IPC client."""

    def __init__(self, port: int, host: str = "127.0.0.1"):
        self.host = host
        self.port = port
        self.sock: socket.socket | None = None
        self.connected = False
        self._message_handler: Callable[[IPCMessage], None] | None = None
        self._read_thread: threading.Thread | None = None

    def connect(self, timeout: float = 5.0) -> bool:
        start_time = time.time()
        while time.time() - start_time < timeout:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(timeout)
                s.connect((self.host, self.port))
                s.settimeout(None)
                self.sock = s
                self.connected = True
                return True
            except (ConnectionRefusedError, OSError):
                time.sleep(0.1)
        return False

    def start_receiving(self, on_message: Callable[[IPCMessage], None]) -> None:
        self._message_handler = on_message
        self._read_thread = threading.Thread(target=self._recv_loop, daemon=True, name="SocketIPCClientRecv")
        self._read_thread.start()

    def _recv_loop(self) -> None:
        while self.connected and self.sock:
            try:
                msg = _read_framed_message(self.sock, is_socket=True)
                if msg is None:
                    break
                if self._message_handler:
                    self._message_handler(msg)
            except Exception:
                break
        self.connected = False

    def send(self, msg: IPCMessage) -> None:
        if not self.connected or not self.sock:
            raise ConnectionError("Client is not connected")
        _write_framed_message(self.sock, msg, is_socket=True)

    def close(self) -> None:
        self.connected = False
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None


# ==============================================================================
# Windows Named Pipe IPC
# ==============================================================================

def _create_pipe_security_attributes():
    """Creates a SECURITY_ATTRIBUTES structure granting SYSTEM and
    Authenticated Users full read/write, while preventing remote access."""
    import ntsecuritycon
    import win32security

    sa = win32security.SECURITY_ATTRIBUTES()
    sa.bInheritHandle = False

    sd = win32security.SECURITY_DESCRIPTOR()
    # Create DACL
    dacl = win32security.ACL()

    # SYSTEM: Full Control
    system_sid = win32security.CreateWellKnownSid(win32security.WinLocalSystemSid)
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.GENERIC_ALL, system_sid)

    # Administrators: Full Control
    admins_sid = win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid)
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.GENERIC_ALL, admins_sid)

    # Authenticated Users (local interactive user session): Read + Write
    auth_users_sid = win32security.CreateWellKnownSid(win32security.WinAuthenticatedUserSid)
    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION,
        ntsecuritycon.GENERIC_READ | ntsecuritycon.GENERIC_WRITE,
        auth_users_sid,
    )

    sd.SetSecurityDescriptorDacl(1, dacl, 0)
    sa.SECURITY_DESCRIPTOR = sd
    return sa


class NamedPipeIPCServer:
    """Windows Named Pipe server."""

    def __init__(self, pipe_name: str):
        self.pipe_name = pipe_name
        self.running = False
        self._pipe_handle = None
        self._message_handler: Callable[[IPCMessage, NamedPipeIPCServer, Any], None] | None = None
        self._thread: threading.Thread | None = None

    def start(self, on_message: Callable[[IPCMessage, "NamedPipeIPCServer", Any], None] | None = None) -> None:
        self._message_handler = on_message
        self.running = True
        self._thread = threading.Thread(target=self._server_loop, daemon=True, name="NamedPipeServer")
        self._thread.start()

    def _server_loop(self) -> None:
        import win32file
        import win32pipe

        while self.running:
            try:
                sa = _create_pipe_security_attributes()
                # Create the named pipe instance
                pipe_handle = win32pipe.CreateNamedPipe(
                    self.pipe_name,
                    win32pipe.PIPE_ACCESS_DUPLEX,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT,
                    win32pipe.PIPE_UNLIMITED_INSTANCES,
                    65536,  # out buffer size
                    65536,  # in buffer size
                    5000,   # default timeout ms
                    sa,
                )
                self._pipe_handle = pipe_handle

                # Wait for client connection
                win32pipe.ConnectNamedPipe(pipe_handle, None)

                # Read messages until client disconnects
                while self.running:
                    msg = _read_framed_message(pipe_handle, is_socket=False)
                    if msg is None:
                        break
                    if self._message_handler:
                        self._message_handler(msg, self, pipe_handle)

                # Disconnect and close handle
                try:
                    win32pipe.DisconnectNamedPipe(pipe_handle)
                    win32file.CloseHandle(pipe_handle)
                except Exception:
                    pass
            except Exception:
                if not self.running:
                    break
                time.sleep(0.5)

    def send_to_client(self, handle, msg: IPCMessage) -> None:
        _write_framed_message(handle, msg, is_socket=False)

    def stop(self) -> None:
        self.running = False
        if self._pipe_handle:
            try:
                import win32file

                win32file.CloseHandle(self._pipe_handle)
            except Exception:
                pass
            self._pipe_handle = None


class NamedPipeIPCClient:
    """Windows Named Pipe client."""

    def __init__(self, pipe_name: str):
        self.pipe_name = pipe_name
        self.pipe_handle = None
        self.connected = False
        self._message_handler: Callable[[IPCMessage], None] | None = None
        self._thread: threading.Thread | None = None

    def connect(self, timeout: float = 5.0) -> bool:
        import win32file
        import win32pipe

        start_time = time.time()
        while time.time() - start_time < timeout:
            try:
                win32pipe.WaitNamedPipe(self.pipe_name, int(timeout * 1000))
                handle = win32file.CreateFile(
                    self.pipe_name,
                    win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                    0,  # no sharing
                    None,  # default security
                    win32file.OPEN_EXISTING,
                    0,  # default attributes
                    None,
                )
                self.pipe_handle = handle
                self.connected = True
                return True
            except Exception:
                time.sleep(0.1)
        return False

    def start_receiving(self, on_message: Callable[[IPCMessage], None]) -> None:
        self._message_handler = on_message
        self._thread = threading.Thread(target=self._recv_loop, daemon=True, name="NamedPipeClientRecv")
        self._thread.start()

    def _recv_loop(self) -> None:
        while self.connected and self.pipe_handle:
            try:
                msg = _read_framed_message(self.pipe_handle, is_socket=False)
                if msg is None:
                    break
                if self._message_handler:
                    self._message_handler(msg)
            except Exception:
                break
        self.connected = False

    def send(self, msg: IPCMessage) -> None:
        if not self.connected or not self.pipe_handle:
            raise ConnectionError("Named pipe client is not connected")
        _write_framed_message(self.pipe_handle, msg, is_socket=False)

    def close(self) -> None:
        self.connected = False
        if self.pipe_handle:
            try:
                import win32file

                win32file.CloseHandle(self.pipe_handle)
            except Exception:
                pass
            self.pipe_handle = None


# ==============================================================================
# Helper Factory
# ==============================================================================

def get_pipe_name_for_session(session_id: int | str = 0) -> str:
    """Returns the standardized named pipe path for a given session."""
    return f"{DEFAULT_PIPE_PREFIX}{session_id}"


def create_ipc_server(
    session_id: int | str = 0,
    force_socket: bool = False,
    socket_port: int = 0,
) -> Any:
    """Creates an IPC server using Named Pipe on Windows (or Socket fallback/test)."""
    if sys.platform == "win32" and not force_socket and not os.getenv("CM_FORCE_SOCKET_IPC"):
        pipe_name = get_pipe_name_for_session(session_id)
        return NamedPipeIPCServer(pipe_name)
    return SocketIPCServer(port=socket_port)


def create_ipc_client(
    session_id: int | str = 0,
    force_socket: bool = False,
    socket_port: int = 0,
) -> Any:
    """Creates an IPC client matching the server transport."""
    if sys.platform == "win32" and not force_socket and not os.getenv("CM_FORCE_SOCKET_IPC"):
        pipe_name = get_pipe_name_for_session(session_id)
        return NamedPipeIPCClient(pipe_name)
    return SocketIPCClient(port=socket_port)
