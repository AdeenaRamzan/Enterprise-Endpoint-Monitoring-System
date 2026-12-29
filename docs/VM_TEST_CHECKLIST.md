# VM Test Checklist — CyberMonitor Agent

Use this checklist on a **clean Windows 10/11 VM** (Microsoft's free 90-day evaluation ISO)
to verify the full agent lifecycle. The owner runs these tests — the developer cannot
install a Windows service or test reboots in CI.

## Prerequisites

- [ ] Clean Windows 10/11 VM (no prior CyberMonitor install)
- [ ] Windows Defender enabled (do NOT add AV exclusions yet)
- [ ] Server running and accessible from the VM
- [ ] Enrollment token generated (`POST /api/enrollment/tokens`)
- [ ] CA certificate and fingerprint available (if using TLS)

---

## Test Matrix

### 1. Fresh Install
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 1.1 | Run installer silently: `CyberMonitor-Setup.exe /VERYSILENT /SERVER=https://host:8443 /TOKEN=xxx /CAFP=sha256:...` | Installs to Program Files, service registers, helper launches | |
| 1.2 | Check tray icon appears | Green icon, tooltip "This PC is monitored by <Org> IT" | |
| 1.3 | Right-click tray icon | Menu shows active features, policy link, Contact IT | |
| 1.4 | Check Services (services.msc) | CyberMonitorSvc running, Startup=Automatic, Log On As=Local System | |
| 1.5 | Check Apps & Features | "CyberMonitor Agent" listed with uninstall option | |
| 1.6 | Check Task Manager | `cm-service.exe` and `cm-helper.exe` visible in Processes | |

### 2. Normal Operation
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 2.1 | Open Notepad, type some text | Screenshot captured within 10s, window title logged | |
| 2.2 | Leave idle for 5+ minutes | Idle state reported to server, tray icon stays visible | |
| 2.3 | Open browser, visit a site | Browser history event logged (domain only, no content) | |
| 2.4 | Insert USB drive | USB event logged | |
| 2.5 | Check server dashboard | Endpoint shows Active, latest screenshot visible | |

### 3. Reboot & Recovery
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 3.1 | Reboot the VM | Service starts automatically, helper launches, tray icon appears | |
| 3.2 | Kill cm-helper.exe in Task Manager | Service restarts it within 5s (check service recovery settings) | |
| 3.3 | Stop CyberMonitorSvc service | Requires admin elevation. Helper exits. Tray icon disappears. | |
| 3.4 | Start CyberMonitorSvc service | Helper relaunches, tray icon reappears, heartbeat resumes | |

### 4. Session Events
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 4.1 | Lock the screen (Win+L) | Screenshots stop (known limit). Idle tracking continues. | |
| 4.2 | Unlock the screen | Screenshots resume within 10s | |
| 4.3 | Log off and log on | Helper restarts in new session, tray icon appears | |
| 4.4 | RDP into the VM | Helper detects session change, captures RDP session | |

### 5. Network Resilience
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 5.1 | Disconnect network for 2 minutes | Offline queue accumulates events. No crash. | |
| 5.2 | Reconnect network | Offline queue flushes in order. Heartbeat resumes. | |
| 5.3 | Disconnect network for 10 minutes | Queue continues. Backoff with jitter visible in logs. | |
| 5.4 | Reconnect | Full queue flush. Dashboard shows the endpoint as Active again. | |

### 6. Remote Control
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 6.1 | Start remote view from console | Live screen visible in browser. Banner appears on endpoint. | |
| 6.2 | Start remote control | Mouse/keyboard input works. Banner clearly says "Remote Control Active". | |
| 6.3 | Blank screen from console | Endpoint screen blanks. User sees "Screen blanked by IT". | |
| 6.4 | End session | Banner disappears. Screen un-blanks. Audit log entry created. | |

### 7. Uninstall
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 7.1 | Uninstall from Apps & Features | Requires admin. Service stops. Files removed. Tray icon gone. | |
| 7.2 | Check for residual files | ProgramData\CyberMonitor\logs\ may remain (documented). No orphan service. | |
| 7.3 | Check registry | No orphan Run key. No orphan service registration. | |

### 8. AV Compatibility
| # | Test | Expected | Pass? |
|---|------|----------|-------|
| 8.1 | Install with Defender enabled | No quarantine, no warnings | |
| 8.2 | Run a full Defender scan | Agent files not flagged | |
| 8.3 | Check SmartScreen on download | May show "unknown publisher" (expected without code signing) | |

---

## Notes

- Record results in this file and commit to `product-hardening`.
- Any failures → file as issues and note in `docs/PROGRESS.md`.
- AV false positives → submit to Microsoft's false-positive portal (see `docs/AV_TESTS.md`).
