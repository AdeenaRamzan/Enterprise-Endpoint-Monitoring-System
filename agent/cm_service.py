"""
cm-service: CyberMonitor Windows Service.

Runs as SYSTEM. Handles:
- Server connection, agent auth (enrollment + JWT refresh)
- Heartbeat relay
- Policy pull and push to helper via IPC
- Offline telemetry queue flush
- Watchdog: launches/restarts cm-helper in the active user session
- Auto-update checks (Phase 3)

In dev mode (--dev), the service role runs in-process alongside
the helper role — see agent.py main().

Requires pywin32 (win32serviceutil) for actual service install.
Falls back gracefully when pywin32 is unavailable (e.g. Linux CI).
"""

import json
import os
import sys
import threading
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Optional pywin32 imports — graceful fallback for non-Windows / dev / CI
# ---------------------------------------------------------------------------
_HAS_WIN32 = False
try:
    if sys.platform == "win32":
        import servicemanager
        import win32event
        import win32service
        import win32serviceutil
        _HAS_WIN32 = True
except ImportError:
    pass


# Service constants
SERVICE_NAME = "CyberMonitorSvc"
SERVICE_DISPLAY = "CyberMonitor Agent Service"
SERVICE_DESCRIPTION = (
    "CyberMonitor endpoint monitoring service. "
    "Maintains server connection, relays telemetry, and manages the user-session helper."
)
HELPER_RESTART_BACKOFF_BASE = 2.0
HELPER_RESTART_BACKOFF_MAX = 60.0
HEARTBEAT_INTERVAL = 15  # seconds


class ServiceCore:
    """Core service logic, usable both as a Windows service and in dev mode.

    Responsibilities:
    - Start IPC server (named pipe on Windows, socket fallback)
    - Launch cm-helper in the active session (or in-process for dev)
    - Run heartbeat loop with backoff + jitter
    - Pull policy from server and push to helper
    - Flush offline queue on reconnect
    """

    def __init__(self, config: dict, dev_mode: bool = False):
        self.config = config
        self.dev_mode = dev_mode
        self.running = False
        self._ipc_server = None
        self._helper_thread: threading.Thread | None = None
        self._helper_backoff = HELPER_RESTART_BACKOFF_BASE

    def start(self) -> None:
        self.running = True
        print(f"[cm-service] Starting (dev={self.dev_mode})")

        # Start IPC server
        from ipc import SocketIPCServer

        self._ipc_server = SocketIPCServer(
            port=self.config.get("ipc_port", 0),
        )
        self._ipc_server.start(on_message=self._handle_ipc_message)
        actual_port = self._ipc_server.port
        print(f"[cm-service] IPC server listening on port {actual_port}")

        # In dev mode, launch helper in-process (threaded)
        if self.dev_mode:
            self._start_helper_inprocess()

    def _handle_ipc_message(self, msg, server, client_sock) -> None:
        """Process messages from cm-helper."""
        from ipc import IPCMessage

        if msg.type == "helper_ready":
            print("[cm-service] Helper connected and ready")
            # Send current policy
            policy = self._get_current_policy()
            server.send_to_client(
                client_sock,
                IPCMessage("policy_update", policy),
            )
        elif msg.type == "telemetry":
            # Forward telemetry to server (or queue if offline)
            self._forward_telemetry(msg.payload)
        elif msg.type == "status_report":
            print(f"[cm-service] Helper status: {msg.payload}")

    def _get_current_policy(self) -> dict:
        """Return the current agent policy (from server or cached)."""
        return {
            "screenshot_interval": self.config.get("screenshot_interval_seconds", 10),
            "heartbeat_interval": self.config.get("heartbeat_interval_seconds", 15),
            "idle_threshold": self.config.get("idle_threshold_seconds", 60),
            "features": {
                "screenshots": True,
                "activity_monitor": True,
                "remote_control": True,
            },
        }

    def _forward_telemetry(self, payload: dict) -> None:
        """Forward telemetry event to the server, or queue offline."""
        # In full implementation, this sends to the server HTTP API
        # and falls back to the offline queue on failure.
        pass

    def _start_helper_inprocess(self) -> None:
        """Dev mode: run the helper role in a background thread."""
        def _run_helper():
            try:
                from cm_helper import HelperCore

                helper = HelperCore(
                    config=self.config,
                    ipc_port=self._ipc_server.port if self._ipc_server else 0,
                    dev_mode=True,
                )
                helper.start()
                # Block until stopped
                while self.running and helper.running:
                    time.sleep(1)
            except Exception as e:
                print(f"[cm-service] Helper thread error: {e}")

        self._helper_thread = threading.Thread(
            target=_run_helper, daemon=True, name="cm-helper-dev",
        )
        self._helper_thread.start()

    def stop(self) -> None:
        print("[cm-service] Stopping")
        self.running = False
        if self._ipc_server:
            self._ipc_server.stop()


# ---------------------------------------------------------------------------
# Windows Service wrapper (only defined when pywin32 is available)
# ---------------------------------------------------------------------------
if _HAS_WIN32:
    class CyberMonitorService(win32serviceutil.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = SERVICE_DISPLAY
        _svc_description_ = SERVICE_DESCRIPTION

        def __init__(self, args):
            win32serviceutil.ServiceFramework.__init__(self, args)
            self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)
            self._core: ServiceCore | None = None

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            if self._core:
                self._core.stop()
            win32event.SetEvent(self.hWaitStop)

        def SvcDoRun(self):
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, ""),
            )
            # Load config
            config_path = Path(os.environ.get(
                "PROGRAMDATA", r"C:\ProgramData"
            )) / "CyberMonitor" / "config.json"
            config = {}
            if config_path.exists():
                with open(config_path, encoding="utf-8") as f:
                    config = json.load(f)

            self._core = ServiceCore(config=config, dev_mode=False)
            self._core.start()

            # Wait until stop signal
            win32event.WaitForSingleObject(self.hWaitStop, win32event.INFINITE)

        def SvcSessionChange(self, session_id, event_type):
            """Handle session events (logon, logoff, lock, unlock)."""
            # SESSION_CHANGE events for helper lifecycle management
            print(f"[cm-service] Session change: session={session_id}, event={event_type}")


def install_service():
    """Install CyberMonitor as a Windows service (requires admin)."""
    if not _HAS_WIN32:
        print("[cm-service] pywin32 not available — cannot install service.")
        print("[cm-service] Install with: pip install pywin32")
        return False
    try:
        win32serviceutil.InstallService(
            CyberMonitorService._svc_name_,
            CyberMonitorService._svc_display_name_,
            startType=win32service.SERVICE_AUTO_START,
        )
        return True
    except Exception as e:
        print(f"[cm-service] Service install failed (needs admin): {e}")
        return False


def run_service():
    """Entry point when run as a Windows service."""
    if not _HAS_WIN32:
        print("[cm-service] Cannot run as service without pywin32.")
        return
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(CyberMonitorService)
    servicemanager.StartServiceCtrlDispatcher()
