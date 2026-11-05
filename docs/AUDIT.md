# Cyber Monitor — Phase 0 Audit & Baseline

_Generated 2026-11-05 at the start of the `product-hardening` branch. This reflects the repo **as found**, which differs from the assumptions in `PRODUCT_PLAN.md` (the plan warned it might)._

## 0.1 Inventory

### Components & entry points

| Component | Location | Stack | Entry point | Notes |
|---|---|---|---|---|
| Backend / server | `backend/` (→ renamed `server/`) | Python 3.11, FastAPI, Uvicorn, SQLAlchemy, SQLite | `python -m uvicorn main:app --port 8000` | **Monolith: `main.py` is 3,199 lines.** Flat absolute imports (`from config import settings`) — must run with CWD inside the package dir. |
| Web console (chosen UI) | `frontend/` | Next.js 16, React 19, Tailwind v4, Three.js, shadcn | `npm run dev` → port 3000 | Launched by `run_system.bat`. Proxies `/api/*` and `/storage/*` to `127.0.0.1:8000` via `next.config.mjs` rewrites. This is **the console** per owner decision (see DECISIONS.md D-001). |
| Backend-served HTML console | `backend/main.py` `@app.get("/")` | Inline HTML/vanilla JS, ~1,650 lines | served at `/` | A second, older UI embedded in the backend. Kept working (no deletions) but not the investment target. |
| Desktop console | `console/` | **PyQt6** (not vanilla JS as plan assumed) | `python main.py` | `it_console.py` is 865 lines. Talks to backend over REST + WebSocket. Kept working. |
| Agent | `agent/` | Python, PyInstaller | `agent.py`; built binary `dist/SentinelX_Agent.exe` | Plan guessed `employee_agent.exe`; actual name is **SentinelX_Agent**. |
| Installer | `installer/` | PyInstaller specs + `installer.py` + `tray_icon.py` | — | No Inno Setup script yet. |

### Backend modules (`backend/`)
`main.py` (3199), `ai_summary.py` (590), `models.py` (281), `schemas.py` (145), `alerts.py` (113), `ws.py` (100), `auth.py` (78), `presence.py` (71), `config.py` (37), `audit.py` (14), `Dockerfile`.

### Agent modules (`agent/`)
`agent.py` (284), `activity_monitor.py` (338), `remote_control.py` (279), `heartbeat_client.py` (131), `idle_tracking.py` (92), `config.json`, PyInstaller specs, several `.bat` scripts.

### REST / WebSocket surface (backend/main.py)
~80 routes. Grouped:
- **Auth / consent:** `POST /auth/login`, `POST /consent`, `GET /consent/{employee_id}`.
- **Screenshots:** upload, list, fetch image, latest.
- **Activity / overview / status.**
- **WebSockets:** `/ws/agent_heartbeat`, `/ws/console_status`, `/ws/remote/agent/{id}`, `/ws/remote/console/{id}`, plus `/ws/public/remote/console/{id}`.
- **Remote control:** `/remote/start`, `/remote/end`, `/remote/blank`.
- **Admin:** users, employees, audit, alert rules/events.
- **Productivity:** idle, app-usage, stats, report, categories, AI chat.
- **Modern `/api/*` set** (consumed by the Next.js frontend): `dashboard/summary`, `endpoints`, `telemetry/refresh`, `reports/export`, `sessions/remote`, `sessions/{id}/blank`, `video-wall/sessions`, `evidence`, `activity`, `ai/insights`, `alerts`, `rules`.
- **`/public/*` set — 33 routes, UNAUTHENTICATED** (see risk R-01).

### Config / secrets
- `backend/config.py` (`pydantic` settings, 37 lines) — needs audit for hardcoded values.
- `agent/config.json`, `console/config.json` — hardcoded server IP/port likely.
- `monitoring.db` (SQLite) committed at repo root and in `backend/` — **DB in VCS** (risk R-04).

### Build scripts
`agent/build_agent.bat`, `agent/compile_agent.bat`, PyInstaller `.spec` files, `deploy_agent.ps1`, `docker-compose.yml`, `backend/Dockerfile`, `run_system.bat`.

## 0.2 Risk list

| ID | Risk | Severity | Fixed by |
|---|---|---|---|
| R-01 | **33 `/public/*` routes have no authentication**, including `POST /public/remote/start`, `/public/remote/blank`, `POST /public/users`. Anyone on the LAN can take over an endpoint or create admins. | **Critical** | Phase 1.4 (roles on every route), 1.6 (hardening). The `/public/*` surface must be removed or gated. |
| R-02 | No TLS. Backend serves plain HTTP on `:8000`; screen frames, credentials, and remote-control traffic are in the clear. | **Critical** | Phase 1.2 (TLS + CA pinning). |
| R-03 | No agent authentication / enrollment. Agents connect to WebSockets without proving identity; no per-agent secret or JWT. | **Critical** | Phase 1.3 (enrollment + JWT). |
| R-04 | SQLite DB files committed to the repo (`monitoring.db` at root and in `backend/`). Risk of leaking real data; also pollutes diffs. | High | Phase 0.4 (`.gitignore`), remove from tree. |
| R-05 | `main.py` is a 3,199-line monolith mixing routing, HTML, business logic, and a second UI. Hard to secure or test. | High | Incremental extraction across Phases 1–6; not a single task. |
| R-06 | Admin auth strength unknown (password hashing algorithm, sessions, CSRF, lockout, 2FA). | High | Phase 1.4 / 1.6. |
| R-07 | Console renders server data; XSS risk if `innerHTML` used with untrusted data (backend inline console + possibly frontend). | Medium | Phase 1.6. |
| R-08 | No rate limiting / login lockout / security headers / CORS policy. | Medium | Phase 1.6. |
| R-09 | No tests, no linter config, no CI. Regressions invisible. | Medium | Phase 0.4, Phase 7. |
| R-10 | Large binaries committed (`DEMO_VIDEO.mp4` ~80 MB, PNGs, a `.zip`). Bloats repo. | Low | Note for owner; do not delete without approval (hard rule 5). |
| R-11 | **Default credentials bootstrapped**: server startup seeds SuperAdmin `admin` / `changeme123` if no SuperAdmin exists (`server/main.py` startup). Plan 1.7 mandates no default credentials anywhere. | **Critical** | Phase 1.7 (first-run wizard replaces this; remove the hardcoded seed). Dev seed kept only behind an explicit dev flag. |

## Divergences from PRODUCT_PLAN.md (the plan said to verify)
1. **Console is NOT vanilla JS.** Primary UI is Next.js (`frontend/`); there is also a backend-inline HTML console and a PyQt6 desktop console. Owner chose the Next.js frontend as the console to invest in (DECISIONS.md D-001).
2. **Agent binary** is `SentinelX_Agent.exe`, not `employee_agent.exe`.
3. **Ports:** repo uses HTTP `:8000` (backend) + `:3000` (frontend dev), not HTTPS `:8443`. Target `:8443` HTTPS is a Phase 1.2 goal (DECISIONS.md D-002).
4. **Repo layout** had `backend/` + `frontend/` + `console/` (PyQt) rather than `server/`. Restructure maps `backend/`→`server/`; `frontend/` kept as the web console; `console/` kept as the PyQt desktop console.
