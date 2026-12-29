# Known Limitations — CyberMonitor v1

This document tracks known limitations that are by-design or deferred to a future version.

---

## 1. Lock Screen & UAC Secure Desktop Not Captured

**What:** When the Windows lock screen is active or a UAC (User Account Control) elevation prompt
is displayed, the agent **cannot** capture screenshots or window titles. These are rendered on
a separate Windows "secure desktop" that is inaccessible to normal user-session processes.

**Why:** The helper process (`cm-helper`) runs in the user's interactive session, not on the
secure desktop. Accessing the secure desktop would require kernel-mode code or a credential
provider, which is out of scope for v1.

**Impact:**
- Screenshots will show "display sleeping or locked" in the agent log during these periods.
- Idle tracking continues to work (it uses `GetLastInputInfo`, which is system-wide).
- The gap in screenshots is visible in the timeline as a break — no data is fabricated.

**Planned for v2:**
- Investigate `WinLogon` notification integration for better lock/unlock event telemetry.
- Consider a credential-provider plugin (complex; requires signing + AV testing).

---

## 2. Multi-Monitor Capture Behavior

**What:** The agent captures all monitors as a single composite image using `mss` monitor index 0
(the virtual screen). Individual monitor screenshots are not supported in v1.

**Impact:** Screenshots may be very wide on multi-monitor setups. Storage per screenshot is higher.

**Planned for v2:** Per-monitor capture with configurable monitor selection via policy.

---

## 3. Remote Desktop Session Handling

**What:** When a user connects via RDP (Remote Desktop Protocol), the console session is
disconnected. The helper detects this via the service's `SESSION_CHANGE` handler and pauses
capture until the user's session is active again.

**Impact:** No screenshots during session transitions. The remote session itself is captured
once the user session is fully active.

---

## 4. Display Sleep / Power Events

**What:** When the display goes to sleep or the machine enters standby, `mss` screen capture
fails. The agent catches this exception, logs it, and retries every 5 seconds until the
display is available again.

**Impact:** Brief gap in screenshots around power events. No crash or data loss.

---

## 5. Fast User Switching

**What:** Windows Fast User Switching creates multiple concurrent sessions. The service spawns
a helper per active session, but only one session is "console active" at a time. Inactive
sessions do not produce screenshots.

**Impact:** Only the foreground user session is monitored at any given time.

---

## 6. High-DPI / Scaling

**What:** On high-DPI displays (150%+ scaling), `mss` captures at the physical resolution.
Screenshots may appear larger than expected. No DPI-aware downscaling is applied in v1.

**Planned for v2:** Configurable capture resolution / downscaling.
