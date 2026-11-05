# Cyber Monitor — Autonomous Product Hardening Plan

> **For the owner:** copy this file into the repo at `docs/PRODUCT_PLAN.md`, open the repo in Claude Code, and send this one message:
>
> **`Read docs/PRODUCT_PLAN.md and execute it fully.`**
>
> If the session ever ends or stops partway, send the same message again and Claude resumes from `docs/PROGRESS.md`.
> Tip: turn on auto mode / accept-edits in Claude Code so it isn't waiting on approvals.
> When it's finished, read `docs/FINAL_REPORT.md`. It lists everything that was done and the few things only you can do.
>
> **Scope:** this plan covers **product and technical work only**. Legal (lawyer, agreements), pricing, and finding customers are out of scope. The owner handles those separately.

---

## 0. Instructions for Claude (read fully before doing anything)

You are executing this plan **autonomously and end to end**. The owner will not answer questions during the work. Every decision you would normally ask about is already made in **Section 2 (Decisions)**. If a situation isn't covered, choose the safest reasonable option, record it in `docs/DECISIONS.md`, and keep going.

### 0.1 Execution loop
1. **Start or resume.**
   - If `docs/PROGRESS.md` exists, read it, plus `docs/DECISIONS.md` and `docs/AUDIT.md` if present, and continue from the first unchecked task.
   - If it doesn't exist, start at Phase 0 and create `docs/PROGRESS.md` with every task from this file as a checkbox.2. **For each task, in order:** implement it, write or update its tests, run the tests and the linter, fix any failures, commit, then tick the checkbox in `docs/PROGRESS.md` with the date and a one-line note.
3. **At the end of each phase:** check the phase's acceptance criteria. Fix anything that fails. If something can't pass in this environment (see 0.3), document why in `PROGRESS.md` and continue.
4. **Never stop to ask the owner.** Keep going until every phase is done, then write `docs/FINAL_REPORT.md` (Section 13) and stop.
5. **Keep `PROGRESS.md` current after every task** so a fresh session can resume with no other context.

### 0.2 Git rules
- If the repo has no git, run `git init` and make an initial commit of the current state first.
- Create the branch `product-hardening` from the current branch and do all work there. Don't modify `main`/`master` directly.
- Commit after every task with the message `phase-N.M: short summary`.
- **Never push, never force-push, and never rewrite history.** The owner reviews and pushes.
- Never commit secrets, keys, certificates, `.env` files, or databases. Keep `.gitignore` up to date.

### 0.3 Blockers: skip, record, continue
Some things can't be done by you. When you hit one, **don't stop**. Write the exact steps the owner must take under **"Needs owner"** in `docs/PROGRESS.md`, prepare everything else (scripts, configs, docs), and move on. Blockers include:
- anything that costs money (code-signing certificates, paid services)
- tools that aren't installed and need an admin install (Inno Setup, Nuitka's C compiler, PostgreSQL, Docker). First try installing them with `pip` or `winget` if that works without prompts. If not, record it.
- installing the Windows **service** on the owner's own PC, or anything needing a clean VM. Test the agent in **dev/console mode** instead, and write `tools/vm_test.ps1` plus a checklist for the owner to run on a VM.
- accounts, credentials, or real customer data

### 0.4 Hard rules — never break these
1. **No stealth.** Never hide the agent, its process, its tray icon, or its Apps & Features entry.
2. **No AV evasion.** Never disable, bypass, or evade antivirus/EDR. Never bypass UAC. Never obfuscate or pack code to avoid detection.
3. **No content capture.** Never capture message contents, typed characters (keylogging), passwords, clipboard contents, form data, or cookies.
4. **Always visible.** Never monitor without a visible notice to the employee.
5. **No feature deletions.** Never delete an existing feature. If one conflicts with these rules, put it behind a policy switch that is **off by default**, and document that in `DECISIONS.md`.
6. **Never break the app.** It must start and work at the end of every phase.
7. **Don't touch other repos or anything outside this repo,** except installing dev tools.

### 0.5 Engineering standards
- Python 3.11+. Type hints on new code. Pydantic models for all API input/output.
- Lint and format with `ruff`. Run `pytest` before every commit.
- Keep the console's existing **dark cyber/glassmorphic theme** (`#030805` background, `#00ff66` accent, Outfit and JetBrains Mono fonts). Don't migrate the console to a framework. It stays HTML, vanilla JS, and CSS.
- Prefer small, readable modules over clever code. Comment the *why*, not the *what*.

---

## 1. What the project is (context)

**Cyber Monitor:** an endpoint monitoring and remote-support platform for Windows PCs on an office LAN. Known existing features (verify in Phase 0, since the code may differ):

- **Backend:** Python, FastAPI, Uvicorn, SQLAlchemy, SQLite/PostgreSQL, WebSocket relays, REST API, alert dispatch, webhooks.
- **Agent:** `employee_agent.exe` built with PyInstaller as a single file.
  - Uses `ctypes` Win32 API, `mss` (screen capture), Pillow, and `websockets`.
  - 20 FPS JPEG screen streaming over WebSockets.
  - DPI-aware absolute mouse/keyboard injection (`MOUSEEVENTF_ABSOLUTE` coordinates, multi-monitor).
  - Emergency screen blanking ("Black Screen by IT Administration") with an input freeze.
  - Browser activity auditing across Chrome/Edge/Chromium profiles (Default, Profile 1, …): active tabs, URLs, downloads.
  - Detects web messaging (web.whatsapp.com, telegram.org, discord.com).
  - Adaptive screenshot boosting (down to 3-second intervals while a messaging window is focused).
  - Idle detection, Win32 activity logging.
  - A GUI dialog for the server IP if it can't be discovered.
  - Consent logging before telemetry starts.
- **Console:** HTML5 and vanilla JS with a glassmorphic dark theme. Multi-endpoint live grid with a "SIGNAL LOST // OFFLINE" fallback, remote desktop viewer, forensic logs, alert rules (blacklisted apps and keywords), screenshot gallery.
- **Possibly also** an older Tkinter admin dashboard. If it exists, keep it working, but the web console is the main UI.

## 2. Decisions (already made; don't ask, just apply)

| Topic | Decision |
|---|---|
| Product | On-prem IT monitoring and remote support for 20–300 PC organizations. The customer hosts the server, so the customer owns the data. |
| Positioning | "Affordable, on-prem, transparent IT monitoring and remote support. Your data never leaves your office." |
| Working name | Keep "Cyber Monitor", but put the product name and org name in config/branding so they can be changed. |
| Non-goals for v1 | Cloud SaaS, macOS/Linux agents, mobile apps, AI analytics, WebRTC, multi-tenant. |
| Repo layout | Restructure to `server/`, `agent/`, `console/`, `installer/`, `tools/`, `docs/`, `tests/` using `git mv`. Keep everything working. |
| Dependencies | Keep the existing format. If there is none, use `pyproject.toml` plus pinned `requirements.txt` files for server and agent. |
| Config | `pydantic-settings` with env vars and `.env`, plus a committed `.env.example`. |
| Ports | Server HTTPS/WSS on `8443` by default (configurable). |
| Admin auth | Server-side sessions in an httpOnly, Secure, SameSite=Strict cookie, plus a CSRF token. argon2 password hashing. Optional TOTP 2FA, required for Owner. |
| Agent auth | Enrollment token, then a per-agent secret (DPAPI-protected on the PC), exchanged for a 15-minute JWT. |
| Roles | Owner, Admin, Viewer (permissions in Phase 1.4). |
| TLS | Self-generated local CA plus server certificate. The agent pins the CA fingerprint. |
| Database | PostgreSQL in production, SQLite in dev/demo. SQLAlchemy 2.0 plus Alembic. |
| Screenshot storage | Files on disk in a dated folder structure. The DB stores metadata only. No MinIO in v1, but put storage behind an interface. |
| Scaling | Single server process for v1. Add Redis pub/sub **only if** the Phase 4 load test fails because of single-process limits. |
| Agent build | Nuitka `--standalone`. If Nuitka can't build after a reasonable effort, fall back to PyInstaller **onedir** (never onefile) and record why. |
| Installer | Inno Setup script with silent install parameters. |
| Code signing | Don't buy. Prepare `tools/sign.ps1` and `docs/SIGNING.md`. Pilots use customer-side AV exclusions. |
| Updates | Signed manifest (Ed25519) plus SHA-256, verified by the agent before install. |
| Licensing | Offline Ed25519-signed license file. Built-in trial: 10 seats, 30 days. |
| Screenshot boosting | Keep it, but as a per-group policy that is **off by default** and shown in the employee's tray menu when on. |
| Browser data | Store domain, page title, and timestamps. Store downloads as filename and domain only. Never page content, cookies, or form data. |
| Messaging detection | Store app/domain usage and duration only. Never content. |
| Keyboard/mouse | Activity counts and idle state only. Never characters. |
| Retention defaults | Screenshots 30 days, activity logs 90 days, admin audit log 365 days. All configurable. |
| Remote control | Visible on-screen banner always. Optional "employee must allow" policy, off by default. Screen blanking is always allowed and always logged. |
| Error reporting | No external service. Structured rotating logs only. |
| Alert channels | In-console, SMTP email, generic webhook, Slack webhook. No WhatsApp in v1. |
| PDF reports | `reportlab`. |
| CI | GitHub Actions workflow file (Ubuntu: lint, test, pip-audit. Windows: agent and installer build). |
| Legal and business | **Out of scope.** Don't write legal documents, agreements, pricing, or sales material. Make no legal or compliance claims anywhere (README, console, docs). The owner handles this separately. |

---

## 3. Phase 0 — Audit and baseline (no behavior changes)

- **0.1 Inventory.** Map components, entry points, dependencies, config, DB schema, every WebSocket message type, REST routes, and build scripts. Write it to `docs/AUDIT.md`.
- **0.2 Risk list.** In `docs/AUDIT.md`, list security holes, crash risks, and performance bottlenecks ranked Critical/High/Medium/Low, each linked to the phase and task that fixes it.
- **0.3 Restructure** the repo into the layout from Section 2, updating imports and paths.
- **0.4 Tooling.** Add ruff, pytest, `.gitignore`, `.env.example`, pinned dependencies, and README dev-setup instructions (how to run the server, agent in dev mode, and console).
- **0.5 Dev mode.** Make sure the agent can run as a plain console process (`python -m agent --dev --server https://localhost:8443`) without installing anything, so it can be tested.
- **0.6 Smoke tests.** Server starts, an agent connects, an activity event reaches the DB, and the console page loads.
- **0.7 Create** `docs/PROGRESS.md` (all tasks as checkboxes plus "Needs owner" and "Notes" sections) and `docs/DECISIONS.md`.

**Acceptance:** `docs/AUDIT.md` exists, the tests pass, lint is clean (or has a documented baseline), and the app behaves exactly as before.

## 4. Phase 1 — Security foundation

- **1.1 Config.** All settings come from `pydantic-settings`. Remove every hardcoded IP, port, and secret.
- **1.2 TLS.** `tools/gen_certs.py` (using `cryptography`) creates a local CA and server certificate. The server serves HTTPS/WSS. The agent pins the CA SHA-256 fingerprint from its config and refuses any other server.
- **1.3 Enrollment.**
  - The console creates enrollment tokens (expiry, max uses).
  - `POST /api/agents/enroll {token, hostname, machine_guid, os_version, agent_version}` returns `{agent_id, agent_secret}`.
  - The server stores the hashed secret. The agent stores the secret DPAPI-encrypted (machine scope) in `C:\ProgramData\CyberMonitor\`.
  - `POST /api/agents/token` exchanges the secret for a 15-minute JWT, which is required on WebSocket connect. The agent refreshes it automatically.
  - Revoking an agent disconnects it immediately and rejects it from then on.
  - Migration path: agents that are already connected must re-enroll. Document this.
- **1.4 Admin auth and roles.**
  - Users table with argon2 hashes, server-side sessions, CSRF tokens, and optional TOTP (`pyotp`, required for Owner).
  - **Owner:** everything, including users, license, and settings.
  - **Admin:** monitoring, remote control, blanking, rules, groups, reports.
  - **Viewer:** dashboards and logs only. Screenshots only if the Owner grants it. No remote control.
  - Enforce roles on the server for **every** REST route and WebSocket action.
- **1.5 Admin audit log.** An append-only `admin_actions` table (user, action, target, timestamp, IP, details). Record logins, failed logins, screen views, remote control start and stop, blanking, rule and policy changes, exports, deletions, and user changes. Add a console page with filters.
- **1.6 Hardening.** `slowapi` rate limits, login lockout (5 failures, then 15 minutes), strict CORS, security headers (CSP, HSTS, X-Frame-Options, and so on), HTTP and WebSocket message size limits, Pydantic validation everywhere, escaping of all user data in the console (no `innerHTML` with untrusted data), and `pip-audit`.
- **1.7 First-run wizard.** If no Owner exists, the console shows setup: create the Owner (with password strength rules), generate certificates, and set the org name. There are no default credentials anywhere.

**Acceptance:** tests prove that unauthenticated and revoked agents are rejected, Viewers can't remote-control, CSRF is enforced, lockout works, and audit entries are written. The full flow works over TLS in dev mode.

## 5. Phase 2 — Agent architecture

- **2.1 Split the agent:**
  - **`cm-service`**: a Windows service (`pywin32` `win32serviceutil`) running as SYSTEM. It handles the server connection, auth, policy, updates, watchdog, and offline queue.
  - **`cm-helper`**: runs in each interactive user session. It handles capture, input injection, window and browser telemetry, the consent UI, and the tray icon.
  - The service launches the helper in the active session using `WTSGetActiveConsoleSessionId`/`WTSEnumerateSessions`, `WTSQueryUserToken`, `DuplicateTokenEx`, and `CreateProcessAsUser`. It handles `SERVICE_CONTROL_SESSIONCHANGE` (logon, logoff, lock, unlock, remote connect) and restarts a dead helper with backoff.
  - **Dev mode** (`--dev`) runs both roles in one process without the service, for testing.
- **2.2 IPC.** A named pipe with an ACL limited to SYSTEM and the session user. Versioned message schema (JSON), with unit tests for the protocol.
- **2.3 Limits.** Document that the lock screen and UAC secure desktop aren't captured in v1.
- **2.4 Offline queue.** SQLite buffer with a 200 MB cap and oldest-first eviction. Flush in order on reconnect.
- **2.5 Resilience.** Heartbeat every 15 s, exponential backoff with jitter (max 60 s), automatic JWT refresh.
- **2.6 Policy push.** Per-group and per-agent policy (screenshot interval, boosting on/off, blocked apps/domains, keyword rules, work hours, feature toggles), applied live without a restart.
- **2.7 Resource budget.** Log CPU and RAM. Targets: idle CPU under 2%, RAM under 150 MB combined.
- **2.8 Logging.** Rotating logs in `C:\ProgramData\CyberMonitor\logs\`, with the level set by policy.
- **2.9 Service recovery.** Restart on failure (set by the installer). Stopping or uninstalling needs local admin.
- **2.10 Tray icon (required).** "This PC is monitored by <Org> IT", with a menu showing exactly which features are active.
- **2.11 Server discovery.** Keep the existing IP dialog for dev/manual installs. Installed agents read the server URL from config set by the installer.

**Acceptance:** in dev mode, tests cover reconnect, offline queue flush, policy hot-reload, and IPC. `tools/vm_test.ps1` plus `docs/VM_TEST_CHECKLIST.md` cover service behaviors (reboot, logoff/logon, user switch, killing the helper, 10 minutes of network loss). Add those to "Needs owner".

## 6. Phase 3 — Packaging, installer, updates

- **3.1 Nuitka standalone build** for the service and helper (`tools/build_agent.ps1`), with Windows version info (company, product, version, description) and an icon. Use the PyInstaller onedir fallback per Section 2 if needed.
- **3.2 Inno Setup script** (`installer/agent.iss`).
  - Installs to Program Files, registers the service with recovery options, and creates ProgramData folders with correct ACLs.
  - Silent parameters: `/VERYSILENT /SERVER=https://host:8443 /TOKEN=xxx /CAFP=sha256:...`
  - Clean uninstall, with optional data removal.
  - `docs/DEPLOYMENT.md` covers GPO startup scripts and Intune Win32 app packaging.
- **3.3 Signing prep.** `tools/sign.ps1` (signtool, cert path or thumbprint as parameters) and `docs/SIGNING.md`.
  - The doc covers: why signing matters, free pilot options (customer AV exclusions via GPO, submitting each release to Microsoft's false-positive portal), and low-cost paid options to research later (cloud signing services with an eligibility check for Pakistan, OV certificates).
  - Add "decide on code signing" to "Needs owner".
- **3.4 Signed auto-update.**
  - `tools/make_update_keys.py` (Ed25519) writes keys **outside the repo** (default `~/.cybermonitor-keys/`). Add "back up the keys" to "Needs owner".
  - `tools/publish_update.py` builds `manifest.json` (version, URL, sha256, signature).
  - The server serves the manifest and installer. The agent checks on a schedule, verifies the signature and hash, installs silently, and rolls back if the service isn't healthy within 2 minutes.
  - Admins can pin a group to a version.
  - Unit tests cover signature verification, including tampered manifest and tampered file cases.
- **3.5 AV test plan.** `docs/AV_TESTS.md` with a clean Windows 10/11 VM procedure (Microsoft's free 90-day evaluation ISO, Defender on) and a results table for the owner to fill in.

**Acceptance:** build scripts run (or are blocked only by recorded missing tools), the `.iss` is complete, and update verification tests pass.

## 7. Phase 4 — Streaming and scale

- **4.1 Stream modes, server-controlled by viewer subscriptions:** Off (default), Grid (~1 FPS, ~320 px, quality ~50), Focus (up to 20 FPS, full resolution, only for the opened endpoint).
- **4.2 Adaptive quality.** Track send backlog. Drop frames rather than queue them. Adjust FPS and quality automatically.
- **4.3 Skip unchanged frames** by comparing a hash of a downsampled frame.
- **4.4 Binary WebSocket frames** (no base64). The server relays without decoding.
- **4.5 Postgres plus Alembic** migrations (an initial migration from the current schema). Indexes on `(agent_id, ts)`. SQLite still works for dev.
- **4.6 Screenshot storage** on disk in a dated layout, with thumbnails, behind a `Storage` interface.
- **4.7 Load test.** `tools/fake_agent.py` simulates N agents (enroll, heartbeat, events, screenshots, frames).
  - **Targets:** 200 agents, p95 API latency under 300 ms, 5 focus streams at 15+ FPS, server CPU under 70%.
  - Run it against SQLite locally (and Postgres if available). Record results in `docs/LOAD_TEST.md`.
  - If the targets fail because of single-process limits, implement Redis pub/sub multi-worker relaying.

**Acceptance:** load-test results are documented and stream modes are tested. Bandwidth per agent per mode is measured and recorded.

## 8. Phase 5 — Privacy by design

- **5.1 Consent.** On first login per Windows user, the helper shows a notice (org, what is collected, why, retention, contact) and waits for acknowledgement. Store the user, consent text version hash, and timestamp. Show it again when the text changes. Admins edit the text in the console. Integrate this with the existing consent logging and don't duplicate it.
- **5.2 Data minimization.** Apply the browser, messaging, keyboard, and boosting rules from Section 2. Change the existing collectors to match, and add tests proving forbidden data is never stored.
- **5.3 Work hours.** Monitoring runs only during scheduled hours. Outside them, only heartbeat and remote support are active.
- **5.4 Remote-control banner** while viewing or controlling, plus the optional "employee must allow" policy.
- **5.5 Retention job** runs nightly and enforces the Section 2 defaults. Each run is logged.
- **5.6 Employee data export and delete** (Owner only, audit-logged). The export is a ZIP of JSON/CSV plus screenshots.
- **5.7 Optional encryption at rest** for screenshots (Fernet, key in server config).
- **5.8** Write `docs/PRIVACY_DESIGN.md` in plain language.

**Acceptance:** tests prove that no message content, typed text, page content, or cookies are stored. Consent, retention, export, and delete are tested.

## 9. Phase 6 — Product features and licensing

- **6.1 Groups/departments** with per-group policies and admin scoping.
- **6.2 Alert channels:** console, SMTP, webhook, Slack webhook, with a "send test alert" button.
- **6.3 Reports:** daily and weekly summary per group (active hours, top apps and domains, alerts). CSV and PDF (`reportlab`). Optional scheduled email.
- **6.4 Console polish:** search, filters, pagination, empty and error states, responsive layout, and keyboard accessibility. Keep the theme.
- **6.5 Licensing.**
  - `tools/issue_license.py` (stored in `tools/private/`, which is git-ignored; keys outside the repo) signs `{customer, seats, expiry, features[]}` with Ed25519.
  - The server verifies it with an embedded public key and enforces seats at enrollment.
  - 14-day grace period, then read-only mode. Data is never deleted because of licensing.
  - Built-in trial: 10 seats, 30 days.
  - Tests cover valid, expired, tampered, and over-seat licenses.
- **6.6 Settings pages:** SMTP, retention, consent text, branding (org name and logo), license upload, users.

**Acceptance:** an end-to-end test (or documented manual script) covers: fresh install, setup wizard, license upload, creating a group and policy, enrolling an agent, receiving an alert, and exporting a PDF report.

## 10. Phase 7 — Quality, CI, operations

- **7.1 Test coverage:** at least 80% on auth, enrollment, roles, licensing, retention, update verification, and privacy filters.
- **7.2 CI:** `.github/workflows/ci.yml` runs ruff, pytest, and pip-audit on Ubuntu, and builds the agent on `windows-latest` with the installer as an artifact.
- **7.3 Deployment:** `docker-compose.yml` (server, Postgres, Caddy), `install.sh`, a Windows `install.ps1` alternative, and a `/healthz` endpoint.
- **7.4 Backups:** `tools/backup.py` (pg_dump plus the screenshot folder) and `docs/BACKUP_RESTORE.md`. Test restore against SQLite/Postgres locally if available.
- **7.5 Versioning:** semver, `CHANGELOG.md`, and a server/agent version compatibility check in the handshake.

**Acceptance:** the CI workflow is valid, all tests pass locally, and the deployment files are complete.

## 11. Phase 8 — Technical documentation

- **8.1 Docs:** `docs/INSTALL.md` (server and agent, GPO/Intune), `docs/ADMIN_GUIDE.md`, `docs/EMPLOYEE_FAQ.md` (what the agent collects, in plain language), `docs/TROUBLESHOOTING.md` (including AV exclusions), `docs/SECURITY_OVERVIEW.md` (a one-page technical summary for customers' IT managers).
- **8.2 `docs/DATA_INVENTORY.md`.** A table of every data item the system stores: field, source, purpose, where it is stored, who can access it, retention, whether it is exportable or deletable, and whether it is on by default. Generate it from the actual code and models, and keep it accurate.
- **8.3 Editable notice text.** Load the consent screen, tray notice, and remote-control banner text from config or the DB, not hardcoded, so the wording can be changed later without code changes.

## 12. Phase 9 — Release readiness

- **9.1** `docs/RELEASE_CHECKLIST.md`: security on, clean-VM install/upgrade/uninstall, AV exclusion instructions, consent, tray icon, banner, retention, backups, trial license, docs, and demo environment. Tick off everything you could verify. Mark the rest as owner tasks.
- **9.2** A demo seed script (`tools/seed_demo.py`) that fills a demo database with realistic fake endpoints, events, and alerts for demos.
- **9.3** Update `README.md` to describe the product and give quick-start steps.

## 13. Final report (last step)

Write `docs/FINAL_REPORT.md`:
1. What was done, phase by phase, with the most important files.
2. How to run everything: dev mode, building the agent, building the installer, deploying the server, issuing a license, publishing an update.
3. Test and load-test results.
4. Deviations from this plan and why (link `DECISIONS.md`).
5. **Needs owner:** the full list from `PROGRESS.md` as clear numbered steps. It must include at least:
   - back up the Ed25519 keys (losing them means no more updates or licenses)
   - run the VM tests and AV tests
   - decide on code signing
   - install any missing tools
   - review the `product-hardening` branch and push it
6. Known limitations and suggested v2 work (WebRTC, signed builds, a native C#/Go agent, multi-tenant SaaS).

Then stop. The plan is complete.
