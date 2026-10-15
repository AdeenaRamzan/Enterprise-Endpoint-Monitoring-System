<div align="center">

# 🛡️ CyberSentinel EDR & DLP Platform
### Enterprise Endpoint Detection, Response, Data Loss Prevention & Remote Command Console

[![Architecture](https://img.shields.io/badge/Architecture-Enterprise_EDR-00ff66.svg?style=for-the-badge&logo=shield)](README.md)
[![Platform](https://img.shields.io/badge/Platform-Windows_10_%2F_11-00f3ff.svg?style=for-the-badge&logo=windows)](README.md)
[![UI Theme](https://img.shields.io/badge/UI_Theme-Glassmorphic_Cyber-ff0055.svg?style=for-the-badge)](README.md)
[![Status](https://img.shields.io/badge/Status-Project_Showcase-ffcc00.svg?style=for-the-badge)](README.md)

<p align="center">
  <b>A full-stack, enterprise-grade Endpoint Monitoring & Security solution. Features low-latency 20 FPS remote desktop control, browser DLP URL monitoring, instant messaging risk alerts, interactive screen blanking, and an autonomous single-file executable agent.</b>
</p>

[📽️ Watch System Demo Video](DEMO_VIDEO.mp4) • [✨ View System Capabilities](#-key-features--capabilities) • [📐 Architecture & Data Flow](#-architecture--system-flow)

---

### 🖥️ Central Command Console Preview
![CyberSentinel Central Command Console](1.png)
*Central Command Dashboard displaying active endpoint status, real-time statistics, IP network audits, and system health.*

</div>

---

> [!IMPORTANT]
> ### 🔒 Enterprise Showcase & Portfolio Demonstration
> This repository serves as a **public architectural demonstration and portfolio showcase** of the **CyberSentinel EDR & DLP Platform**.
> 
> The core production source code (including autonomous Windows agent binary builders, Win32 DPI input injection, kernel-level activity listeners, and FastAPI relay microservices) is maintained in a private repository for security and intellectual property protection.
> 
> 📬 **Interested in technical collaboration, enterprise evaluation, or access to the codebase?**  
> Feel free to contact [**Adeena Ramzan**](https://github.com/AdeenaRamzan).

---

## 📸 System Showcase & Visual Walkthrough

<div align="center">

| Feature Module | Visual Preview |
| :--- | :--- |
| **⚡ Interactive Remote Desktop Control & Screen Blanking**<br><br>Features low-latency 20 FPS WebSocket streaming, Win32 DPI-aware mouse & keyboard injection, and one-click remote screen locking with an IT support overlay. | ![Remote Desktop Control](3.png) |
| **🛡️ Multi-Profile Browser DLP & Web WhatsApp Alerts**<br><br>Audits Chromium and Edge profiles in real-time. Automatically flags activity on web messaging channels (WhatsApp, Telegram, Discord) with high-priority warnings. | ![Activity & Forensic Logs](4.png) |
| **🚨 Live Alert Rules & Automation Engine**<br><br>Configurable blacklisted application and keyword triggers with instant real-time alerting and webhook distribution. | ![Alerts & Rules Engine](5.png) |
| **🖼️ Screenshot Timeline & Evidence Vault**<br><br>Historical activity capture gallery with automated screenshot frequency elevation during active communication app usage. | ![Screenshot Gallery](2.png) |

</div>

---

## 🌟 Key Features & Capabilities

### ⚡ 1. Interactive Remote Desktop & Input Injection
* **High-FPS Screen Streaming**: Real-time 20 FPS video feed delivered over WebSockets using optimized JPEG compression.
* **DPI-Aware Coordinate Injection**: Win32 API normalized absolute coordinate dispatching (`0x8001`), ensuring pixel-perfect remote cursor placement across multi-display and scaled high-DPI monitors.
* **Emergency Screen Blanking**: One-click screen masking ("Black Screen by IT Administration") with complete input freeze for emergency security intervention.

### 🛡️ 2. Multi-Profile DLP & Messaging Telemetry
* **Omni-Browser Audit Engine**: Continuously scans Chrome, Edge, and derivative Chromium user profiles (`Default`, `Profile 1`, etc.) for active tabs, URLs, and file transfers.
* **Instant Messaging Threat Detection**: Detects access to unauthorized web messaging apps (`web.whatsapp.com`, `telegram.org`, `discord.com`).
* **Adaptive Screenshot Boosting**: Dynamically boosts screenshot capture frequency down to 3-second intervals when high-risk messaging windows gain focus.

### 🖥️ 3. Cyber Command Web Console
* **Futuristic Dark-Mode Cyber Aesthetic**: Modern glassmorphic interface styled with custom CSS (`#030805`), glowing neon accents (`#00ff66`), Google Fonts (`Outfit`, `JetBrains Mono`), and matrix scanline accents.
* **Live View Grid**: Multi-endpoint live video matrix with automatic **`SIGNAL LOST // OFFLINE`** placeholder fallback when agents disconnect.
* **Forensic Audit Logs**: Centralized, searchable repository for browser activity, system events, screenshots, and alert triggers.

### 📦 4. Autonomous Windows Executable Agent
* **Single-Binary Distribution**: Standalone 1-file executable (`employee_agent.exe`) generated via PyInstaller with zero target-machine Python dependencies.
* **Dynamic IP Discovery**: Auto-detects server connection and presents a clean GUI dialog for IT server IP configuration if network topology changes.
* **Consent & Compliance**: Enforces explicit employee consent logging prior to telemetry initialization.

---

## 📐 Architecture & System Flow

```mermaid
flowchart TB
    subgraph Target Machine [Employee Windows PC]
        Agent[employee_agent.exe]
        ActMon[Activity Monitor / Browser DLP]
        RemoteAgent[WebSocket Remote Streamer]
        WinAPI[Win32 DPI Input Injector]
        
        Agent --> ActMon
        Agent --> RemoteAgent
        RemoteAgent --> WinAPI
    end

    subgraph Backend Server [FastAPI Central Command]
        Server[FastAPI Server :8000]
        DB[(SQLite / PostgreSQL DB)]
        WSHandler[WebSocket Relay Manager]
        
        Server --- DB
        Server --- WSHandler
    end

    subgraph IT Console [Admin Command Center]
        WebUI[Cyber Command Web Console]
        RemoteConsole[Interactive Remote Controller]
        
        WebUI --- RemoteConsole
    end

    ActMon -- REST API / JSON Telemetry --> Server
    RemoteAgent <== WebSocket / 20 FPS JPEG Stream ==> WSHandler
    WSHandler <== Low-Latency Control Commands ==> RemoteConsole
    Server -- Live Events & Screenshots --> WebUI
```

---

## 🛠️ Technology Stack

| Component | Stack & Tools | Key Responsibilities |
| :--- | :--- | :--- |
| **Backend Core** | `Python 3.11+`, `FastAPI`, `Uvicorn`, `SQLAlchemy` | REST endpoints, WebSocket relays, database management, alert dispatches |
| **Agent Binary** | `PyInstaller`, `ctypes` (Win32 API), `mss`, `Pillow`, `websockets` | 20 FPS desktop capture, DPI coordinate injection, browser DLP scanning |
| **Web Console** | `HTML5`, `Vanilla JavaScript`, `Custom Glassmorphism CSS` | Cyber dashboard UI, multi-endpoint grid, remote desktop viewer |
| **Database** | `SQLite` / `PostgreSQL` | Endpoint registration, audit telemetry logs, screenshot metadata, alert rules |

---

## 📁 Showcase Media Assets

```
Enterprise-Endpoint-Monitoring-System/
├── 1.png                     # Central Command Console Overview Preview
├── 2.png                     # Screenshot Gallery & Forensic Vault Preview
├── 3.png                     # Low-Latency Remote Desktop Control Preview
├── 4.png                     # Forensic Activity Logs & Browser DLP Preview
├── 5.png                     # Real-Time Alert Rules & Automation Engine Preview
├── DEMO_VIDEO.mp4            # Full End-to-End System Video Walkthrough
└── README.md                 # System Architecture & Technical Portfolio
```

---

## 💡 System Modules Summary

* **Autonomous Single-Binary Agent**: Operates with minimal memory overhead, zero runtime interpreter requirements, and automatic background reconnection resilience.
* **Low-Latency Remote Controller**: Seamless 20 FPS video pipeline with pixel-exact mouse/keyboard injection calibrated for scaled high-DPI multi-monitor workstations.
* **Kernel & Browser DLP Telemetry**: Multi-browser URL and active window inspection with automated threat detection for instant messaging services.
* **Central Command Web Interface**: Glassmorphic dark cyber theme offering unified multi-endpoint monitoring, live stream viewing, and threat resolution workflows.

---

## 📜 Compliance & Ethics

* **Enterprise Ethics**: This software is designed exclusively for enterprise asset security, IT remote support, and corporate Data Loss Prevention (DLP).
* **Consent & Governance**: Employee notification and legal consent mechanisms are embedded directly into the agent architecture.
* **Intellectual Property**: All rights reserved. Full source code access is available upon request for authorized evaluations.

