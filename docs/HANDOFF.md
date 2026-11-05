# Cyber Monitor — Handoff & Continuation Plan

> **Purpose of this file.** The product-hardening plan in [`PRODUCT_PLAN.md`](PRODUCT_PLAN.md) has been partially executed. **Phase 0 and Phase 1 are done** (with a few documented tails); **Phases 2–9 remain**. This document hands the work to the next engineer/AI. Read it fully, then read [`PROGRESS.md`](PROGRESS.md) (live checklist), [`DECISIONS.md`](DECISIONS.md) (why things were done a certain way), and [`AUDIT.md`](AUDIT.md) (the baseline) before touching code.
>
> **One-line resume message to give the continuing AI:**
> **`Read docs/HANDOFF.md and docs/PROGRESS.md, then continue executing docs/PRODUCT_PLAN.md from Phase 2. Work on the product-hardening branch, keep PROGRESS.md current, commit per task, never push.`**

---

## 0. Rules for the continuing AI (unchanged from PRODUCT_PLAN.md §0)

These still apply exactly. The short version:

- **Work on the `product-hardening` branch. Never push, never force-push, never rewrite history.** The owner reviews and pushes.
- **Commit after every task** with message `phase-N.M: short summary`, ending with the repo's attribution line:
  `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`
- **Keep [`PROGRESS.md`](PROGRESS.md) current after every task** (tick the box, add date + one-line note). It is the resume point.
- **Never break the app** — it must start and the tests must pass at the end of every task. Run `python -m pytest` and `python -m ruff check .` before each commit.
- **Hard rules** (no stealth, no AV/UAC evasion, no content capture / keylogging, always-visible monitoring, no feature deletions — gate conflicts behind an off-by-default switch, don't touch other repos). See PRODUCT_PLAN.md §0.4.
- **Blockers:** if something needs money, an admin install, a VM, or real accounts/credentials, don't stop — write exact owner steps under "Needs owner" in PROGRESS.md, prepare everything else, and continue.
- **Record any new decision/deviation** in [`DECISIONS.md`](DECISIONS.md) with an ID.

---

## 1. Project reality (the original plan guessed; this is what's actually here)

The plan's §1 was approximate. Verified facts (see [`AUDIT.md`](AUDIT.md)):

| Area | Reality |
|---|---|
| Server | `server/` (was `backend/`): Python 3.11, FastAPI, Uvicorn, SQLAlchemy 2, SQLite(dev)/Postgres(prod). **`server/main.py` is a ~3,650-line monolith** with flat, CWD-relative imports (`from config import settings`) — must run with CWD = `server/`. |
| Web console (the UI we invest in) | `frontend/` — **Next.js 16 / React 19 / Tailwind v4 / Three.js**. Launched by `run_system.bat` (proxies `/api/*` and `/storage/*` → `127.0.0.1:8000`). This is "the console" per owner decision **D-001** (the plan wrongly assumed vanilla JS). |
| Other UIs (kept working, not invested in) | A ~1,650-line inline HTML/JS console served by the backend at `/`; a **PyQt6** desktop console in `console/`. |
| Agent | `agent/` — Python + PyInstaller. Built binary is **`SentinelX_Agent.exe`** (plan said `employee_agent.exe`). Flat imports; `python -m agent` works via `agent/__main__.py`. |
| Ports | Dev: backend HTTP `:8000`, frontend `:3000`. Target prod: HTTPS `:8443` (cert tool exists; serving documented, not yet the default). |

---

## 2. What is DONE (Phase 0 + Phase 1) — in detail

All of this is committed on `product-hardening` (11 commits, see `git log --oneline main..product-hardening`). **50 pytest tests pass.**

### Phase 0 — Audit & baseline ✅
- **Restructured** `backend/` → `server/` via `git mv`; updated `run_system.bat`, `docker-compose.yml`, README/SETUP_GUIDE. App still imports (verified).
- **Tooling:** `pyproject.toml` (ruff + pytest config; `B008` ignored = FastAPI idiom; `pythonpath = server, agent, .`), pinned `server/requirements.txt`, `requirements-dev.txt`, `.env.example`, `.gitignore` updates, README "Developer Setup".
- **Lint baseline:** ~108–113 ruff findings remain, almost all in the `server/main.py` monolith — documented, to burn down as it's split. New code is kept lint-clean.
- **Agent dev mode:** `agent/agent.py` takes `--dev` / `--server URL` (+ `CM_SERVER_URL`); `python -m agent` runs it; dev mode skips the startup registry key.
- **Smoke tests:** `tests/test_smoke.py` (TestClient on an isolated temp SQLite DB — see `tests/conftest.py`).

### Phase 1 — Security foundation ✅ (core) + documented tails
- **1.1 Config** (`server/config.py`): env-aware (`CM_ENV=dev|prod`). `validate_production()` **refuses to start in prod** with the placeholder/short `JWT_SECRET`. The default `admin/changeme123` seed is now **dev-only** (fixes risk R-11). New settings: lockout, CORS, body-size, HSTS, `ALLOW_PUBLIC_API`, `AGENT_JWT_EXPIRE_MINUTES`.
- **1.2 TLS** (`tools/gen_certs.py`, `agent/tls_pin.py`): generate a local CA + server cert (prints the pinned SHA-256); the agent **pins the CA fingerprint** and refuses https without a valid pin (exit 2). Agent's own `requests` use `verify=`. HTTPS serving is `uvicorn ... --ssl-keyfile --ssl-certfile` (documented).
- **1.3 Enrollment** (`server/models.py` `EnrollmentToken`+`Agent`, endpoints in `main.py`, `agent/enrollment.py`, `agent/secret_store.py`): admin issues enrollment tokens → agent `POST /api/agents/enroll` → gets `agent_id` + secret (stored **DPAPI machine-scope** on Windows, dev fallback elsewhere) → exchanges for a **15-min agent JWT** (`POST /api/agents/token`, auto-refreshed) → **required on `/ws/agent_heartbeat`**. Revoke endpoint refuses new tokens/connects.
- **1.4 Auth & roles:** **argon2id** hashing with legacy-bcrypt verify + transparent rehash on login; roles mapped Owner=`SuperAdmin`/Admin=`ITStaff`/Viewer=`Viewer` (aliases in `auth.py`, D-004); **the 33 unauthenticated `/public/*` + `/ws/public/*` routes are gated behind `ALLOW_PUBLIC_API` (off by default)** — fixes Critical R-01.
- **1.5 Audit log:** `AuditLog` is append-only with an `ip` column; login/failed-login/locked + rule changes + remote/export actions audited; filterable Owner-only `GET /api/audit` (+ `/api/audit/actions`); **console Audit Log page** in the frontend (verified live).
- **1.6 Hardening:** login lockout (5/15min), security headers (nosniff, X-Frame-Options DENY, referrer-policy, COOP, permissions-policy, optional HSTS), CORS from config, max body size (413). Middleware classes at the top of `main.py`.
- **1.7 Wizard + login:** `/api/setup/status` + `/api/setup/owner` (password strength, **no default creds in prod**, refused once an Owner exists, D-007); `AppSetting` model + org name; `/api/auth/login` (JSON) + `/api/auth/me`; **auth now required on every `/api/*` route**; frontend `AuthGate` (first-run wizard OR login OR app), `lib/api.ts` (token + 401→logout), logout button, org name. **Verified live in the browser: login → dashboard → audit page.** Also fixed a pre-existing `/api/dashboard/summary` crash.

### Tests that exist (all green)
`tests/`: `test_smoke.py`, `test_config.py`, `test_security.py`, `test_tls.py`, `test_enrollment.py`, `test_agent_enrollment.py`, `test_audit.py`, `test_setup_auth.py`. `conftest.py` isolates each run to a temp SQLite DB + temp storage and seeds the dev admin.

---

## 3. Current state & how to run

- **Branch:** `product-hardening`, 11 commits ahead of `main`, **not pushed**.
- **Run everything (Windows):** `run_system.bat` → backend `:8000` + frontend `:3000`. Open http://localhost:3000. Dev login: `admin` / `changeme123`.
- **Run tests:** `python -m pytest` (from repo root). **Lint:** `python -m ruff check .`.
- **Dev deps:** `python -m pip install -r requirements-dev.txt`; server deps `server/requirements.txt` (adds `argon2-cffi`; `cryptography` used by the cert tool).
- **Key env vars** (see `.env.example`): `CM_ENV`, `JWT_SECRET`, `DATABASE_URL` (unset → SQLite), `ALLOW_PUBLIC_API`, `CORS_ORIGINS`, `AGENT_JWT_EXPIRE_MINUTES`.

### File map (the important bits)
```
server/config.py        env-aware settings + prod fail-fast
server/auth.py          argon2, JWT (user+agent), lockout, roles, password strength
server/audit.py         log_audit / log_event (append-only trail)
server/models.py        ORM incl. Agent, EnrollmentToken, AppSetting, AuditLog.ip
server/main.py          ~3,650-line monolith: middleware, all routes, inline HTML console
agent/agent.py          entry; --dev/--server/--token/--cacert/--cafp; enrollment wiring
agent/enrollment.py     enroll + cached/auto-refreshed agent JWT
agent/secret_store.py   DPAPI machine-scope secret storage (dev fallback)
agent/tls_pin.py        CA fingerprint pinning
agent/heartbeat_client.py  sends agent JWT on the WS
tools/gen_certs.py      local CA + server cert generator
frontend/lib/api.ts     token storage + apiFetch (bearer, 401→logout)
frontend/components/auth-gate.tsx   wizard / login gate
frontend/components/cyber-monitor.tsx  main console (AuditView lives here)
```

---

## 4. Decisions already made (see `DECISIONS.md` for full rationale)
D-001 Next.js is "the console" · D-002 keep `:8000/:3000` in dev, `:8443` prod later · D-003 `backend/`→`server/`, keep `frontend/` + PyQt `console/` · D-004 roles mapped not renamed · D-005 `/public/*` gated off not deleted · D-006 **auth is JWT-bearer; cookie-sessions/CSRF/TOTP deferred** · D-007 no default creds in prod, dev seed kept for tests.

---

## 5. REMAINING WORK

> For each phase below, the authoritative task detail is in [`PRODUCT_PLAN.md`](PRODUCT_PLAN.md) (§5–§13). This section adds **repo-specific grounding** and the **Phase-1 tails** the plan's phases assume are complete. Do them in order; keep PROGRESS.md updated.

### 5.0 Phase 1 tails (clear these first — later phases build on them)
1. **Auth transport (D-006):** decide whether to migrate to server-side cookie sessions + CSRF + TOTP (plan's §4 1.4) or keep JWT-bearer and document the deviation permanently. TOTP (`pyotp`) is still required for Owner per the plan. If staying bearer, at least add TOTP as a second factor and CSRF protection for any cookie that gets introduced.
2. **Global rate limiting:** add `slowapi` limits across the API (login-only lockout exists; add general limits). Add `pip-audit` to CI in Phase 7.
3. **Wizard "generate certs" step:** `tools/gen_certs.py` exists; wire a button/flow so the first-run wizard can produce certs (or clearly document it as an operator CLI step).
4. **Agent revoke → immediate socket drop:** revoke currently refuses *new* tokens/connects; dropping an already-open WS needs the connection registry from Phase 2.
5. **Thread `verify=`/ssl through the other agent modules** (`activity_monitor.py`, `remote_control.py`) once/if their endpoints get agent-auth. Currently only the heartbeat WS requires the agent JWT.
6. **Output-escaping audit** of the inline HTML console (`main.py` `@app.get("/")`) and the frontend for any `innerHTML`/`dangerouslySetInnerHTML` with untrusted data.

### 5.1 Phase 2 — Agent architecture (PRODUCT_PLAN §5)
Split the agent into **`cm-service`** (Windows service as SYSTEM: connection, auth, policy, updates, watchdog, offline queue) and **`cm-helper`** (interactive session: capture, input injection, telemetry, consent UI, tray). Repo grounding:
- Today `agent/agent.py` runs everything in one process (threads: heartbeat, remote session, activity monitor, screenshot loop). The split should keep `--dev` running both roles in one process.
- Service launches helper in the active session (`WTSGetActiveConsoleSessionId`/`WTSQueryUserToken`/`DuplicateTokenEx`/`CreateProcessAsUser`), handles `SERVICE_CONTROL_SESSIONCHANGE`, restarts dead helper with backoff.
- Named-pipe IPC (ACL = SYSTEM + session user), versioned JSON schema + unit tests.
- Offline queue (SQLite, 200 MB cap, oldest-first), heartbeat 15s, backoff+jitter (done partially in `heartbeat_client.py`), **live policy push** (per-group/agent), resource-budget logging, rotating logs in `C:\ProgramData\CyberMonitor\logs\`, service recovery, **tray icon** ("This PC is monitored by <Org> IT" + active-feature menu — see `installer/tray_icon.py` for a start).
- **Blocker for owner:** installing/testing the Windows service needs a clean VM / admin. Provide `tools/vm_test.ps1` + `docs/VM_TEST_CHECKLIST.md` and add to "Needs owner". Test in dev/console mode here.

### 5.2 Phase 3 — Packaging, installer, updates (PRODUCT_PLAN §6)
- Nuitka `--standalone` build (`tools/build_agent.ps1`), PyInstaller **onedir** fallback (never onefile). The repo currently has PyInstaller `.spec` files (gitignored by `*.spec`).
- Inno Setup `installer/agent.iss` + silent params (`/VERYSILENT /SERVER= /TOKEN= /CAFP=`) — note the agent already accepts `--server/--token/--cacert/--cafp`.
- Signing prep (`tools/sign.ps1`, `docs/SIGNING.md`) — **don't buy certs**; owner decision. Signed auto-update (Ed25519 keys **outside the repo**, `tools/make_update_keys.py`, `tools/publish_update.py`, manifest verify + rollback) with tamper tests. `docs/AV_TESTS.md`.
- **Owner blockers:** Inno Setup install, code-signing decision, back up Ed25519 keys, AV/VM tests.

### 5.3 Phase 4 — Streaming & scale (PRODUCT_PLAN §7)
- Stream modes Off/Grid/Focus (viewer-subscription controlled); adaptive quality (drop frames); skip unchanged frames (downsampled hash); **binary WebSocket frames** (relay without decoding). Current streaming is 20 FPS JPEG; relay managers live in `server/ws.py` and `server/presence.py`.
- **Postgres + Alembic** migrations (initial from current schema; indexes on `(agent_id, ts)`); SQLite still works. **Note:** several Phase-1 schema additions (`Agent`, `EnrollmentToken`, `AppSetting`, `AuditLog.ip`) were created via `Base.metadata.create_all` with no migration — the first Alembic migration must capture them.
- `Storage` interface for screenshots on disk (dated + thumbnails). Load test `tools/fake_agent.py` → `docs/LOAD_TEST.md`; add Redis pub/sub only if single-process targets fail (Redis fallback already exists in `presence.py`).

### 5.4 Phase 5 — Privacy by design (PRODUCT_PLAN §8)
- **Consent / legal text — OWNER-SUPPLIED, do NOT author (owner decision, 2026-11-06, see DECISIONS.md D-008):** the company handles employee consent and all legal/policy wording externally (purchased package). Do **not** write any legal, policy, consent, or compliance text anywhere (README, console, docs, dialogs), and do **not** build or require a first-run consent *dialog* as a hard gate. The existing `/consent` endpoint + `ConsentLog` model may remain as optional, policy-driven acknowledgement plumbing, but it is not required.
- **Visible-monitoring indicators MUST stay (non-negotiable, hard rule — no stealth):** the tray icon ("This PC is monitored by <Org> IT"), the on-screen banner during remote view/control, and the agent's normal visibility (process + Apps & Features entry) are required and must not be removed or hidden. Their *wording* is editable and owner-supplied (Phase 8.3 editable notice text) — but the indicators themselves always display.
- Data minimization + **tests proving forbidden data is never stored** (browser = domain/title/timestamps only; messaging = app/domain/duration; keyboard/mouse = counts/idle only). Audit `agent/activity_monitor.py`.
- Work-hours gating, remote-control banner + optional "employee must allow", nightly retention job (screenshots 30d / activity 90d / audit 365d), employee data export+delete (Owner, audited), optional screenshot encryption at rest (Fernet), `docs/PRIVACY_DESIGN.md`.

### 5.5 Phase 6 — Product features & licensing (PRODUCT_PLAN §9)
- Groups/departments + per-group policy + admin scoping (note `User.managed_employee_ids` + `visible_employee_ids()` already scope Managers).
- Alert channels (console/SMTP/webhook/Slack + test button) — `server/alerts.py` exists. Reports (daily/weekly, CSV + PDF via `reportlab`, optional email) — `server/ai_summary.py` has daily-report logic.
- **Licensing:** offline Ed25519 license (`tools/issue_license.py` in git-ignored `tools/private/`), seat enforcement at enrollment, 14-day grace → read-only (never delete data), trial 10 seats/30 days, tests (valid/expired/tampered/over-seat).
- Settings pages (SMTP, retention, consent text, branding, license, users) — `AppSetting` model already exists for these; org name is already wired.

### 5.6 Phase 7 — Quality, CI, ops (PRODUCT_PLAN §10)
- ≥80% coverage on auth/enrollment/roles/licensing/retention/update/privacy (good base exists). CI `.github/workflows/ci.yml` (Ubuntu: ruff/pytest/pip-audit; Windows: build agent + installer artifact). `docker-compose.yml` exists (server/Postgres/Caddy) — add `/healthz` (there's already `/health`), install scripts, `tools/backup.py` + `docs/BACKUP_RESTORE.md`, semver + CHANGELOG + handshake version check.

### 5.7 Phase 8 — Technical documentation (PRODUCT_PLAN §11)
- `docs/INSTALL.md`, `ADMIN_GUIDE.md`, `EMPLOYEE_FAQ.md`, `TROUBLESHOOTING.md`, `SECURITY_OVERVIEW.md`, **`DATA_INVENTORY.md`** (generated from the actual models — now includes `Agent`, `EnrollmentToken`, `AppSetting`, `AuditLog`, `ConsentLog`, `Screenshot`, `ActivityEvent`, etc.), editable notice text from config/DB (consent/tray/banner) — `AppSetting` is the place for this.

### 5.8 Phase 9 — Release readiness (PRODUCT_PLAN §12) + Final report (§13)
- `docs/RELEASE_CHECKLIST.md`, `tools/seed_demo.py` (demo data), update `README.md`. Then write `docs/FINAL_REPORT.md` per §13 (what was done, how to run/build/deploy, test + load-test results, deviations → DECISIONS.md, **Needs owner** list, known limitations + v2 ideas).

---

## 6. Gotchas the next engineer must know
- **`server/main.py` is a 3,650-line monolith** with flat imports; it must run with CWD = `server/`. Splitting it is encouraged but do it incrementally and keep tests green. The lint baseline lives here.
- **Tests isolate the DB** via `tests/conftest.py` (sets `DATABASE_URL`/`STORAGE_ROOT` to a temp dir *before* importing `main`). Follow that pattern for new tests; the dev admin (`admin`/`changeme123`) is seeded only when `CM_ENV` is not `prod`.
- **`.gitignore` has a Python `lib/` rule** that was wrongly hiding `frontend/lib/` — a `!frontend/lib/` exception was added. Don't re-break it. Also `*.spec` is ignored (PyInstaller specs), `*.db`, `server/*.db`, `tools/private/`, `*.pem/*.key/*.crt`, `.cybermonitor-keys/`.
- **Agent flat imports:** `agent/` modules import each other by bare name; `python -m agent` works through `agent/__main__.py` which puts the dir on `sys.path`. Phase 2's package split will change this.
- **`/public/*` is gated OFF** by default — the inline HTML console at `/` won't fully work unless `ALLOW_PUBLIC_API=true`. That's intended (D-005). The Next.js console uses `/api/*` and is unaffected.
- **No Alembic yet** — schema changes so far used `create_all`. Phase 4.5 must baseline the current schema (including Phase-1 tables) in the first migration.
- **Line endings:** git warns LF→CRLF on Windows; harmless.
- **A dev backend may still be running** from a prior session on a throwaway DB (`server/cm_devrun.db`, gitignored). Use `run_system.bat` for the real thing.

## 7. Suggested order of attack
1. Phase 1 tails §5.0 (esp. TOTP/CSRF decision, slowapi) — small, closes the security story.
2. Phase 2 (agent service/helper split) — biggest architectural piece; unblocks revoke-socket-drop and installer.
3. Phase 3 (packaging/installer/updates), then 4 (scale), 5 (privacy), 6 (features/licensing), 7 (CI/ops), 8 (docs), 9 (release) + FINAL_REPORT.

Good luck. Keep PROGRESS.md honest — half-done is fine, silently-broken is not.
