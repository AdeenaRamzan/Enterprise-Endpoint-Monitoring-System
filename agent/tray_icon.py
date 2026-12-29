"""
CyberMonitor Tray Icon.

Mandatory visible monitoring indicator — this is a hard rule: no stealth.
Displays:
- "This PC is monitored by <Org> IT" tooltip
- Right-click menu showing exactly which features are active
- Link to monitoring policy
- Contact IT option

The tray icon MUST NOT be hidden or removed. The wording is
owner-editable (Phase 8.3) but the indicator always displays.

Requires pystray + Pillow (Windows only).
"""

import threading
import webbrowser
from pathlib import Path
from typing import Any

_HAS_PYSTRAY = False
try:
    import pystray
    from PIL import Image, ImageDraw
    _HAS_PYSTRAY = True
except ImportError:
    pass


def _make_icon_image() -> Any:
    """Create a simple green circle icon. Replace with a real company
    icon asset before shipping."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Green circle = monitoring active
    draw.ellipse((4, 4, 60, 60), fill=(46, 125, 50, 255))
    # White "M" letter for Monitor
    draw.text((20, 16), "M", fill=(255, 255, 255, 255))
    return img


def _make_feature_items(policy: dict[str, Any]) -> list:
    """Build menu items showing which features are currently active."""
    features = policy.get("features", {})

    items = []
    feature_labels = {
        "screenshots": "Screen Capture",
        "activity_monitor": "Activity Monitoring",
        "remote_control": "Remote Support",
        "idle_tracking": "Idle Tracking",
        "browser_history": "Browser History",
        "usb_monitoring": "USB Monitoring",
        "file_monitoring": "File Activity",
    }

    for key, label in feature_labels.items():
        enabled = features.get(key, False)
        status = "✓ Active" if enabled else "○ Inactive"
        items.append(
            pystray.MenuItem(
                f"  {status}  {label}",
                lambda: None,
                enabled=False,
            )
        )

    return items


def build_tray_menu(config: dict[str, Any], policy: dict[str, Any]) -> Any:
    """Build the full tray icon menu."""
    org_name = config.get("org_name", "Your Organization")

    menu_items = [
        pystray.MenuItem(
            f"Monitored by {org_name} IT",
            lambda: None,
            enabled=False,
            default=True,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Active Features", pystray.Menu(
            *_make_feature_items(policy),
        )),
        pystray.Menu.SEPARATOR,
    ]

    # Policy link
    policy_path = config.get("policy_text_path", "")
    if policy_path:
        resolved = Path(policy_path).resolve()
        menu_items.append(
            pystray.MenuItem(
                "View Monitoring Policy",
                lambda: webbrowser.open(f"file://{resolved}"),
            )
        )

    # Contact IT
    contact = config.get("it_contact", "mailto:it-support@example.com")
    menu_items.append(
        pystray.MenuItem(
            "Contact IT Support",
            lambda: webbrowser.open(contact),
        )
    )

    menu_items.append(pystray.Menu.SEPARATOR)
    menu_items.append(
        pystray.MenuItem(
            "About CyberMonitor",
            lambda: None,
            enabled=False,
        )
    )

    return pystray.Menu(*menu_items)


def build_tray_icon(config: dict[str, Any], policy: dict[str, Any]) -> Any:
    """Create the pystray Icon object."""
    org_name = config.get("org_name", "Your Organization")
    tooltip = f"This PC is monitored by {org_name} IT"

    menu = build_tray_menu(config, policy)
    icon = pystray.Icon(
        "cybermonitor",
        _make_icon_image(),
        tooltip,
        menu,
    )
    return icon


def start_tray_icon(config: dict[str, Any], policy: dict[str, Any] | None = None) -> None:
    """Start the tray icon (blocking call — run in a thread).

    This is the entry point called by cm-helper.
    """
    if not _HAS_PYSTRAY:
        print("[tray] pystray not available — tray icon disabled")
        return

    if policy is None:
        policy = {"features": {
            "screenshots": True,
            "activity_monitor": True,
            "remote_control": True,
            "idle_tracking": True,
        }}

    icon = build_tray_icon(config, policy)
    print(f"[tray] Tray icon visible: \"{icon.title}\"")
    icon.run()  # Blocks until icon.stop()


def start_tray_icon_thread(
    config: dict[str, Any],
    policy: dict[str, Any] | None = None,
) -> threading.Thread:
    """Start tray icon in a daemon thread. Returns the thread."""
    t = threading.Thread(
        target=start_tray_icon,
        args=(config, policy),
        daemon=True,
        name="TrayIcon",
    )
    t.start()
    return t
