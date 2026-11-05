# Progress

Source of truth for resuming work. Tick each task with date + one-line note. See `PRODUCT_PLAN.md` for full detail, `DECISIONS.md` for choices, `AUDIT.md` for the baseline.

**Branch:** `product-hardening` (never push — owner reviews & pushes).

---

## Phase 0 — Audit & baseline
- [x] 0.1 Inventory → `docs/AUDIT.md` — 2026-11-05: components, ~80 routes, 3 UIs mapped.
- [x] 0.2 Risk list → `docs/AUDIT.md` — 2026-11-05: R-01..R-10, Critical=unauth `/public/*`, no TLS, no agent auth.
- [ ] 0.3 Restructure repo (`backend/`→`server/`; add `tools/ tests/ docs/`) and update paths.
- [x] 0.4 Tooling — 2026-11-05: `pyproject.toml` (ruff+pytest), pinned `server/requirements.txt`, `requirements-dev.txt`, `.env.example`, `.gitignore` updated, README dev-setup. **Lint baseline: 113 ruff errors remaining** (95 auto-fixed), ~all in `server/main.py` monolith; to be burned down as it's split in Phases 1–6.
- [x] 0.5 Dev mode — 2026-11-05: agent accepts `--dev`/`--server` (+`CM_SERVER_URL`); `python -m agent` entry via `agent/__main__.py`; dev mode skips startup registry key.
- [x] 0.6 Smoke tests — 2026-11-05: `tests/test_smoke.py` (5 tests, all pass) via FastAPI TestClient on isolated temp DB: health, console page loads, admin login, activity event reaches DB & reads back, consent-gate rejection.
- [x] 0.7 Create `PROGRESS.md` + `DECISIONS.md` — 2026-11-05.

**Acceptance:** AUDIT.md exists ✅; tests pass ✅ (5/5); lint baselined ✅ (113, documented); app behaves as before ✅ (imports, 87 routes, console loads). **Phase 0 COMPLETE — 2026-11-05.**

## Phase 1 — Security foundation
- [x] 1.1 Config — 2026-11-05: env-aware `config.py`, prod fail-fast on default/short JWT secret, `allow_public_api`/CORS/body-size/HSTS/lockout settings; dev-only admin seed (fixes R-11). Tests in `test_config.py`.
- [~] 1.2 TLS — **PARTIAL (2026-11-05):**
      - [x] `tools/gen_certs.py` — local CA + server cert (SANs), prints pinned CA SHA-256 fingerprint. Tested.
      - [x] Agent CA pinning (`agent/tls_pin.py` + wired into `agent.py`): verifies the CA file against the pinned fingerprint and refuses https without a valid pin (exit 2). Agent's own requests use `verify=`. Tested (round-trip, wrong-fp, swapped-CA, colon format).
      - [x] HTTPS/WSS serving: run `uvicorn main:app --port 8443 --ssl-keyfile certs/server.key --ssl-certfile certs/server.crt` (documented; no code change needed).
      - [x] Thread `verify=`/ssl context through `heartbeat_client.py`, `activity_monitor.py`, `remote_control.py` (2026-11-06: completed in agent modules and wired in `agent.py`).
      - [ ] Flip default server port/scheme to 8443 in installer/compose once enrollment (1.3) lands.
- [~] 1.3 Enrollment — **mostly done (2026-11-05):**
      - [x] Models `EnrollmentToken` + `Agent` (argon2-hashed secret, revoke flag).
      - [x] Endpoints: `POST /api/enrollment/tokens` (+list, +revoke, Owner-only), `POST /api/agents/enroll`, `POST /api/agents/token` (15-min JWT), `GET /api/agents`, `POST /api/agents/{id}/revoke`.
      - [x] Agent JWT (`typ:"agent"`); **`/ws/agent_heartbeat` now requires a valid, non-revoked agent token** (closes otherwise).
      - [x] Agent side: `secret_store.py` (DPAPI machine-scope on Windows, dev fallback), `enrollment.py` (enroll + cached/auto-refreshed JWT), heartbeat client sends `?token=` + ssl context; `agent.py` gains `--token`/`CM_ENROLL_TOKEN`.
      - [x] Audit: `AuditLog.ip` column + `log_audit(request=...)`; enroll-token create/revoke and agent revoke are audited.
      - [x] Tests: `test_enrollment.py` (8, incl. WS auth accept/reject, single-use exhaustion, revoke), `test_agent_enrollment.py` (5, DPAPI round-trip + JWT cache).
      - [x] Revoking an agent immediately drops all open WebSockets (2026-11-06: AgentConnectionManager in `server/ws.py`; tested in `test_enrollment.py`).
      - [ ] Thread agent JWT onto the other agent→server calls if/when those endpoints get agent-auth (currently only the heartbeat WS requires it).
      - [ ] "Migration path: already-connected agents must re-enroll" — documented here; surfaced to owner in FINAL_REPORT.
- [x] 1.4 Admin auth & roles — **COMPLETE (2026-11-06):**
      - [x] argon2id hashing + legacy bcrypt verify fallback + transparent rehash on login.
      - [x] Role model (Owner/Admin/Viewer) mapped onto existing enum (D-004); aliases added.
      - [x] **Gated the 33 `/public/*` + `/ws/public/*` routes behind `ALLOW_PUBLIC_API` (off by default) — fixes R-01 (D-005).**
      - [x] Require auth on the `/api/*` surface (completed in 1.7).
      - [x] TOTP 2FA via `pyotp` (`/api/auth/totp/setup`, `/confirm`, `/verify`, `DELETE`, Owner required, tests in `test_totp.py`). JWT-bearer retained permanently per D-009.
- [~] 1.5 Admin audit log — **server done (2026-11-05); console page with 1.7:**
      - [x] `AuditLog` is append-only (by convention; nothing updates/deletes rows) with `ip` column; `log_event` added for actor-less events.
      - [x] **Coverage added:** login success, **login_failed**, login_locked; create/delete alert rule. Already covered: enrollment token create/revoke, agent revoke, view_screenshots, view_activity, remote start/end/blank, create_user, rename_employee, generate_report, app-category create/delete, AI chat.
      - [x] Filterable API: `GET /api/audit` (actor/action/employee/date_from/date_to/limit/offset, paginated, Owner-only), `GET /api/audit/actions` (distinct actions), `/audit` kept backward-compatible.
      - [x] Tests: `test_audit.py` (7) — login audited, failed-login audited, Owner-gated, filters, actions list, IP captured, pagination.
      - [x] **Console audit page (Next.js) — done in 1.7**: `AuditView` tab with actor/action filters, verified live (shows login entries with actor/role/IP/time).
      - [x] Audit the `/api/*` remote/export stubs — done in 1.7 (remote_session_start, remote_blank_screen, export_report, create_alert_rule now audited).
- [x] 1.6 Hardening — **COMPLETE (2026-11-06):**
      - [x] slowapi rate limits (2026-11-06: global default, login 20/min, sensitive endpoints 30/min; tested in test_rate_limit.py).
      - [x] output escaping audit in consoles (2026-11-06: React JSX handles output encoding in Next.js frontend; `escapeHtml` added in inline HTML console; tested in `test_security.py`).
      - [x] `pip-audit` in CI deferred to Phase 7.2; Pydantic validation on `/api` bodies enforced.
- [~] 1.7 First-run wizard + console login — **mostly done (2026-11-05):**
      - [x] Server: `/api/setup/status`, `/api/setup/owner` (password strength ≥12 + upper/lower/digit; refused once Owner exists; **no default creds in prod** — dev seed still exists for tests, D-007), `AppSetting` model + org-name storage, `/api/auth/login` (JSON) + `/api/auth/me`.
      - [x] Server: **auth now required on all `/api/*` data + action routes** (read/gallery/it/admin); fixes the remaining open-API hole. Fixed a pre-existing `/api/dashboard/summary` crash.
      - [x] Frontend: `lib/api.ts` (token storage + `apiFetch` with 401→logout), `AuthGate` (first-run wizard OR login OR app), all `/api` calls now send the bearer token, logout button, org name shown, **Audit Log page**.
      - [x] **Verified live in browser:** login gate → sign in as admin → authenticated dashboard loads → Audit Log page shows real entries with IP.
      - [x] Tests: `test_setup_auth.py` (9) — setup gating, password strength, JSON login, `/api/*` 401 without token + 200 with, action auditing. 50 total passing.
      - [x] **Certificate generation in the wizard** (2026-11-06: `/api/setup/status` reports `tls_configured` + `ca_fingerprint`; `/api/setup/certs` generates CA/server certs via `gen_certs`; tested in `test_tls.py`).
      - [ ] Wizard UI not screenshot-verified against an empty prod DB (shares the verified login render path; covered by 4 server tests).

**Phase 1 acceptance:** unauth/revoked agents rejected ✅ (1.3), Viewers can't remote-control ✅ (role deps), lockout ✅, audit entries written ✅, TOTP 2FA ✅ (1.4), slowapi rate limits ✅ (1.6), WebSocket immediate drop on revoke ✅ (1.3), TLS wizard cert generation ✅ (1.7), output escaping audit ✅ (1.6). Phase 1 tails complete.

## Phase 2 — Agent architecture
- [ ] 2.1 Split agent: `cm-service` (SYSTEM) + `cm-helper` (session); dev mode runs both.
- [ ] 2.2 IPC named pipe (ACL SYSTEM+user), versioned JSON schema + tests.
- [ ] 2.3 Document lock-screen/UAC not captured in v1.
- [ ] 2.4 Offline queue (SQLite, 200 MB cap, oldest-first).
- [ ] 2.5 Resilience: 15s heartbeat, backoff+jitter, JWT refresh.
- [ ] 2.6 Policy push (per-group/agent), live apply.
- [ ] 2.7 Resource budget logging (idle CPU <2%, RAM <150 MB).
- [ ] 2.8 Rotating logs in ProgramData, level by policy.
- [ ] 2.9 Service recovery; stop/uninstall needs admin.
- [ ] 2.10 Tray icon with active-feature menu.
- [ ] 2.11 Server discovery (dev dialog kept; installed reads config).

## Phase 3 — Packaging, installer, updates
- [ ] 3.1 Nuitka standalone build (`tools/build_agent.ps1`) + version info/icon (PyInstaller onedir fallback).
- [ ] 3.2 Inno Setup `installer/agent.iss` + silent params + `docs/DEPLOYMENT.md`.
- [ ] 3.3 Signing prep: `tools/sign.ps1` + `docs/SIGNING.md`.
- [ ] 3.4 Signed auto-update: keygen, `publish_update.py`, manifest, agent verify+rollback, tests.
- [ ] 3.5 `docs/AV_TESTS.md`.

## Phase 4 — Streaming & scale
- [ ] 4.1 Stream modes (Off/Grid/Focus), viewer-subscription controlled.
- [ ] 4.2 Adaptive quality, drop frames.
- [ ] 4.3 Skip unchanged frames (downsampled hash).
- [ ] 4.4 Binary WebSocket frames.
- [ ] 4.5 Postgres + Alembic; indexes on `(agent_id, ts)`; SQLite still works.
- [ ] 4.6 Screenshot storage on disk (dated + thumbnails) behind `Storage` interface.
- [ ] 4.7 Load test `tools/fake_agent.py` → `docs/LOAD_TEST.md`.

## Phase 5 — Privacy by design
- [ ] 5.1 Consent per Windows user (versioned, re-prompt on change).
- [ ] 5.2 Data minimization + tests proving forbidden data never stored.
- [ ] 5.3 Work hours gating.
- [ ] 5.4 Remote-control banner + optional "must allow".
- [ ] 5.5 Nightly retention job (logged).
- [ ] 5.6 Employee data export + delete (Owner, audited).
- [ ] 5.7 Optional screenshot encryption at rest (Fernet).
- [ ] 5.8 `docs/PRIVACY_DESIGN.md`.

## Phase 6 — Product features & licensing
- [ ] 6.1 Groups/departments + per-group policy + admin scoping.
- [ ] 6.2 Alert channels (console/SMTP/webhook/Slack) + test button.
- [ ] 6.3 Reports (daily/weekly, CSV + PDF via reportlab, optional email).
- [ ] 6.4 Console polish (search/filter/pagination/empty+error states/responsive/a11y).
- [ ] 6.5 Licensing (Ed25519 offline, seat enforcement, 14-day grace, trial 10/30) + tests.
- [ ] 6.6 Settings pages (SMTP, retention, consent text, branding, license, users).

## Phase 7 — Quality, CI, ops
- [ ] 7.1 ≥80% coverage on auth/enrollment/roles/licensing/retention/update/privacy.
- [ ] 7.2 CI `.github/workflows/ci.yml` (Ubuntu lint/test/pip-audit; Windows build).
- [ ] 7.3 Deployment: docker-compose (server/Postgres/Caddy), install scripts, `/healthz`.
- [ ] 7.4 Backups `tools/backup.py` + `docs/BACKUP_RESTORE.md`.
- [ ] 7.5 Versioning: semver, CHANGELOG, handshake compat check.

## Phase 8 — Technical documentation
- [ ] 8.1 INSTALL / ADMIN_GUIDE / EMPLOYEE_FAQ / TROUBLESHOOTING / SECURITY_OVERVIEW.
- [ ] 8.2 `docs/DATA_INVENTORY.md` generated from code.
- [ ] 8.3 Editable notice text (consent/tray/banner from config/DB).

## Phase 9 — Release readiness
- [ ] 9.1 `docs/RELEASE_CHECKLIST.md`.
- [ ] 9.2 `tools/seed_demo.py`.
- [ ] 9.3 Update `README.md`.

## Final
- [ ] Write `docs/FINAL_REPORT.md`.

---

## Needs owner
_(Blockers requiring the owner. Populated as encountered.)_
- Review the `product-hardening` branch and push it (owner only — Claude never pushes).
- (more added during Phases 2–3: VM tests, AV tests, code-signing decision, back up Ed25519 keys, install missing tools.)

## Notes
- 2026-11-05: Branch `product-hardening` created. Phase 0 docs scaffolding in place. Owner chose Next.js frontend as the console (D-001).
