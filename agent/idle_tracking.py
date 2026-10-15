"""
Idle/active detection and active window title capture.

Windows path (production): uses GetLastInputInfo via ctypes,
comparing GetTickCount() to the last input event's timestamp.

Non-Windows fallback: returns safe defaults so the rest of the
agent can be imported on non-Windows systems for testing.

This module also provides safe wrappers that catch all exceptions
so the background agent never crashes due to a transient Win32
error (e.g. a window handle becoming invalid between calls).
"""

import sys
import time

IDLE_THRESHOLD_SECONDS_DEFAULT = 60
IDLE_STATE_THRESHOLD_SECONDS_DEFAULT = 300  # 5 minutes for persistent idle tracking


def _windows_idle_seconds() -> float:
    """Raw Win32 idle seconds via GetLastInputInfo. May raise on exotic
    error conditions (extremely rare, but possible if the desktop session
    is locked or switching)."""
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
    millis_since_input = ctypes.windll.kernel32.GetTickCount() - lii.dwTime
    return millis_since_input / 1000.0


def get_idle_seconds() -> float:
    """Returns seconds since last keyboard/mouse input.
    Non-Windows fallback returns 0.0 (always active)."""
    if sys.platform == "win32":
        return _windows_idle_seconds()
    return 0.0


def get_idle_seconds_safe() -> float:
    """Crash-safe wrapper around get_idle_seconds(). If the Win32 call
    fails for any reason (session switching, locked desktop, RDP
    disconnect), returns 0.0 rather than crashing the agent thread."""
    try:
        return get_idle_seconds()
    except Exception:
        return 0.0


def get_status(idle_threshold_seconds: int = IDLE_THRESHOLD_SECONDS_DEFAULT) -> str:
    """Returns 'idle' or 'active' based on the given threshold.
    Uses the safe wrapper so it never raises."""
    idle_seconds = get_idle_seconds_safe()
    return "idle" if idle_seconds >= idle_threshold_seconds else "active"


def get_active_window_title() -> str | None:
    """Best-effort foreground window title. Windows-only; returns None
    elsewhere or on any error. Uses robust error handling so the agent
    never crashes if a window handle is temporarily inaccessible."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return None
        buff = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buff, length + 1)
        return buff.value if buff.value else None
    except Exception:
        return None


def get_active_window_title_safe() -> str:
    """Returns the active window title, or an empty string if
    unavailable. Never returns None, never raises."""
    try:
        title = get_active_window_title()
        return title if title else ""
    except Exception:
        return ""
