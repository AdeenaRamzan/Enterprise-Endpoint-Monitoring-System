"""
cm-helper: CyberMonitor User Session Helper.

Runs in the interactive user session. Handles:
- Screen capture (screenshots)
- Active window / idle tracking
- Browser history, USB, file activity telemetry
- Remote control session hosting
- Tray icon (mandatory visible monitoring indicator)
- IPC communication with cm-service

In dev mode (--dev), runs alongside cm-service in a single process.
"""

import sys
import threading


class HelperCore:
    """Core helper logic, usable both from the service launcher and in dev mode.

    The helper connects to the service via IPC (socket in dev, named pipe
    when installed) and receives policy updates. It runs the user-visible
    monitoring tasks: capture, telemetry, tray icon.
    """

    def __init__(self, config: dict, ipc_port: int = 0, dev_mode: bool = False):
        self.config = config
        self.ipc_port = ipc_port
        self.dev_mode = dev_mode
        self.running = False
        self._ipc_client = None
        self._tray_thread: threading.Thread | None = None
        self._current_policy: dict = {}

    def start(self) -> None:
        self.running = True
        print(f"[cm-helper] Starting (dev={self.dev_mode})")

        # Connect to service via IPC
        self._connect_ipc()

        # Start tray icon (mandatory visible indicator)
        self._start_tray_icon()

        # Notify service we're ready
        if self._ipc_client and self._ipc_client.connected:
            from ipc import IPCMessage

            self._ipc_client.send(IPCMessage("helper_ready", {
                "pid": __import__("os").getpid(),
                "session": _get_session_id(),
            }))

    def _connect_ipc(self) -> None:
        """Connect to the cm-service IPC server."""
        try:
            from ipc import SocketIPCClient

            self._ipc_client = SocketIPCClient(port=self.ipc_port)
            if self._ipc_client.connect(timeout=5.0):
                print(f"[cm-helper] Connected to service IPC on port {self.ipc_port}")
                self._ipc_client.start_receiving(self._handle_ipc_message)
            else:
                print("[cm-helper] Could not connect to service IPC (will retry)")
        except Exception as e:
            print(f"[cm-helper] IPC connection error: {e}")

    def _handle_ipc_message(self, msg) -> None:
        """Process messages from cm-service."""
        if msg.type == "policy_update":
            self._current_policy = msg.payload
            print(f"[cm-helper] Policy updated: {list(msg.payload.keys())}")
            self._apply_policy(msg.payload)
        elif msg.type == "shutdown":
            print("[cm-helper] Received shutdown from service")
            self.stop()

    def _apply_policy(self, policy: dict) -> None:
        """Apply policy changes without restart."""
        # Update screenshot interval, feature toggles, etc.
        if "screenshot_interval" in policy:
            self.config["screenshot_interval_seconds"] = policy["screenshot_interval"]
        if "idle_threshold" in policy:
            self.config["idle_threshold_seconds"] = policy["idle_threshold"]
        print(f"[cm-helper] Policy applied: interval={policy.get('screenshot_interval')}s")

    def _start_tray_icon(self) -> None:
        """Start the mandatory visible tray icon."""
        if sys.platform != "win32":
            print("[cm-helper] Tray icon skipped (non-Windows)")
            return
        try:
            from tray_icon import start_tray_icon

            self._tray_thread = threading.Thread(
                target=start_tray_icon,
                args=(self.config, self._current_policy),
                daemon=True,
                name="cm-helper-tray",
            )
            self._tray_thread.start()
            print("[cm-helper] Tray icon started")
        except ImportError:
            print("[cm-helper] Tray icon module not available")
        except Exception as e:
            print(f"[cm-helper] Tray icon start failed: {e}")

    def send_telemetry(self, event_type: str, data: dict) -> None:
        """Send telemetry event to service via IPC."""
        if self._ipc_client and self._ipc_client.connected:
            from ipc import IPCMessage

            self._ipc_client.send(IPCMessage("telemetry", {
                "event_type": event_type,
                **data,
            }))

    def stop(self) -> None:
        print("[cm-helper] Stopping")
        self.running = False
        if self._ipc_client:
            self._ipc_client.close()


def _get_session_id() -> int:
    """Get the current Windows session ID."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        return ctypes.windll.kernel32.WTSGetActiveConsoleSessionId()
    except Exception:
        return 0
