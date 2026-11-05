"""
Full agent: consent gate -> heartbeat thread + remote-session thread +
screenshot loop.

Compiles via PyInstaller into a standalone .exe with zero external dependencies.
All server endpoints and configurations are hardcoded constants.
"""

import argparse
import asyncio
import ctypes
import os
import socket
import sys
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

import mss
import mss.tools
import requests
from activity_monitor import ScreenshotBoost, start_activity_monitor_threads
from heartbeat_client import start_heartbeat_thread
from remote_control import BlankScreenController, run_remote_session

# ==============================================================
# SERVER ENDPOINTS & CONSTANTS
# ==============================================================
# Defaults can be overridden at runtime by CLI (--server) or the
# CM_SERVER_URL env var; installed agents get this from installer config.
# Phase 1 replaces this with pydantic config + CA pinning.
SERVER_IP = "192.168.100.13"
BACKEND_HTTP_URL = f"http://{SERVER_IP}:8000"
BACKEND_WS_URL = f"ws://{SERVER_IP}:8000/ws/agent_heartbeat"

# Dev mode runs the agent as a plain console process with no persistence
# (no startup registry key, no service), for local testing against a
# server on localhost. Toggled by --dev.
DEV_MODE = False

# TLS CA pinning (Phase 1.2). When the server URL is https, the agent must be
# given the private CA cert and its pinned fingerprint; it then verifies only
# against that CA. VERIFY is what we pass to requests' ``verify=``:
#   - a CA file path (https, pinned),
#   - True (https with system trust — not used on-prem but allowed), or
#   - None/True default. For http (dev) TLS is not used.
CA_CERT_PATH: str | None = None
CA_FINGERPRINT: str | None = None
VERIFY = True  # value passed to requests verify=


def configure_server(server_url: str) -> None:
    """Point the agent at a different server at runtime.

    Rewrites the module-level HTTP/WS URLs from a single base URL such as
    ``http://localhost:8000``. Trailing slashes are tolerated.
    """
    global BACKEND_HTTP_URL, BACKEND_WS_URL, SERVER_IP
    base = server_url.rstrip("/")
    BACKEND_HTTP_URL = base
    # ws(s)://host:port/ws/agent_heartbeat derived from the http(s) base
    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
    BACKEND_WS_URL = f"{ws_base}/ws/agent_heartbeat"
    # Keep SERVER_IP roughly meaningful for any log lines that use it
    SERVER_IP = base.split("://", 1)[-1].split(":", 1)[0]

EMPLOYEE_ID = socket.gethostname()
POLICY_VERSION = "v1.0"
AGENT_VERSION = "1.0.0"
SCREENSHOT_INTERVAL_SECONDS = 10
BOOSTED_SCREENSHOT_INTERVAL_SECONDS = 3
HEARTBEAT_INTERVAL_SECONDS = 7
IDLE_THRESHOLD_SECONDS = 60
IDLE_STATE_THRESHOLD_SECONDS = 300
WINDOW_POLL_INTERVAL_SECONDS = 60
DELETE_AFTER_UPLOAD = True

# Path resolution for executable vs dev mode
if getattr(sys, "frozen", False):
    EXE_DIR = Path(sys.executable).parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", str(EXE_DIR)))
else:
    EXE_DIR = Path(__file__).parent
    BUNDLE_DIR = Path(__file__).parent

CONSENT_MARKER = EXE_DIR / ".consent_given"
LOCAL_SCREENSHOT_DIR = EXE_DIR / "screenshots"


def show_consent_dialog() -> bool:
    """Displays a mandatory consent dialog upon first launch.
    Brings window to top and falls back to native Windows MessageBox if Tkinter fails."""
    if CONSENT_MARKER.exists():
        return True

    try:
        accepted = {"value": False}
        root = tk.Tk()
        root.title("Monitoring Consent Required")
        root.geometry("520x440")
        root.resizable(False, False)
        
        # Bring to front
        root.lift()
        root.attributes("-topmost", True)
        root.after_idle(root.attributes, "-topmost", False)
        root.focus_force()

        message = (
            "This computer will be monitored by the IT department:\n\n"
            "  •  A screenshot is captured every 10 seconds (more often\n"
            "     briefly while a messaging app like WhatsApp is in focus)\n"
            "  •  Active / idle time is tracked\n"
            "  •  Browser history, USB drive connections, file activity in\n"
            "     Desktop/Documents/Downloads, and use of flagged apps are\n"
            "     logged\n"
            "  •  IT may start a remote screen view or remote control\n"
            "     session for support, with a visible on-screen indicator\n"
            "  •  Every access to your data by IT/managers is logged\n\n"
            "You must click \"I Accept\" to continue installation. If you\n"
            "click Decline, installation will stop and nothing will be\n"
            "monitored on this machine."
        )
        tk.Label(root, text=message, justify="left", wraplength=480, padx=20, pady=20).pack()

        def open_policy():
            policy_path = (BUNDLE_DIR / "monitoring_policy.txt").resolve()
            if policy_path.exists():
                webbrowser.open(f"file://{policy_path}")

        tk.Button(root, text="View full company monitoring policy", command=open_policy).pack(pady=(0, 10))

        def on_accept():
            accepted["value"] = True
            root.destroy()

        def on_decline():
            accepted["value"] = False
            root.destroy()

        btn_frame = tk.Frame(root)
        btn_frame.pack(pady=10)
        tk.Button(btn_frame, text="Decline", width=15, command=on_decline).pack(side="left", padx=10)
        tk.Button(btn_frame, text="I Accept", width=15, command=on_accept, bg="#2e7d32", fg="white").pack(side="left", padx=10)

        root.protocol("WM_DELETE_WINDOW", on_decline)
        root.mainloop()
        return accepted["value"]
    except Exception:
        # Fallback to native Win32 dialog if Tkinter encounters display issues
        if sys.platform == "win32":
            res = ctypes.windll.user32.MessageBoxW(
                0,
                "This computer will be monitored by the IT department:\n\n"
                "• Screenshots, window titles, idle time, and activity logs will be recorded.\n"
                "• All access to monitored data is strictly audited.\n\n"
                "Do you accept and consent to IT monitoring on this computer?",
                "Monitoring Consent Required",
                0x24 | 0x10000,  # MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND
            )
            return res == 6  # IDYES = 6
        return False


def add_to_startup(app_name: str = "SentinelX_Agent"):
    """Register the executable in the Windows Registry Run key for the current user.
    Ensures the agent launches silently on every user login."""
    if sys.platform != "win32":
        return
    try:
        import winreg
        if getattr(sys, "frozen", False):
            exe_path = f'"{sys.executable}"'
        else:
            exe_path = f'"{sys.executable}" "{Path(__file__).resolve()}"'

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        with key:
            winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, exe_path)
    except Exception:
        pass


def log_consent_to_backend():
    """Reports consent to the backend. Retries in background if backend is temporarily unreachable."""
    while True:
        try:
            resp = requests.post(
                f"{BACKEND_HTTP_URL}/consent",
                data={
                    "employee_id": EMPLOYEE_ID,
                    "hostname": socket.gethostname(),
                    "policy_version": POLICY_VERSION,
                },
                timeout=10,
                verify=VERIFY,
            )
            resp.raise_for_status()
            CONSENT_MARKER.write_text(resp.json()["accepted_at"])
            break
        except requests.exceptions.RequestException as e:
            print(f"[agent] Connecting to {BACKEND_HTTP_URL}: {e}. Retrying in 5s...")
            time.sleep(5)


def start_remote_session_thread(ssl_context=None, token_provider=None):
    blank_controller = BlankScreenController()

    def _run():
        asyncio.run(run_remote_session(
            EMPLOYEE_ID,
            BACKEND_HTTP_URL,
            blank_controller,
            ssl_context=ssl_context,
            token_provider=token_provider,
        ))

    threading.Thread(target=_run, daemon=True).start()


def capture_and_upload_loop(screenshot_boost: ScreenshotBoost = None):
    local_dir = Path(LOCAL_SCREENSHOT_DIR)
    local_dir.mkdir(parents=True, exist_ok=True)
    print(f"[agent] monitoring active for {EMPLOYEE_ID}. Backend: {BACKEND_HTTP_URL}")

    while True:
        try:
            with mss.mss() as sct:
                monitor = sct.monitors[0]
                while True:
                    captured_at = datetime.utcnow().isoformat()
                    safe_ts = captured_at.replace(":", "-")
                    local_path = local_dir / f"{safe_ts}.png"

                    try:
                        img = sct.grab(monitor)
                        mss.tools.to_png(img.rgb, img.size, output=str(local_path))

                        with open(local_path, "rb") as f:
                            resp = requests.post(
                                f"{BACKEND_HTTP_URL}/upload_screenshot",
                                data={"employee_id": EMPLOYEE_ID, "captured_at": captured_at},
                                files={"file": (local_path.name, f, "image/png")},
                                timeout=15,
                                verify=VERIFY,
                            )
                        if resp.status_code == 200 and DELETE_AFTER_UPLOAD:
                            local_path.unlink(missing_ok=True)
                        else:
                            print(f"[agent] upload failed ({resp.status_code}), keeping local copy")
                    except requests.RequestException as e:
                        print(f"[agent] backend unreachable, keeping local copy: {e}")
                    except Exception as capture_err:
                        # Handles lock screen, display sleep, or resolution changes without crashing
                        print(f"[agent] screen capture paused (display sleeping or locked): {capture_err}")

                    interval = (
                        BOOSTED_SCREENSHOT_INTERVAL_SECONDS
                        if (screenshot_boost and screenshot_boost.is_active())
                        else SCREENSHOT_INTERVAL_SECONDS
                    )
                    time.sleep(interval)
        except Exception as e:
            # Recreate mss instance if display context reset (e.g. waking from sleep)
            print(f"[agent] display context reset ({e}). Re-initializing in 5s...")
            time.sleep(5)


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="Cyber Monitor endpoint agent.",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="Run as a plain console process: no startup registry key, "
        "no service, point at a localhost server. For testing only.",
    )
    parser.add_argument(
        "--server",
        metavar="URL",
        default=os.getenv("CM_SERVER_URL"),
        help="Server base URL, e.g. http://localhost:8000 "
        "(overrides the built-in default; also CM_SERVER_URL).",
    )
    parser.add_argument(
        "--cacert",
        metavar="PATH",
        default=os.getenv("CM_CA_CERT"),
        help="Path to the pinned CA certificate (required for https servers; "
        "also CM_CA_CERT).",
    )
    parser.add_argument(
        "--cafp",
        metavar="sha256:...",
        default=os.getenv("CM_CA_FP"),
        help="Pinned CA SHA-256 fingerprint from tools/gen_certs.py "
        "(required for https servers; also CM_CA_FP).",
    )
    parser.add_argument(
        "--token",
        metavar="ENROLL_TOKEN",
        default=os.getenv("CM_ENROLL_TOKEN"),
        help="One-time enrollment token (first run only; also CM_ENROLL_TOKEN). "
        "Ignored once the agent is already enrolled.",
    )
    return parser.parse_args(argv)


def ensure_enrolled_and_auth(enroll_token: str | None):
    """Enroll on first run and return (token_provider, ssl_context) for the
    heartbeat WebSocket (Phase 1.3). Returns (None, None) if the agent cannot
    authenticate yet (no credentials and no token) — monitoring threads still
    start, but the authenticated WebSocket will be refused until enrolled."""
    try:
        import enrollment
    except ImportError:
        print("[agent] enrollment module unavailable; running without agent auth.")
        return None, None

    ssl_context = None
    if BACKEND_HTTP_URL.lower().startswith("https://"):
        from tls_pin import make_ssl_context
        ssl_context = make_ssl_context(CA_CERT_PATH, CA_FINGERPRINT)

    if not enrollment.is_enrolled():
        if not enroll_token:
            print("[agent] Not enrolled and no --token given; the server will "
                  "reject the authenticated heartbeat until this agent enrolls.")
            return None, ssl_context
        try:
            agent_id = enrollment.enroll(
                BACKEND_HTTP_URL, enroll_token,
                hostname=EMPLOYEE_ID,
                os_version=_os_version(),
                agent_version=AGENT_VERSION,
                verify=VERIFY,
            )
            print(f"[agent] Enrolled as {agent_id}")
        except Exception as e:
            print(f"[agent] Enrollment failed: {e}")
            return None, ssl_context

    def token_provider():
        return enrollment.get_jwt(BACKEND_HTTP_URL, verify=VERIFY)

    return token_provider, ssl_context


def _os_version() -> str:
    try:
        import platform
        return platform.platform()
    except Exception:
        return ""


def setup_tls_pinning() -> None:
    """Validate and apply CA pinning when talking to an https server.

    Exits the process if an https server is configured without a valid pinned
    CA — the agent must never fall back to unverified TLS.
    """
    global VERIFY
    if not BACKEND_HTTP_URL.lower().startswith("https://"):
        VERIFY = True  # http (dev): TLS not in use
        return
    try:
        from tls_pin import requests_verify
    except ImportError:
        print("[agent] FATAL: tls_pin module unavailable; cannot verify https server.")
        sys.exit(2)
    if not CA_CERT_PATH or not CA_FINGERPRINT:
        print("[agent] FATAL: https server requires --cacert and --cafp (CA pinning).")
        sys.exit(2)
    try:
        VERIFY = requests_verify(CA_CERT_PATH, CA_FINGERPRINT)
    except Exception as e:
        print(f"[agent] FATAL: CA pin check failed: {e}")
        sys.exit(2)
    print(f"[agent] TLS CA pinned OK ({CA_FINGERPRINT[:23]}...)")


def main(argv=None):
    args = parse_args(argv)
    global DEV_MODE, CA_CERT_PATH, CA_FINGERPRINT
    DEV_MODE = args.dev
    CA_CERT_PATH = args.cacert
    CA_FINGERPRINT = args.cafp
    if args.server:
        configure_server(args.server)
    elif DEV_MODE:
        configure_server("http://localhost:8000")

    setup_tls_pinning()

    try:
        if not show_consent_dialog():
            if sys.platform == "win32":
                ctypes.windll.user32.MessageBoxW(
                    0,
                    "Monitoring consent was declined. Installation cancelled.",
                    "SentinelX Agent",
                    0x40 | 0x10000,
                )
            return

        if DEV_MODE:
            # No persistence in dev: the agent must leave no trace of itself
            # on the test machine (hard rule 1: no stealth, and dev installs
            # nothing). Monitoring is still clearly announced below.
            print(f"[agent] DEV MODE — no startup key, no service. "
                  f"Monitoring {EMPLOYEE_ID}, server {BACKEND_HTTP_URL}")
        else:
            add_to_startup()
        log_consent_to_backend()

        token_provider, ssl_context = ensure_enrolled_and_auth(args.token)

        start_heartbeat_thread(
            EMPLOYEE_ID,
            BACKEND_HTTP_URL,
            interval_seconds=HEARTBEAT_INTERVAL_SECONDS,
            idle_threshold_seconds=IDLE_THRESHOLD_SECONDS,
            idle_state_threshold_seconds=IDLE_STATE_THRESHOLD_SECONDS,
            window_poll_interval_seconds=WINDOW_POLL_INTERVAL_SECONDS,
            token_provider=token_provider,
            ssl_context=ssl_context,
        )
        start_remote_session_thread(ssl_context=ssl_context, token_provider=token_provider)

        screenshot_boost = ScreenshotBoost()
        start_activity_monitor_threads(EMPLOYEE_ID, BACKEND_HTTP_URL, screenshot_boost, verify=VERIFY)

        capture_and_upload_loop(screenshot_boost)
    except Exception as e:
        err_msg = traceback.format_exc()
        try:
            with open(EXE_DIR / "agent_error.log", "w", encoding="utf-8") as f:
                f.write(err_msg)
        except Exception:
            pass
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(
                0,
                f"SentinelX Agent encountered an error:\n\n{e}\n\nCheck agent_error.log for details.",
                "SentinelX Agent Error",
                0x10 | 0x10000,
            )


if __name__ == "__main__":
    main()
