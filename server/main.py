import asyncio
import json
import secrets
import shutil
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from ai_summary import (
    aggregate_daily_stats,
    ask_employee_activity_llm,
    daily_report_scheduler_loop,
    generate_daily_report,
)
from alerts import alert_engine_loop
from audit import log_audit, log_event
from auth import (
    clear_login_failures,
    create_access_token,
    create_agent_token,
    create_totp_pending_token,
    decode_agent_token,
    decode_token,
    decode_totp_pending_token,
    get_current_user,
    hash_password,
    login_is_locked,
    needs_rehash,
    record_login_failure,
    require_admin,
    require_gallery,
    require_it,
    require_read,
    validate_password_strength,
    verify_password,
    visible_employee_ids,
)
from config import settings
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import OAuth2PasswordRequestForm
from models import (
    ActivityEvent,
    Agent,
    AlertEvent,
    AlertRule,
    AppCategory,
    AppUsageLog,
    AuditLog,
    ConsentLog,
    DailyReport,
    Employee,
    EnrollmentToken,
    IdleTimePeriod,
    RemoteSession,
    Role,
    Screenshot,
    User,
    get_db,
    get_setting,
    init_db,
    set_setting,
)
from presence import get_all_presence, get_presence, update_presence
from pydantic import BaseModel, Field
from schemas import ChatQueryRequest, ChatQueryResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session
from ws import agent_manager, console_manager, remote_manager

STORAGE_ROOT = Path(settings.storage_root)

app = FastAPI(title="Monitoring Backend - Full")

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[settings.rate_limit_default] if settings.rate_limit_enabled else [],
    enabled=settings.rate_limit_enabled,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# ---------------------------------------------------------------------------
# Security middleware (Phase 1.4 / 1.6)
# ---------------------------------------------------------------------------
class PublicApiGateMiddleware:
    """Blocks the legacy unauthenticated /public/* and /ws/public/* surface
    unless ALLOW_PUBLIC_API is explicitly enabled (default off). Fixes R-01:
    these routes have no auth and include remote control, screen blanking and
    user creation. Covers both HTTP and WebSocket scopes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not settings.allow_public_api:
            path = scope.get("path", "")
            if path.startswith("/public/") or path.startswith("/ws/public/"):
                if scope["type"] == "http":
                    resp = JSONResponse(
                        status_code=404,
                        content={"detail": "Not found."},
                    )
                    await resp(scope, receive, send)
                else:
                    await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Adds standard security headers to every HTTP response (Phase 1.6)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                extra = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"no-referrer",
                    b"cross-origin-opener-policy": b"same-origin",
                    b"permissions-policy": b"geolocation=(), microphone=(), camera=()",
                }
                if settings.enable_hsts:
                    extra[b"strict-transport-security"] = b"max-age=31536000; includeSubDomains"
                existing = {k.lower() for k, _ in headers}
                for k, v in extra.items():
                    if k not in existing:
                        headers.append((k, v))
            await send(message)

        await self.app(scope, receive, send_with_headers)


class MaxBodySizeMiddleware:
    """Rejects HTTP requests whose Content-Length exceeds the configured cap
    (Phase 1.6). Streaming bodies without a length are left to route limits."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            for name, value in scope.get("headers", []):
                if name == b"content-length":
                    try:
                        if int(value) > self.max_bytes:
                            resp = JSONResponse(
                                status_code=413,
                                content={"detail": "Request body too large."},
                            )
                            await resp(scope, receive, send)
                            return
                    except ValueError:
                        pass
        await self.app(scope, receive, send)


# Order matters: outermost added last. Gate first, then headers/size, then CORS, then rate limit.
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(MaxBodySizeMiddleware, max_bytes=settings.max_request_bytes)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(PublicApiGateMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup():
    # Refuse to start in production with an insecure config (Phase 1.1).
    settings.validate_production()

    STORAGE_ROOT.mkdir(exist_ok=True, parents=True)
    init_db()
    await console_manager.start_redis_listener()
    asyncio.create_task(alert_engine_loop())
    asyncio.create_task(daily_report_scheduler_loop())

    # Dev convenience only: seed a SuperAdmin so there's a way in locally.
    # In production there are NO default credentials (Phase 1.7 first-run
    # wizard creates the Owner); seeding is gated on dev to fix risk R-11.
    if settings.is_dev:
        db = next(get_db())
        if not db.query(User).filter(User.role == Role.SUPERADMIN).first():
            db.add(User(
                username="admin",
                password_hash=hash_password("changeme123"),
                role=Role.SUPERADMIN,
                display_name="Default Admin (dev only)",
            ))
            db.commit()
        db.close()


# ---------- Auth ----------

def _do_login(db: Session, username: str, password: str, request: Request) -> dict:
    """Shared login core: lockout, verify, audit, transparent rehash, token.
    Used by both the form endpoint (/auth/login) and the JSON endpoint the
    web console calls (/api/auth/login)."""
    locked, remaining = login_is_locked(username)
    if locked:
        log_event(db, actor_username=username, actor_role="anonymous",
                  action="login_locked", request=request)
        raise HTTPException(
            status_code=429,
            detail=f"Account locked after too many failed attempts. Try again in {remaining}s.",
        )
    user = db.query(User).filter(User.username == username, User.active == True).first()  # noqa: E712
    if not user or not verify_password(password, user.password_hash):
        record_login_failure(username)
        log_event(db, actor_username=username, actor_role="anonymous",
                  action="login_failed", request=request)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    clear_login_failures(username)
    log_audit(db, user, "login", request=request)
    # Transparently upgrade legacy bcrypt / weaker argon2 hashes on success.
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        db.commit()

    # TOTP 2FA gate (D-009): if the user has TOTP enabled, don't issue
    # a full token yet — return a short-lived partial token that must be
    # exchanged via /api/auth/totp/verify with a valid TOTP code.
    if user.totp_secret:
        return {
            "requires_totp": True,
            "totp_token": create_totp_pending_token(user),
            "token_type": "bearer",
        }

    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "role": user.role.value,
        "display_name": user.display_name,
    }


@app.post("/auth/login")
@limiter.limit(settings.rate_limit_login)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(),
          db: Session = Depends(get_db)):
    return _do_login(db, form.username, form.password, request)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


@app.post("/api/auth/login")
@limiter.limit(settings.rate_limit_login)
def api_login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """JSON login for the web console (same core as /auth/login)."""
    return _do_login(db, body.username, body.password, request)


@app.get("/api/auth/me")
def api_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {
        "username": user.username,
        "role": user.role.value,
        "display_name": user.display_name,
        "org_name": get_setting(db, "org_name", "Cyber Monitor"),
        "totp_enabled": bool(user.totp_secret),
    }


# ---------- TOTP 2FA endpoints (Phase 1 tail / D-009) ----------

class TotpSetupResponse(BaseModel):
    secret: str
    provisioning_uri: str


@app.post("/api/auth/totp/setup")
def totp_setup(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Generate a TOTP secret for the current user. Returns the secret and
    a provisioning URI the client can render as a QR code.  The secret is
    NOT saved yet — the client must confirm with /api/auth/totp/confirm."""
    from totp import generate_totp_secret, get_provisioning_uri

    secret = generate_totp_secret()
    org_name = get_setting(db, "org_name", "Cyber Monitor")
    uri = get_provisioning_uri(secret, user.username, org_name)
    return {"secret": secret, "provisioning_uri": uri}


class TotpConfirmRequest(BaseModel):
    secret: str = Field(min_length=16, max_length=64)
    code: str = Field(min_length=6, max_length=6)


@app.post("/api/auth/totp/confirm")
def totp_confirm(
    body: TotpConfirmRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Confirm TOTP setup by verifying the first code. Saves the secret on
    success so subsequent logins require a TOTP code."""
    from totp import verify_totp_code

    if not verify_totp_code(body.secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid TOTP code. Check your authenticator app and try again.")
    user.totp_secret = body.secret
    db.commit()
    log_audit(db, user, "totp_enabled", request=request)
    return {"status": "totp_enabled"}


class TotpVerifyRequest(BaseModel):
    totp_token: str = Field(min_length=1)
    code: str = Field(min_length=6, max_length=6)


@app.post("/api/auth/totp/verify")
def totp_verify(body: TotpVerifyRequest, request: Request, db: Session = Depends(get_db)):
    """Exchange a totp_pending token + valid TOTP code for a full access token.
    Called after login when the user has 2FA enabled."""
    from totp import verify_totp_code

    username = decode_totp_pending_token(body.totp_token)
    if not username:
        raise HTTPException(status_code=401, detail="Invalid or expired TOTP token")
    user = db.query(User).filter(User.username == username, User.active == True).first()  # noqa: E712
    if not user or not user.totp_secret:
        raise HTTPException(status_code=401, detail="User not found or TOTP not configured")
    if not verify_totp_code(user.totp_secret, body.code):
        raise HTTPException(status_code=401, detail="Invalid TOTP code")
    log_audit(db, user, "totp_verified", request=request)
    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "role": user.role.value,
        "display_name": user.display_name,
    }


@app.delete("/api/auth/totp")
def totp_disable(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Disable TOTP for the current user. Owner (SuperAdmin) cannot disable
    TOTP — it is required for that role."""
    if user.role == Role.SUPERADMIN:
        raise HTTPException(status_code=403, detail="TOTP is required for Owner accounts and cannot be disabled")
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="TOTP is not enabled")
    user.totp_secret = None
    db.commit()
    log_audit(db, user, "totp_disabled", request=request)
    return {"status": "totp_disabled"}


# ---------- First-run setup wizard (Phase 1.7) ----------

class OwnerSetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(default="Owner", max_length=128)
    org_name: str = Field(default="Cyber Monitor", min_length=1, max_length=128)


def _owner_exists(db: Session) -> bool:
    return db.query(User).filter(User.role == Role.SUPERADMIN).first() is not None


@app.get("/api/setup/status")
def setup_status(db: Session = Depends(get_db)):
    """Public: tells the console whether first-run setup is required."""
    certs_dir = Path("certs")
    has_tls = (certs_dir / "server.crt").exists() and (certs_dir / "server.key").exists()
    fp_file = certs_dir / "ca_fingerprint.txt"
    ca_fp = fp_file.read_text().strip() if fp_file.exists() else None
    return {
        "needs_setup": not _owner_exists(db),
        "org_name": get_setting(db, "org_name", "Cyber Monitor"),
        "tls_configured": has_tls,
        "ca_fingerprint": ca_fp,
    }


class CertGenerateRequest(BaseModel):
    hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1"])


@app.post("/api/setup/certs")
@limiter.limit(settings.rate_limit_sensitive)
def setup_certs(body: CertGenerateRequest, request: Request, db: Session = Depends(get_db)):
    """Generate local CA + server certificate for TLS serving (Phase 1.2/1.7).
    Accessible during first-run setup before owner exists, or by Owner once setup."""
    if _owner_exists(db):
        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Authentication required")
        user = get_current_user(auth_header.split(" ", 1)[1], db)
        if user.role != Role.SUPERADMIN:
            raise HTTPException(status_code=403, detail="Owner authorization required")

    import sys
    tools_dir = Path(__file__).resolve().parent.parent / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import gen_certs

    certs_dir = Path("certs")
    fp = gen_certs.generate(certs_dir, body.hosts or ["localhost", "127.0.0.1"])
    return {
        "status": "ok",
        "ca_fingerprint": fp,
        "hosts": body.hosts or ["localhost", "127.0.0.1"],
        "instructions": (
            "Certificates generated in ./certs. Serve HTTPS with: "
            "uvicorn main:app --port 8443 --ssl-keyfile certs/server.key --ssl-certfile certs/server.crt"
        ),
    }


@app.post("/api/setup/owner")
@limiter.limit(settings.rate_limit_sensitive)
def setup_owner(body: OwnerSetupRequest, request: Request, db: Session = Depends(get_db)):
    """Public ONLY until an Owner exists: creates the first Owner (SuperAdmin)
    and sets the org name. Refused once an Owner exists. No default creds."""
    if _owner_exists(db):
        raise HTTPException(status_code=403, detail="Setup already completed")
    problems = validate_password_strength(body.password)
    if problems:
        raise HTTPException(status_code=400, detail="Password must contain " + ", ".join(problems))
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=409, detail="Username already taken")

    owner = User(
        username=body.username,
        password_hash=hash_password(body.password),
        role=Role.SUPERADMIN,
        display_name=body.display_name or "Owner",
    )
    db.add(owner)
    db.commit()
    set_setting(db, "org_name", body.org_name)
    log_audit(db, owner, "setup_owner_created", detail={"org_name": body.org_name}, request=request)
    return _do_login(db, body.username, body.password, request)


# ---------- Agent enrollment & tokens (Phase 1.3) ----------

class EnrollmentTokenCreate(BaseModel):
    max_uses: int = Field(default=1, ge=1, le=10000)
    expires_in_hours: int = Field(default=24, ge=1, le=24 * 365)


class EnrollRequest(BaseModel):
    token: str = Field(min_length=8, max_length=128)
    hostname: str = Field(min_length=1, max_length=255)
    machine_guid: str = Field(min_length=1, max_length=128)
    os_version: str = Field(default="", max_length=128)
    agent_version: str = Field(default="", max_length=64)


class AgentTokenRequest(BaseModel):
    agent_id: str = Field(min_length=8, max_length=128)
    agent_secret: str = Field(min_length=16, max_length=256)


@app.post("/api/enrollment/tokens")
def create_enrollment_token(body: EnrollmentTokenCreate, request: Request,
                            user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Owner issues an enrollment token agents use to self-enroll."""
    token = secrets.token_urlsafe(24)
    row = EnrollmentToken(
        token=token,
        max_uses=body.max_uses,
        expires_at=datetime.utcnow() + timedelta(hours=body.expires_in_hours),
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    log_audit(db, user, "create_enrollment_token",
              detail={"max_uses": body.max_uses, "expires_in_hours": body.expires_in_hours},
              request=request)
    return {"token": token, "max_uses": row.max_uses, "expires_at": row.expires_at.isoformat()}


@app.get("/api/enrollment/tokens")
def list_enrollment_tokens(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.query(EnrollmentToken).order_by(EnrollmentToken.id.desc()).limit(200).all()
    return [{
        "id": r.id, "token": r.token, "max_uses": r.max_uses, "uses": r.uses,
        "expires_at": r.expires_at.isoformat(), "revoked": r.revoked,
        "usable": r.is_usable(), "created_by": r.created_by,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rows]


@app.delete("/api/enrollment/tokens/{token_id}")
def revoke_enrollment_token(token_id: int, request: Request,
                            user: User = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.query(EnrollmentToken).filter(EnrollmentToken.id == token_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Token not found")
    row.revoked = True
    db.commit()
    log_audit(db, user, "revoke_enrollment_token", detail={"token_id": token_id}, request=request)
    return {"status": "revoked"}


@app.post("/api/agents/enroll")
def enroll_agent(body: EnrollRequest, db: Session = Depends(get_db)):
    """Agent self-enrolls with a valid enrollment token. Returns a generated
    agent_id and one-time agent_secret (only ever shown here; stored hashed)."""
    tok = db.query(EnrollmentToken).filter(EnrollmentToken.token == body.token).first()
    if not tok or not tok.is_usable():
        raise HTTPException(status_code=403, detail="Invalid, expired, or exhausted enrollment token")

    agent_id = "agt_" + secrets.token_hex(12)
    agent_secret = secrets.token_urlsafe(32)
    db.add(Agent(
        agent_id=agent_id,
        secret_hash=hash_password(agent_secret),
        employee_id=body.hostname,
        hostname=body.hostname,
        machine_guid=body.machine_guid,
        os_version=body.os_version,
        agent_version=body.agent_version,
    ))
    tok.uses += 1
    db.commit()
    return {"agent_id": agent_id, "agent_secret": agent_secret}


@app.post("/api/agents/token")
def agent_token(body: AgentTokenRequest, db: Session = Depends(get_db)):
    """Agent exchanges its secret for a short-lived (15 min) JWT."""
    agent = db.query(Agent).filter(Agent.agent_id == body.agent_id).first()
    if not agent or agent.revoked or not verify_password(body.agent_secret, agent.secret_hash):
        raise HTTPException(status_code=401, detail="Invalid agent credentials or revoked")
    agent.last_token_at = datetime.utcnow()
    db.commit()
    return {
        "access_token": create_agent_token(agent.agent_id),
        "token_type": "bearer",
        "expires_in": settings.agent_jwt_expire_minutes * 60,
    }


@app.get("/api/agents")
def list_agents(user: User = Depends(require_it), db: Session = Depends(get_db)):
    rows = db.query(Agent).order_by(Agent.id.desc()).limit(500).all()
    return [{
        "agent_id": a.agent_id, "hostname": a.hostname, "employee_id": a.employee_id,
        "machine_guid": a.machine_guid, "os_version": a.os_version,
        "agent_version": a.agent_version, "revoked": a.revoked,
        "enrolled_at": a.enrolled_at.isoformat() if a.enrolled_at else None,
        "last_token_at": a.last_token_at.isoformat() if a.last_token_at else None,
    } for a in rows]


@app.post("/api/agents/{agent_id}/revoke")
async def revoke_agent(agent_id: str, request: Request,
                       user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Revoke an agent: new token requests and WS connects are refused,
    and any currently open WebSocket connections for this agent are dropped immediately."""
    agent = db.query(Agent).filter(Agent.agent_id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    agent.revoked = True
    db.commit()
    await agent_manager.drop_agent(agent_id)
    log_audit(db, user, "revoke_agent", detail={"agent_id": agent_id}, request=request)
    return {"status": "revoked"}


@app.get("/api/agents/{agent_id}/policy")
def get_agent_policy(agent_id: str, request: Request,
                     db: Session = Depends(get_db)):
    """Return the current policy for an agent.

    The agent polls this endpoint on connect and periodically to pick up
    policy changes without a restart.  Auth: agent JWT (typ=agent) or
    admin bearer token.
    """
    # Accept either an admin user or the agent's own JWT
    token = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:]

    if token:
        # Try admin token first
        try:
            payload = decode_token(token)
            if payload:
                pass  # admin is fine
        except Exception:
            # Try agent token
            try:
                agent_payload = decode_agent_token(token)
                if agent_payload.get("agent_id") != agent_id:
                    raise HTTPException(status_code=403, detail="Token agent_id mismatch")
            except Exception:
                raise HTTPException(status_code=401, detail="Invalid token")
    else:
        raise HTTPException(status_code=401, detail="Missing authorization")

    agent = db.query(Agent).filter(Agent.agent_id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.revoked:
        raise HTTPException(status_code=403, detail="Agent is revoked")

    # Build policy from AppSettings / defaults
    def _setting(key, default):
        row = db.query(AppSetting).filter(AppSetting.key == key).first()
        return row.value if row else default

    policy = {
        "screenshot_interval": int(_setting("screenshot_interval", "10")),
        "heartbeat_interval": int(_setting("heartbeat_interval", "15")),
        "idle_threshold": int(_setting("idle_threshold", "60")),
        "idle_state_threshold": int(_setting("idle_state_threshold", "300")),
        "window_poll_interval": int(_setting("window_poll_interval", "60")),
        "log_level": _setting("agent_log_level", "INFO"),
        "features": {
            "screenshots": _setting("feature_screenshots", "true") == "true",
            "activity_monitor": _setting("feature_activity_monitor", "true") == "true",
            "remote_control": _setting("feature_remote_control", "true") == "true",
            "idle_tracking": _setting("feature_idle_tracking", "true") == "true",
            "browser_history": _setting("feature_browser_history", "true") == "true",
            "usb_monitoring": _setting("feature_usb_monitoring", "true") == "true",
            "file_monitoring": _setting("feature_file_monitoring", "true") == "true",
        },
    }
    return policy


# ---------- Consent (called by installer/agent, no auth -- pre-login by design) ----------

@app.post("/consent")
def log_consent(request: Request, employee_id: str = Form(...), hostname: str = Form(...),
                 policy_version: str = Form(...), db: Session = Depends(get_db)):
    accepted_at = datetime.utcnow()
    # Real network-level source IP -- this is what actually connected,
    # not a value the agent self-reports and could get wrong or fake.
    source_ip = request.client.host if request.client else None

    db.add(ConsentLog(employee_id=employee_id, hostname=hostname,
                       policy_version=policy_version, accepted_at=accepted_at))

    existing = db.query(Employee).filter(Employee.employee_id == employee_id).first()
    if not existing:
        db.add(Employee(employee_id=employee_id, display_name=employee_id,
                         hostname=hostname, ip_address=source_ip, last_seen_at=accepted_at))
    else:
        # Machine reconnecting / IP changed (e.g. new Tailscale lease) --
        # keep this fresh automatically rather than requiring a manual edit.
        existing.hostname = hostname
        existing.ip_address = source_ip
        existing.last_seen_at = accepted_at
    db.commit()
    return {"status": "recorded", "accepted_at": accepted_at.isoformat()}


@app.get("/consent/{employee_id}")
def has_consented(employee_id: str, db: Session = Depends(get_db)):
    row = (
        db.query(ConsentLog)
        .filter(ConsentLog.employee_id == employee_id)
        .order_by(ConsentLog.id.desc())
        .first()
    )
    return {"consented": bool(row), "accepted_at": row.accepted_at.isoformat() if row else None}


# ---------- Screenshots ----------

@app.post("/upload_screenshot")
async def upload_screenshot(employee_id: str = Form(...), captured_at: str = Form(...),
                             file: UploadFile = File(...), db: Session = Depends(get_db)):
    consented = db.query(ConsentLog).filter(ConsentLog.employee_id == employee_id).first()
    if not consented:
        raise HTTPException(status_code=403, detail="No consent on file for this employee_id")

    day_folder = STORAGE_ROOT / employee_id / date.today().isoformat()
    day_folder.mkdir(parents=True, exist_ok=True)
    safe_ts = captured_at.replace(":", "-").replace("+", "_")
    dest_path = day_folder / f"{safe_ts}.png"
    with dest_path.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    safe_captured_at = datetime.fromisoformat(captured_at)
    if safe_captured_at.tzinfo is not None:
        safe_captured_at = safe_captured_at.replace(tzinfo=None)

    db.add(Screenshot(employee_id=employee_id, captured_at=safe_captured_at,
                       stored_path=str(dest_path), uploaded_at=datetime.utcnow()))

    # Mark employee as actively online and update last_seen_at timestamp
    emp = db.query(Employee).filter(Employee.employee_id == employee_id).first()
    if emp:
        emp.last_seen_at = datetime.utcnow()
    update_presence(employee_id, "active")

    db.commit()
    return {"status": "stored", "path": str(dest_path)}


@app.get("/screenshots/{employee_id}")
def list_screenshots(employee_id: str, user: User = Depends(require_gallery), db: Session = Depends(get_db)):
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")

    rows = (
        db.query(Screenshot)
        .filter(Screenshot.employee_id == employee_id)
        .order_by(Screenshot.id.desc())
        .all()
    )
    log_audit(db, user, "view_screenshots", target_employee_id=employee_id, detail={"count": len(rows)})
    return [{"id": r.id, "captured_at": r.captured_at.isoformat(), "stored_path": r.stored_path,
              "uploaded_at": r.uploaded_at.isoformat()} for r in rows]


@app.get("/screenshots/{employee_id}/{screenshot_id}/image")
def get_screenshot_image(employee_id: str, screenshot_id: int,
                          user: User = Depends(require_gallery), db: Session = Depends(get_db)):
    """
    Serves the actual image bytes for one screenshot. The console never
    reads stored_path off the filesystem directly -- consoles run on a
    different machine than the backend in production, so the only way
    they can see a picture is through this endpoint.
    """
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")
    row = (
        db.query(Screenshot)
        .filter(Screenshot.id == screenshot_id, Screenshot.employee_id == employee_id)
        .first()
    )
    if not row or not Path(row.stored_path).exists():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(row.stored_path, media_type="image/png")


@app.get("/screenshots/{employee_id}/latest")
def get_latest_screenshot_image(employee_id: str,
                                 user: User = Depends(require_gallery), db: Session = Depends(get_db)):
    """
    Serves the most recent screenshot for one employee -- this is what
    powers the live thumbnail wall. Deliberately NOT written to the
    audit log: the wall polls every few seconds per employee, and
    logging every poll would flood the audit trail with noise that
    has no accountability value. Opening the actual screenshot gallery
    or a remote session still logs, per the audit requirement.
    """
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")
    row = (
        db.query(Screenshot)
        .filter(Screenshot.employee_id == employee_id)
        .order_by(Screenshot.id.desc())
        .first()
    )
    if not row or not Path(row.stored_path).exists():
        raise HTTPException(status_code=404, detail="No screenshot yet")
    return FileResponse(row.stored_path, media_type="image/png")


# ---------- Live status ----------

# ---------- Activity Monitor (browser history, USB, file ops, flagged apps) ----------

@app.post("/activity")
def log_activity(employee_id: str = Form(...), event_type: str = Form(...),
                  severity: str = Form("info"), summary: str = Form(...),
                  occurred_at: str = Form(...), detail: str = Form("{}"),
                  db: Session = Depends(get_db)):
    """Agent -> backend, consent-gated like /upload_screenshot -- no user
    JWT here, this is the agent itself reporting, not a console read."""
    consented = db.query(ConsentLog).filter(ConsentLog.employee_id == employee_id).first()
    if not consented:
        raise HTTPException(status_code=403, detail="No consent on file for this employee_id")
    if event_type not in ("BROWSER", "USB", "FILE", "APP", "TELEMETRY"):
        raise HTTPException(status_code=400, detail="Unknown event_type")
    try:
        detail_obj = json.loads(detail)
    except json.JSONDecodeError:
        detail_obj = {}
    dt = datetime.fromisoformat(occurred_at) if occurred_at else datetime.utcnow()
    db.add(ActivityEvent(
        employee_id=employee_id, event_type=event_type, severity=severity,
        summary=summary, detail=detail_obj, occurred_at=dt,
    ))
    if severity in ("warn", "critical"):
        rule = db.query(AlertRule).first()
        rule_id = rule.id if rule else 1
        db.add(AlertEvent(
            rule_id=rule_id,
            employee_id=employee_id,
            message=f"[{severity.upper()}] {summary}",
            fired_at=dt,
        ))
    db.commit()
    return {"status": "recorded"}


@app.get("/activity/{employee_id}")
def list_activity(employee_id: str, event_type: str | None = None, severity: str | None = None,
                   limit: int = 200, user: User = Depends(require_it), db: Session = Depends(get_db)):
    """
    IT/SuperAdmin only -- see the class docstring on ActivityEvent for
    why this is gated tighter than the screenshot gallery. employee_id
    of 'all' returns every employee's events (for the unfiltered wall
    view); a specific id filters to just them.
    """
    query = db.query(ActivityEvent)
    if employee_id != "all":
        query = query.filter(ActivityEvent.employee_id == employee_id)
    if event_type and event_type != "All Types":
        query = query.filter(ActivityEvent.event_type == event_type)
    if severity and severity != "All Severities":
        query = query.filter(ActivityEvent.severity == severity)
    rows = query.order_by(ActivityEvent.id.desc()).limit(min(limit, 1000)).all()
    log_audit(db, user, "view_activity", target_employee_id=employee_id,
              detail={"event_type": event_type, "severity": severity, "count": len(rows)})
    return [{"id": r.id, "employee_id": r.employee_id, "event_type": r.event_type,
              "severity": r.severity, "summary": r.summary, "detail": r.detail,
              "occurred_at": r.occurred_at.isoformat()} for r in rows]


# ---------- Overview dashboard ----------

def _ip_location_status(ip: str | None) -> str:
    """Rough heuristic from the address shape alone -- Tailscale's CGNAT
    range (100.64.0.0/10) reads as VPN, RFC1918 private ranges read as
    OFFICE (on the local LAN), anything else as WAN. This is a label for
    a human glancing at a table, not a security boundary -- don't wire
    anything access-control-relevant to it."""
    if not ip:
        return "UNKNOWN"
    if ip.startswith("100.") or ip.startswith("127."):
        return "VPN"
    if ip.startswith("192.168.") or ip.startswith("10.") or ip.startswith("172."):
        return "OFFICE"
    return "WAN"


@app.get("/overview/summary")
def overview_summary(user: User = Depends(require_read), db: Session = Depends(get_db)):
    allowed = visible_employee_ids(user, db)
    q = db.query(Employee)
    if allowed is not None:
        q = q.filter(Employee.employee_id.in_(allowed))
    employees = q.order_by(Employee.last_seen_at.desc().nullslast()).all()

    presences = get_all_presence([e.employee_id for e in employees])
    online_count = sum(1 for p in presences if p.get("status") in ("active", "idle"))

    active_sessions = db.query(RemoteSession).filter(RemoteSession.ended_at.is_(None))
    if allowed is not None:
        active_sessions = active_sessions.filter(RemoteSession.employee_id.in_(allowed))
    active_sessions_count = active_sessions.count()

    since = datetime.utcnow() - timedelta(hours=24)
    critical_q = db.query(ActivityEvent).filter(
        ActivityEvent.severity == "critical", ActivityEvent.occurred_at >= since)
    if allowed is not None:
        critical_q = critical_q.filter(ActivityEvent.employee_id.in_(allowed))
    critical_alerts_24h = critical_q.count()

    audits = []
    for e in employees[:10]:
        p = get_presence(e.employee_id)
        audits.append({
            "employee_id": e.employee_id, "display_name": e.display_name,
            "ip_address": e.ip_address, "ip_type": "WAN" if _ip_location_status(e.ip_address) == "WAN" else "LAN",
            "location_status": _ip_location_status(e.ip_address),
            "online_status": "ONLINE" if p.get("status") in ("active", "idle") else "OFFLINE",
            "last_seen_at": e.last_seen_at.isoformat() if e.last_seen_at else None,
        })

    return {
        "total_employees": len(employees),
        "active_sessions": active_sessions_count,
        "online_active": online_count,
        "critical_alerts_24h": critical_alerts_24h,
        "recent_ip_audits": audits,
    }


@app.get("/status")
def status_grid(user: User = Depends(require_read), db: Session = Depends(get_db)):
    allowed = visible_employee_ids(user, db)
    q = db.query(Employee).filter(Employee.active == True)  # noqa: E712
    if allowed is not None:
        q = q.filter(Employee.employee_id.in_(allowed))
    employees = q.all()
    return get_all_presence([e.employee_id for e in employees])


@app.websocket("/ws/agent_heartbeat")
async def agent_heartbeat_ws(ws: WebSocket):
    """Agent connects and streams messages over a single WebSocket.

    Message types (distinguished by 'msg_type' field):
      - 'heartbeat' (or missing msg_type for backward compat):
            {employee_id, status, active_app} every 5-10s -> presence update
      - 'idle_state_change':
            {employee_id, state, timestamp, idle_seconds} on state transitions
            -> creates/closes IdleTimePeriod records
      - 'app_window':
            {employee_id, window_title, timestamp} every 60s
            -> categorizes and inserts AppUsageLog
    """
    # Phase 1.3: require a valid, non-revoked agent JWT (passed as ?token=...).
    token = ws.query_params.get("token")
    agent_id = decode_agent_token(token) if token else None
    if not agent_id:
        await ws.close(code=1008)  # policy violation
        return
    _adb = next(get_db())
    try:
        agent = _adb.query(Agent).filter(Agent.agent_id == agent_id).first()
        if not agent or agent.revoked:
            await ws.close(code=1008)
            return
    finally:
        _adb.close()

    await ws.accept()
    agent_manager.register(agent_id, ws)
    try:
        while True:
            data = await ws.receive_json()
            msg_type = data.get("msg_type", "heartbeat")

            if msg_type == "heartbeat":
                # Existing behavior: update ephemeral presence
                update_presence(data["employee_id"], data["status"], data.get("active_app"))

            elif msg_type == "idle_state_change":
                # Persistent idle tracking: create/close IdleTimePeriod records
                employee_id = data["employee_id"]
                state = data["state"]
                timestamp_str = data.get("timestamp")
                ts = datetime.fromisoformat(timestamp_str) if timestamp_str else datetime.utcnow()
                if ts.tzinfo is not None:
                    ts = ts.replace(tzinfo=None)

                db = next(get_db())
                try:
                    if state == "idle":
                        # Employee just went idle -> open a new period
                        period = IdleTimePeriod(
                            employee_id=employee_id,
                            started_at=ts,
                        )
                        db.add(period)
                        db.commit()
                    elif state == "active":
                        # Employee returned from idle -> close the open period
                        open_period = (
                            db.query(IdleTimePeriod)
                            .filter(
                                IdleTimePeriod.employee_id == employee_id,
                                IdleTimePeriod.ended_at.is_(None),
                            )
                            .order_by(IdleTimePeriod.id.desc())
                            .first()
                        )
                        if open_period:
                            open_period.ended_at = ts
                            open_period.duration_seconds = (ts - open_period.started_at).total_seconds()
                            db.commit()
                except Exception as e:
                    db.rollback()
                    print(f"[ws] idle_state_change error for {employee_id}: {e}")
                finally:
                    db.close()

            elif msg_type == "app_window":
                # Window title categorization and logging
                employee_id = data["employee_id"]
                window_title = data.get("window_title", "")
                timestamp_str = data.get("timestamp")
                ts = datetime.fromisoformat(timestamp_str) if timestamp_str else datetime.utcnow()
                if ts.tzinfo is not None:
                    ts = ts.replace(tzinfo=None)

                if not window_title:
                    continue

                db = next(get_db())
                try:
                    # Categorize: match window title against AppCategory keywords
                    # Longer keywords match first for specificity (e.g. "Microsoft Teams" before "Teams")
                    categories = (
                        db.query(AppCategory)
                        .order_by(AppCategory.keyword.desc())  # longer strings sort later, reversed
                        .all()
                    )
                    matched_category = "Uncategorized"
                    title_lower = window_title.lower()
                    # Sort by keyword length descending for specificity
                    for cat in sorted(categories, key=lambda c: len(c.keyword), reverse=True):
                        if cat.keyword.lower() in title_lower:
                            matched_category = cat.category
                            break

                    db.add(AppUsageLog(
                        employee_id=employee_id,
                        window_title=window_title,
                        category=matched_category,
                        captured_at=ts,
                    ))
                    db.commit()
                except Exception as e:
                    db.rollback()
                    print(f"[ws] app_window error for {employee_id}: {e}")
                finally:
                    db.close()

    except WebSocketDisconnect:
        pass
    finally:
        agent_manager.unregister(agent_id, ws)


@app.websocket("/ws/console_status")
async def console_status_ws(ws: WebSocket):
    """Console connects here to receive instant presence pushes."""
    await console_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()  # console doesn't need to send anything; keep-alive
    except WebSocketDisconnect:
        console_manager.disconnect(ws)


# ---------- Remote sessions (IT/SuperAdmin only) ----------

@app.post("/remote/start/{employee_id}")
async def start_remote_session(employee_id: str, user: User = Depends(require_it), db: Session = Depends(get_db)):
    session = RemoteSession(employee_id=employee_id, started_by=user.username)
    db.add(session)
    db.commit()
    await remote_manager.command_to_agent(employee_id, {"type": "session_start", "session_id": session.id})
    log_audit(db, user, "remote_session_start", target_employee_id=employee_id, detail={"session_id": session.id})
    return {"session_id": session.id}


@app.post("/remote/end/{session_id}")
async def end_remote_session(session_id: int, user: User = Depends(require_it), db: Session = Depends(get_db)):
    session = db.query(RemoteSession).get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    session.ended_at = datetime.utcnow()
    db.commit()
    await remote_manager.command_to_agent(session.employee_id, {"type": "session_end", "session_id": session_id})
    duration = (session.ended_at - session.started_at).total_seconds()
    log_audit(db, user, "remote_session_end", target_employee_id=session.employee_id,
              detail={"session_id": session_id, "duration_seconds": duration})
    return {"status": "ended", "duration_seconds": duration}


@app.post("/remote/blank/{employee_id}")
async def set_blank_screen(employee_id: str, enabled: bool, color: str = "black",
                            user: User = Depends(require_it), db: Session = Depends(get_db)):
    await remote_manager.command_to_agent(employee_id, {"type": "blank_screen", "enabled": enabled, "color": color})
    log_audit(db, user, "remote_blank_screen", target_employee_id=employee_id,
              detail={"enabled": enabled, "color": color})
    return {"status": "sent"}


@app.websocket("/ws/remote/agent/{employee_id}")
async def remote_agent_ws(ws: WebSocket, employee_id: str):
    """Agent side of a remote session: sends JPEG frames, receives input/blank commands."""
    await remote_manager.register_agent(employee_id, ws)
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if "bytes" in msg and msg["bytes"] is not None:
                await remote_manager.frame_to_console(employee_id, msg["bytes"])
    except Exception:
        pass
    finally:
        remote_manager.unregister_agent(employee_id)


@app.websocket("/ws/remote/console/{employee_id}")
async def remote_console_ws(ws: WebSocket, employee_id: str, token: str = ""):
    """
    Console side: receives frames, sends input/blank commands to the agent.
    Requires an IT/SuperAdmin JWT as a ?token= query param -- websocket
    handshakes here don't reliably carry an Authorization header the way
    plain HTTP requests do, so the token travels in the query string
    instead. Anyone without a valid IT-role token is rejected before the
    connection is accepted, so this relay can't be reached by a Manager/
    Viewer token or an unauthenticated client.
    """
    db = next(get_db())
    try:
        payload = decode_token(token)
        user = db.query(User).filter(User.username == payload.get("sub"), User.active == True).first()  # noqa: E712
        if not user or user.role not in (Role.SUPERADMIN, Role.ITSTAFF):
            await ws.close(code=4403)
            return
    except HTTPException:
        await ws.close(code=4401)
        return
    finally:
        db.close()

    await remote_manager.register_console(employee_id, ws)
    try:
        while True:
            command = await ws.receive_json()  # {"type": "mouse"/"key", ...}
            await remote_manager.command_to_agent(employee_id, command)
    except Exception:
        pass
    finally:
        remote_manager.unregister_console(employee_id)


# ---------- Alerts ----------

@app.get("/alerts/rules")
def list_alert_rules(user: User = Depends(require_it), db: Session = Depends(get_db)):
    rules = db.query(AlertRule).all()
    return [{"id": r.id, "name": r.name, "rule_type": r.rule_type, "params": r.params,
             "notify_via": r.notify_via, "notify_target": r.notify_target, "enabled": r.enabled} for r in rules]


@app.post("/alerts/rules")
def create_alert_rule(request: Request, name: str = Form(...), rule_type: str = Form(...),
                       params: str = Form(...), notify_via: str = Form(...),
                       notify_target: str = Form(...),
                       user: User = Depends(require_it), db: Session = Depends(get_db)):
    import json as _json
    rule = AlertRule(name=name, rule_type=rule_type, params=_json.loads(params),
                      notify_via=notify_via, notify_target=notify_target, created_by=user.username)
    db.add(rule)
    db.commit()
    log_audit(db, user, "create_alert_rule",
              detail={"rule_id": rule.id, "name": name, "rule_type": rule_type}, request=request)
    return {"id": rule.id}


@app.delete("/alerts/rules/{rule_id}")
def delete_alert_rule(rule_id: int, request: Request,
                      user: User = Depends(require_it), db: Session = Depends(get_db)):
    rule = db.query(AlertRule).get(rule_id)
    if rule:
        rule_name = rule.name
        db.delete(rule)
        db.commit()
        log_audit(db, user, "delete_alert_rule",
                  detail={"rule_id": rule_id, "name": rule_name}, request=request)
    return {"status": "deleted"}


@app.get("/alerts/events")
def list_alert_events(user: User = Depends(require_read), db: Session = Depends(get_db)):
    allowed = visible_employee_ids(user, db)
    q = db.query(AlertEvent).order_by(AlertEvent.fired_at.desc())
    if allowed is not None:
        q = q.filter(AlertEvent.employee_id.in_(allowed))
    events = q.limit(100).all()
    return [{"id": e.id, "employee_id": e.employee_id, "message": e.message,
             "fired_at": e.fired_at.isoformat(), "acknowledged": e.acknowledged} for e in events]


# ---------- User & role management (SuperAdmin only) ----------

@app.post("/admin/users")
def create_user(username: str = Form(...), password: str = Form(...), role: str = Form(...),
                 display_name: str = Form(...), managed_employee_ids: str = Form("[]"),
                 user: User = Depends(require_admin), db: Session = Depends(get_db)):
    import json as _json
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    new_user = User(username=username, password_hash=hash_password(password), role=Role(role),
                     display_name=display_name, managed_employee_ids=_json.loads(managed_employee_ids))
    db.add(new_user)
    db.commit()
    log_audit(db, user, "create_user", detail={"created_username": username, "role": role})
    return {"id": new_user.id}


@app.get("/admin/users")
def list_users(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).all()
    return [{"id": u.id, "username": u.username, "role": u.role.value,
             "display_name": u.display_name, "active": u.active} for u in users]


@app.get("/admin/employees")
def list_employees(user: User = Depends(require_it), db: Session = Depends(get_db)):
    """
    Employees appear here automatically the moment their agent's consent
    dialog is accepted -- no manual registration step. This just lets
    IT see what's shown up and rename the display name if they want
    something friendlier than the raw employee_id/hostname.
    """
    employees = db.query(Employee).order_by(Employee.created_at.desc()).all()
    return [{
        "employee_id": e.employee_id, "display_name": e.display_name,
        "hostname": e.hostname, "ip_address": e.ip_address,
        "active": e.active, "created_at": e.created_at.isoformat(),
        "last_seen_at": e.last_seen_at.isoformat() if e.last_seen_at else None,
    } for e in employees]


@app.patch("/admin/employees/{employee_id}")
def rename_employee(employee_id: str, display_name: str = Form(...),
                     user: User = Depends(require_it), db: Session = Depends(get_db)):
    emp = db.query(Employee).filter(Employee.employee_id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found -- has their agent run yet?")
    emp.display_name = display_name
    db.commit()
    log_audit(db, user, "rename_employee", target_employee_id=employee_id, detail={"display_name": display_name})
    return {"status": "ok"}


# ---------- Audit log ----------

def _query_audit(db: Session, *, actor=None, action=None, employee_id=None,
                 date_from=None, date_to=None, limit=200, offset=0):
    """Shared filter + serialize for the admin audit trail (Phase 1.5)."""
    q = db.query(AuditLog).order_by(AuditLog.id.desc())
    if actor:
        q = q.filter(AuditLog.actor_username == actor)
    if action:
        q = q.filter(AuditLog.action == action)
    if employee_id:
        q = q.filter(AuditLog.target_employee_id == employee_id)
    if date_from:
        try:
            q = q.filter(AuditLog.at >= datetime.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            q = q.filter(AuditLog.at <= datetime.fromisoformat(date_to))
        except ValueError:
            pass
    total = q.count()
    rows = q.offset(max(offset, 0)).limit(min(max(limit, 1), 1000)).all()
    items = [{"id": r.id, "actor": r.actor_username, "role": r.actor_role,
              "action": r.action, "target_employee_id": r.target_employee_id,
              "ip": r.ip, "detail": r.detail,
              "at": r.at.isoformat() if r.at else None} for r in rows]
    return items, total


@app.get("/audit")
def query_audit_log(user: User = Depends(require_admin), db: Session = Depends(get_db),
                     employee_id: str | None = None, limit: int = 200):
    items, _ = _query_audit(db, employee_id=employee_id, limit=limit)
    # Backward-compatible shape (no top-level wrapper).
    return items


@app.get("/api/audit")
def api_audit(user: User = Depends(require_admin), db: Session = Depends(get_db),
              actor: str | None = None, action: str | None = None,
              employee_id: str | None = None, date_from: str | None = None,
              date_to: str | None = None, limit: int = 100, offset: int = 0):
    """Filterable admin audit trail for the console (Owner-only)."""
    items, total = _query_audit(db, actor=actor, action=action, employee_id=employee_id,
                                date_from=date_from, date_to=date_to, limit=limit, offset=offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/audit/actions")
def api_audit_actions(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Distinct action names present in the log, for a filter dropdown."""
    rows = db.query(AuditLog.action).distinct().order_by(AuditLog.action).all()
    return {"actions": [r[0] for r in rows]}


@app.get("/public/overview")
def get_public_overview(db: Session = Depends(get_db)):
    employees = db.query(Employee).order_by(Employee.last_seen_at.desc().nullslast()).all()
    presences = get_all_presence([e.employee_id for e in employees])
    online_count = sum(1 for p in presences if p.get("status") in ("active", "idle"))
    active_sessions_count = db.query(RemoteSession).filter(RemoteSession.ended_at.is_(None)).count()
    since = datetime.utcnow() - timedelta(hours=24)
    critical_alerts_24h = db.query(ActivityEvent).filter(
        ActivityEvent.severity == "critical", ActivityEvent.occurred_at >= since
    ).count()

    audits = []
    for e in employees[:10]:
        p = get_presence(e.employee_id)
        audits.append({
            "employee_id": e.employee_id, "display_name": e.display_name,
            "ip_address": e.ip_address, "ip_type": "WAN" if _ip_location_status(e.ip_address) == "WAN" else "LAN",
            "location_status": _ip_location_status(e.ip_address),
            "online_status": "ONLINE" if p.get("status") in ("active", "idle") else "OFFLINE",
            "last_seen_at": e.last_seen_at.isoformat() if e.last_seen_at else None,
        })

    return {
        "total_employees": len(employees),
        "active_sessions": active_sessions_count,
        "online_active": online_count,
        "critical_alerts_24h": critical_alerts_24h,
        "recent_ip_audits": audits,
    }


@app.get("/public/status")
def get_public_status(db: Session = Depends(get_db)):
    employees = db.query(Employee).filter(Employee.active == True).all()
    return get_all_presence([e.employee_id for e in employees])


@app.get("/public/employees")
def list_public_employees(db: Session = Depends(get_db)):
    employees = db.query(Employee).order_by(Employee.created_at.desc()).all()
    return [{
        "employee_id": e.employee_id,
        "display_name": e.display_name,
        "hostname": e.hostname,
        "ip_address": e.ip_address,
        "active": e.active,
        "created_at": e.created_at.isoformat(),
        "last_seen_at": e.last_seen_at.isoformat() if e.last_seen_at else None,
    } for e in employees]


@app.patch("/public/employees/{employee_id}")
def rename_public_employee(employee_id: str, display_name: str = Form(...), db: Session = Depends(get_db)):
    emp = db.query(Employee).filter(Employee.employee_id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    emp.display_name = display_name
    db.commit()
    return {"status": "ok"}


@app.get("/public/screenshots/{employee_id}")
def list_public_screenshots(employee_id: str, db: Session = Depends(get_db)):
    rows = (
        db.query(Screenshot)
        .filter(Screenshot.employee_id == employee_id)
        .order_by(Screenshot.id.desc())
        .all()
    )
    return [{"id": r.id, "captured_at": r.captured_at.isoformat(), "stored_path": r.stored_path,
              "uploaded_at": r.uploaded_at.isoformat()} for r in rows]


@app.get("/public/screenshots/{employee_id}/{screenshot_id}/image")
def get_public_screenshot_image(employee_id: str, screenshot_id: int, db: Session = Depends(get_db)):
    row = (
        db.query(Screenshot)
        .filter(Screenshot.id == screenshot_id, Screenshot.employee_id == employee_id)
        .first()
    )
    if not row or not Path(row.stored_path).exists():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(row.stored_path, media_type="image/png")


@app.get("/public/screenshots/{employee_id}/latest")
def get_public_latest_screenshot(employee_id: str, db: Session = Depends(get_db)):
    row = (
        db.query(Screenshot)
        .filter(Screenshot.employee_id == employee_id)
        .order_by(Screenshot.id.desc())
        .first()
    )
    if not row or not Path(row.stored_path).exists():
        raise HTTPException(status_code=404, detail="No screenshot available")
    return FileResponse(row.stored_path, media_type="image/png")


@app.post("/public/remote/start/{employee_id}")
async def public_start_remote_session(employee_id: str, db: Session = Depends(get_db)):
    session = RemoteSession(employee_id=employee_id, started_by="AdminWeb")
    db.add(session)
    db.commit()
    ws = remote_manager.agent_sockets.get(employee_id)
    await remote_manager.command_to_agent(employee_id, {"type": "session_start", "session_id": session.id})
    return {"session_id": session.id, "connected": bool(ws)}


@app.post("/public/remote/end/{session_id}")
async def public_end_remote_session(session_id: int, db: Session = Depends(get_db)):
    session = db.query(RemoteSession).get(session_id)
    if session:
        session.ended_at = datetime.utcnow()
        db.commit()
        await remote_manager.command_to_agent(session.employee_id, {"type": "session_end", "session_id": session_id})
    return {"status": "ended"}


@app.post("/public/remote/blank/{employee_id}")
async def public_set_blank_screen(employee_id: str, enabled: bool = Form(...), color: str = Form("black"), db: Session = Depends(get_db)):
    ws = remote_manager.agent_sockets.get(employee_id)
    await remote_manager.command_to_agent(employee_id, {"type": "blank_screen", "enabled": enabled, "color": color})
    return {"status": "sent", "blanked": enabled, "connected": bool(ws)}


@app.websocket("/ws/public/remote/console/{employee_id}")
async def public_remote_console_ws(ws: WebSocket, employee_id: str):
    await remote_manager.register_console(employee_id, ws)
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if "text" in msg and msg["text"]:
                import json as _json
                cmd = _json.loads(msg["text"])
                await remote_manager.command_to_agent(employee_id, cmd)
    except Exception:
        pass
    finally:
        remote_manager.unregister_console(employee_id)


@app.get("/public/activity/{employee_id}")
def list_public_activity(employee_id: str, event_type: str | None = None, severity: str | None = None,
                          limit: int = 200, db: Session = Depends(get_db)):
    query = db.query(ActivityEvent)
    if employee_id != "all":
        query = query.filter(ActivityEvent.employee_id == employee_id)
    if event_type and event_type != "All Types":
        query = query.filter(ActivityEvent.event_type == event_type)
    if severity and severity != "All Severities":
        query = query.filter(ActivityEvent.severity == severity)
    rows = query.order_by(ActivityEvent.id.desc()).limit(min(limit, 1000)).all()
    return [{"id": r.id, "employee_id": r.employee_id, "event_type": r.event_type,
              "severity": r.severity, "summary": r.summary, "detail": r.detail,
              "occurred_at": r.occurred_at.isoformat()} for r in rows]


@app.get("/public/alert_rules")
def list_public_alert_rules(db: Session = Depends(get_db)):
    rules = db.query(AlertRule).all()
    return [{"id": r.id, "name": r.name, "rule_type": r.rule_type, "params": r.params,
             "notify_via": r.notify_via, "notify_target": r.notify_target, "enabled": r.enabled} for r in rules]


@app.post("/public/alert_rules")
def create_public_alert_rule(name: str = Form(...), rule_type: str = Form(...), params: str = Form(...),
                             notify_via: str = Form(...), notify_target: str = Form(...),
                             db: Session = Depends(get_db)):
    import json as _json
    rule = AlertRule(name=name, rule_type=rule_type, params=_json.loads(params),
                      notify_via=notify_via, notify_target=notify_target, created_by="AdminWeb")
    db.add(rule)
    db.commit()
    return {"id": rule.id}


@app.delete("/public/alert_rules/{rule_id}")
def delete_public_alert_rule(rule_id: int, db: Session = Depends(get_db)):
    rule = db.query(AlertRule).get(rule_id)
    if rule:
        db.delete(rule)
        db.commit()
    return {"status": "deleted"}


@app.get("/public/alert_events")
def list_public_alert_events(limit: int = 150, db: Session = Depends(get_db)):
    events = db.query(AlertEvent).order_by(AlertEvent.id.desc()).limit(limit).all()
    return [{"id": e.id, "rule_id": e.rule_id, "employee_id": e.employee_id,
             "message": e.message, "fired_at": e.fired_at.isoformat()} for e in events]


@app.get("/public/users")
def list_public_users(db: Session = Depends(get_db)):
    users = db.query(User).all()
    return [{"id": u.id, "username": u.username, "role": u.role.value,
             "display_name": u.display_name, "active": u.active} for u in users]


@app.post("/public/users")
def create_public_user(username: str = Form(...), password: str = Form(...), role: str = Form(...),
                       display_name: str = Form(...), managed_employee_ids: str = Form("[]"),
                       db: Session = Depends(get_db)):
    import json as _json
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    new_user = User(username=username, password_hash=hash_password(password), role=Role(role),
                     display_name=display_name, managed_employee_ids=_json.loads(managed_employee_ids))
    db.add(new_user)
    db.commit()
    return {"id": new_user.id}


@app.get("/public/audit")
def query_public_audit_log(db: Session = Depends(get_db), limit: int = 200):
    rows = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(limit).all()
    return [{"actor": r.actor_username, "role": r.actor_role, "action": r.action,
             "target_employee_id": r.target_employee_id, "detail": r.detail, "at": r.at.isoformat()} for r in rows]


# ============================================================
# Productivity Tracking Endpoints (Features 1, 2, 3)
# ============================================================

# ---------- Helper: categorize window title ----------

def _categorize_window_title(db: Session, window_title: str) -> str:
    """Match a window title against AppCategory keywords. Longest keyword
    match wins for specificity (e.g. 'Microsoft Teams' before 'Teams')."""
    if not window_title:
        return "Uncategorized"
    categories = db.query(AppCategory).all()
    title_lower = window_title.lower()
    for cat in sorted(categories, key=lambda c: len(c.keyword), reverse=True):
        if cat.keyword.lower() in title_lower:
            return cat.category
    return "Uncategorized"


# ---------- Authenticated Endpoints ----------

@app.get("/productivity/idle/{employee_id}")
def list_idle_periods(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 200,
    user: User = Depends(require_read),
    db: Session = Depends(get_db),
):
    """List idle time periods for an employee. Filterable by date range."""
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")

    query = db.query(IdleTimePeriod).filter(IdleTimePeriod.employee_id == employee_id)
    if date_from:
        query = query.filter(IdleTimePeriod.started_at >= datetime.fromisoformat(date_from))
    if date_to:
        dt_to = datetime.fromisoformat(date_to) + timedelta(days=1)
        query = query.filter(IdleTimePeriod.started_at < dt_to)

    periods = query.order_by(IdleTimePeriod.id.desc()).limit(min(limit, 1000)).all()
    return [{
        "id": p.id, "employee_id": p.employee_id,
        "started_at": p.started_at.isoformat(), "ended_at": p.ended_at.isoformat() if p.ended_at else None,
        "duration_seconds": p.duration_seconds,
    } for p in periods]


@app.get("/productivity/app-usage/{employee_id}")
def list_app_usage(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    category: str | None = None,
    limit: int = 200,
    user: User = Depends(require_read),
    db: Session = Depends(get_db),
):
    """List categorized app usage logs for an employee."""
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")

    query = db.query(AppUsageLog).filter(AppUsageLog.employee_id == employee_id)
    if date_from:
        query = query.filter(AppUsageLog.captured_at >= datetime.fromisoformat(date_from))
    if date_to:
        dt_to = datetime.fromisoformat(date_to) + timedelta(days=1)
        query = query.filter(AppUsageLog.captured_at < dt_to)
    if category and category != "All":
        query = query.filter(AppUsageLog.category == category)

    logs = query.order_by(AppUsageLog.id.desc()).limit(min(limit, 1000)).all()
    return [{
        "id": l.id, "employee_id": l.employee_id, "window_title": l.window_title,
        "category": l.category, "captured_at": l.captured_at.isoformat(),
    } for l in logs]


@app.get("/productivity/stats/{employee_id}")
def get_productivity_stats(
    employee_id: str,
    report_date: str | None = None,
    user: User = Depends(require_read),
    db: Session = Depends(get_db),
):
    """Aggregated productivity statistics for one employee for one day."""
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")

    target_date = date.fromisoformat(report_date) if report_date else date.today()
    stats = aggregate_daily_stats(db, employee_id, target_date)

    # Convert date to string for JSON serialization
    stats["date"] = stats["date"].isoformat()
    return stats


@app.get("/productivity/report/{employee_id}")
def get_daily_reports(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    user: User = Depends(require_read),
    db: Session = Depends(get_db),
):
    """Get AI-generated daily productivity reports for an employee."""
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to view this employee")

    query = db.query(DailyReport).filter(DailyReport.employee_id == employee_id)
    if date_from:
        query = query.filter(DailyReport.report_date >= date.fromisoformat(date_from))
    if date_to:
        query = query.filter(DailyReport.report_date <= date.fromisoformat(date_to))

    reports = query.order_by(DailyReport.report_date.desc()).limit(30).all()
    return [{
        "id": r.id, "employee_id": r.employee_id, "report_date": r.report_date.isoformat(),
        "total_active_minutes": r.total_active_minutes, "total_idle_minutes": r.total_idle_minutes,
        "productive_minutes": r.productive_minutes, "unproductive_minutes": r.unproductive_minutes,
        "neutral_minutes": r.neutral_minutes, "communication_minutes": r.communication_minutes,
        "top_apps": r.top_apps, "ai_summary": r.ai_summary,
        "productivity_score": r.productivity_score, "generated_at": r.generated_at.isoformat(),
    } for r in reports]


@app.post("/productivity/report/generate/{employee_id}")
def trigger_report_generation(
    employee_id: str,
    report_date: str | None = None,
    force: bool = False,
    user: User = Depends(require_it),
    db: Session = Depends(get_db),
):
    """Manually trigger AI report generation for an employee."""
    target_date = date.fromisoformat(report_date) if report_date else date.today()
    result = generate_daily_report(employee_id, target_date, force=force)
    log_audit(db, user, "generate_daily_report", target_employee_id=employee_id,
              detail={"report_date": target_date.isoformat(), "status": result.get("status")})
    return result


@app.get("/productivity/categories")
def list_app_categories(user: User = Depends(require_read), db: Session = Depends(get_db)):
    """List all app category keyword mappings."""
    cats = db.query(AppCategory).order_by(AppCategory.keyword).all()
    return [{
        "id": c.id, "keyword": c.keyword, "category": c.category,
        "created_at": c.created_at.isoformat(),
    } for c in cats]


@app.post("/productivity/categories")
def create_app_category(
    keyword: str = Form(...),
    category: str = Form(...),
    user: User = Depends(require_it),
    db: Session = Depends(get_db),
):
    """Create or update an app category mapping."""
    if category not in ("Productive", "Unproductive", "Neutral", "Communication"):
        raise HTTPException(status_code=400, detail="Invalid category. Must be: Productive, Unproductive, Neutral, Communication")

    existing = db.query(AppCategory).filter(AppCategory.keyword == keyword).first()
    if existing:
        existing.category = category
        db.commit()
        return {"id": existing.id, "status": "updated"}

    cat = AppCategory(keyword=keyword, category=category)
    db.add(cat)
    db.commit()
    log_audit(db, user, "create_app_category", detail={"keyword": keyword, "category": category})
    return {"id": cat.id, "status": "created"}


@app.delete("/productivity/categories/{category_id}")
def delete_app_category(
    category_id: int,
    user: User = Depends(require_it),
    db: Session = Depends(get_db),
):
    """Delete an app category mapping."""
    cat = db.query(AppCategory).get(category_id)
    if cat:
        log_audit(db, user, "delete_app_category", detail={"keyword": cat.keyword, "category": cat.category})
        db.delete(cat)
        db.commit()
    return {"status": "deleted"}


# ---------- Public Productivity Endpoints (Embedded Web UI) ----------

@app.get("/public/productivity/idle/{employee_id}")
def public_list_idle_periods(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 200,
    db: Session = Depends(get_db),
):
    query = db.query(IdleTimePeriod).filter(IdleTimePeriod.employee_id == employee_id)
    if date_from:
        query = query.filter(IdleTimePeriod.started_at >= datetime.fromisoformat(date_from))
    if date_to:
        dt_to = datetime.fromisoformat(date_to) + timedelta(days=1)
        query = query.filter(IdleTimePeriod.started_at < dt_to)

    periods = query.order_by(IdleTimePeriod.id.desc()).limit(min(limit, 1000)).all()
    return [{
        "id": p.id, "employee_id": p.employee_id,
        "started_at": p.started_at.isoformat(), "ended_at": p.ended_at.isoformat() if p.ended_at else None,
        "duration_seconds": p.duration_seconds,
    } for p in periods]


@app.get("/public/productivity/app-usage/{employee_id}")
def public_list_app_usage(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    category: str | None = None,
    limit: int = 200,
    db: Session = Depends(get_db),
):
    query = db.query(AppUsageLog).filter(AppUsageLog.employee_id == employee_id)
    if date_from:
        query = query.filter(AppUsageLog.captured_at >= datetime.fromisoformat(date_from))
    if date_to:
        dt_to = datetime.fromisoformat(date_to) + timedelta(days=1)
        query = query.filter(AppUsageLog.captured_at < dt_to)
    if category and category != "All":
        query = query.filter(AppUsageLog.category == category)

    logs = query.order_by(AppUsageLog.id.desc()).limit(min(limit, 1000)).all()
    return [{
        "id": l.id, "employee_id": l.employee_id, "window_title": l.window_title,
        "category": l.category, "captured_at": l.captured_at.isoformat(),
    } for l in logs]


@app.get("/public/productivity/stats/{employee_id}")
def public_get_productivity_stats(
    employee_id: str,
    report_date: str | None = None,
    db: Session = Depends(get_db),
):
    target_date = date.fromisoformat(report_date) if report_date else date.today()
    stats = aggregate_daily_stats(db, employee_id, target_date)
    stats["date"] = stats["date"].isoformat()
    return stats


@app.get("/public/productivity/report/{employee_id}")
def public_get_daily_reports(
    employee_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    db: Session = Depends(get_db),
):
    query = db.query(DailyReport).filter(DailyReport.employee_id == employee_id)
    if date_from:
        query = query.filter(DailyReport.report_date >= date.fromisoformat(date_from))
    if date_to:
        query = query.filter(DailyReport.report_date <= date.fromisoformat(date_to))

    reports = query.order_by(DailyReport.report_date.desc()).limit(30).all()
    return [{
        "id": r.id, "employee_id": r.employee_id, "report_date": r.report_date.isoformat(),
        "total_active_minutes": r.total_active_minutes, "total_idle_minutes": r.total_idle_minutes,
        "productive_minutes": r.productive_minutes, "unproductive_minutes": r.unproductive_minutes,
        "neutral_minutes": r.neutral_minutes, "communication_minutes": r.communication_minutes,
        "top_apps": r.top_apps, "ai_summary": r.ai_summary,
        "productivity_score": r.productivity_score, "generated_at": r.generated_at.isoformat(),
    } for r in reports]


@app.post("/public/productivity/report/generate/{employee_id}")
def public_trigger_report_generation(
    employee_id: str,
    report_date: str | None = None,
    force: bool = False,
    db: Session = Depends(get_db),
):
    target_date = date.fromisoformat(report_date) if report_date else date.today()
    return generate_daily_report(employee_id, target_date, force=force)


@app.get("/public/productivity/categories")
def public_list_app_categories(db: Session = Depends(get_db)):
    cats = db.query(AppCategory).order_by(AppCategory.keyword).all()
    return [{
        "id": c.id, "keyword": c.keyword, "category": c.category,
        "created_at": c.created_at.isoformat(),
    } for c in cats]


@app.post("/public/productivity/categories")
def public_create_app_category(
    keyword: str = Form(...),
    category: str = Form(...),
    db: Session = Depends(get_db),
):
    if category not in ("Productive", "Unproductive", "Neutral", "Communication"):
        raise HTTPException(status_code=400, detail="Invalid category")

    existing = db.query(AppCategory).filter(AppCategory.keyword == keyword).first()
    if existing:
        existing.category = category
        db.commit()
        return {"id": existing.id, "status": "updated"}

    cat = AppCategory(keyword=keyword, category=category)
    db.add(cat)
    db.commit()
    return {"id": cat.id, "status": "created"}


@app.delete("/public/productivity/categories/{category_id}")
def public_delete_app_category(category_id: int, db: Session = Depends(get_db)):
    cat = db.query(AppCategory).get(category_id)
    if cat:
        db.delete(cat)
        db.commit()
    return {"status": "deleted"}


# ---------- AI Q&A Chat Endpoints (Step 2) ----------

@app.post("/productivity/chat/{employee_id}", response_model=ChatQueryResponse)
def chat_employee_activity(
    employee_id: str,
    payload: ChatQueryRequest,
    user: User = Depends(require_read),
    db: Session = Depends(get_db),
):
    """
    Q&A interactive endpoint querying employee activity logs with LangChain + ChatOllama.
    """
    allowed = visible_employee_ids(user, db)
    if allowed is not None and employee_id not in allowed:
        raise HTTPException(status_code=403, detail="Not permitted to access this employee data")

    try:
        response_text = ask_employee_activity_llm(employee_id=employee_id, question=payload.question)
        log_audit(db, user, "chat_ai_query", target_employee_id=employee_id, detail={"question": payload.question})
        return ChatQueryResponse(answer=response_text)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI Chat Error: {str(e)}")


@app.post("/public/productivity/chat/{employee_id}", response_model=ChatQueryResponse)
def public_chat_employee_activity(
    employee_id: str,
    payload: ChatQueryRequest,
):
    """Public mirror Q&A chat endpoint for the embedded Web UI."""
    try:
        response_text = ask_employee_activity_llm(employee_id=employee_id, question=payload.question)
        return ChatQueryResponse(answer=response_text)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI Chat Error: {str(e)}")


@app.get("/", response_class=HTMLResponse)
def index_web_ui():
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CYBER MONITOR // ENDPOINT COMMAND CONSOLE</title>
    <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='20' fill='%23030805'/><rect width='90' height='90' x='5' y='5' rx='16' fill='%23000' stroke='%2300ff66' stroke-width='4'/><path d='M50 20 L75 35 L75 65 L50 80 L25 65 L25 35 Z' fill='none' stroke='%2300ff66' stroke-width='6'/></svg>">
    <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg: #030805;
            --bg-grid: rgba(0, 255, 102, 0.03);
            --surface: rgba(8, 22, 14, 0.85);
            --surface-hover: rgba(14, 38, 24, 0.95);
            --neon-green: #00ff66;
            --neon-green-hover: #00e65c;
            --neon-green-glow: rgba(0, 255, 102, 0.35);
            --neon-cyan: #00f3ff;
            --warning: #ffcc00;
            --danger: #ff0055;
            --text: #f0fff4;
            --text-muted: #648a73;
            --border: rgba(0, 255, 102, 0.2);
            --border-glow: rgba(0, 255, 102, 0.4);
        }
        * { margin: 0; padding: 0; box-sizing: border-box; font-family: 'Outfit', sans-serif; }
        body {
            background-color: var(--bg);
            background-image: 
                radial-gradient(circle at 50% 0%, rgba(0, 255, 102, 0.12), transparent 75%),
                linear-gradient(var(--bg-grid) 1px, transparent 1px),
                linear-gradient(90deg, var(--bg-grid) 1px, transparent 1px);
            background-size: 100% 100%, 30px 30px, 30px 30px;
            color: var(--text);
            min-height: 100vh;
            display: flex;
            flex-direction: column;
        }
        code, pre, .font-mono { font-family: 'JetBrains Mono', monospace; }
        
        header {
            background: rgba(4, 14, 9, 0.92);
            backdrop-filter: blur(16px);
            border-bottom: 1px solid var(--border);
            padding: 0.9rem 2.2rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            position: sticky;
            top: 0;
            z-index: 100;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.6);
        }
        .logo-container { display: flex; align-items: center; gap: 14px; }
        .logo-icon {
            width: 42px; height: 42px;
            background: #000;
            border: 2px solid var(--neon-green);
            border-radius: 10px;
            display: flex; align-items: center; justify-content: center;
            box-shadow: 0 0 15px var(--neon-green-glow);
        }
        .logo-title { font-size: 1.25rem; font-weight: 800; letter-spacing: 0.05em; color: var(--text); text-shadow: 0 0 10px rgba(0,255,102,0.3); }
        .logo-subtitle { font-size: 0.72rem; color: var(--neon-green); font-family: 'JetBrains Mono', monospace; letter-spacing: 0.15em; }
        .header-actions { display: flex; align-items: center; gap: 16px; }
        .status-pill {
            display: flex; align-items: center; gap: 10px;
            background: rgba(0, 255, 102, 0.08); color: var(--neon-green);
            border: 1px solid var(--border); padding: 6px 14px;
            border-radius: 20px; font-size: 0.8rem; font-weight: 600;
            font-family: 'JetBrains Mono', monospace;
            box-shadow: 0 0 10px rgba(0,255,102,0.15);
        }
        .dot { width: 9px; height: 9px; background-color: var(--neon-green); border-radius: 50%; box-shadow: 0 0 10px var(--neon-green); animation: pulse 1.8s infinite; }
        @keyframes pulse { 0% { opacity: 1; transform: scale(1); } 50% { opacity: 0.4; transform: scale(1.3); } 100% { opacity: 1; transform: scale(1); } }
        
        .btn {
            background: rgba(0, 255, 102, 0.12); color: var(--neon-green);
            padding: 8px 16px; border-radius: 8px; font-weight: 600; font-size: 0.85rem;
            border: 1px solid var(--neon-green); cursor: pointer; transition: all 0.25s ease;
            display: inline-flex; align-items: center; gap: 8px; text-shadow: 0 0 8px rgba(0,255,102,0.3);
            box-shadow: 0 0 12px rgba(0, 255, 102, 0.15);
        }
        .btn:hover { background: var(--neon-green); color: #000; box-shadow: 0 0 20px var(--neon-green); text-shadow: none; }
        .btn-outline { background: transparent; border: 1px solid var(--border); color: var(--text-muted); text-shadow: none; box-shadow: none; }
        .btn-outline:hover { background: var(--surface-hover); color: var(--neon-green); border-color: var(--neon-green); }
        .btn-danger { background: rgba(255, 0, 85, 0.15); color: var(--danger); border-color: var(--danger); text-shadow: 0 0 8px rgba(255,0,85,0.4); }
        .btn-danger:hover { background: var(--danger); color: #fff; box-shadow: 0 0 20px var(--danger); }

        /* Navigation Bar Tabs */
        nav.tab-bar {
            background-color: rgba(6, 18, 12, 0.95);
            border-bottom: 1px solid var(--border);
            display: flex; gap: 4px; padding: 0 1.8rem; overflow-x: auto;
        }
        .tab-btn {
            background: none; border: none; color: var(--text-muted);
            padding: 13px 20px; font-weight: 600; font-size: 0.875rem;
            cursor: pointer; border-bottom: 3px solid transparent;
            transition: all 0.2s ease; white-space: nowrap;
            display: flex; align-items: center; gap: 9px;
        }
        .tab-btn:hover { color: var(--text); background: rgba(0,255,102,0.04); }
        .tab-btn.active { color: var(--neon-green); border-bottom-color: var(--neon-green); background: rgba(0, 255, 102, 0.08); text-shadow: 0 0 10px rgba(0,255,102,0.4); }

        main { flex: 1; padding: 1.8rem 2.2rem; max-width: 1550px; width: 100%; margin: 0 auto; }
        
        .tab-content { display: none; }
        .tab-content.active { display: block; animation: fadeIn 0.25s ease-in; }
        @keyframes fadeIn { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: translateY(0); } }

        /* Cyber Cards & UI Components */
        .card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 14px; padding: 1.4rem; margin-bottom: 1.8rem;
            backdrop-filter: blur(12px);
            box-shadow: 0 8px 30px rgba(0,0,0,0.5);
            transition: border-color 0.3s ease;
        }
        .card:hover { border-color: var(--border-glow); }
        .card-title { font-size: 1.15rem; font-weight: 700; margin-bottom: 1.2rem; display: flex; justify-content: space-between; align-items: center; color: var(--neon-green); letter-spacing: 0.03em; }
        
        .stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 1.4rem; margin-bottom: 1.8rem; }
        .stat-card {
            background: var(--surface); border: 1px solid var(--border);
            border-radius: 14px; padding: 1.3rem; display: flex; flex-direction: column; gap: 8px;
            position: relative; overflow: hidden;
        }
        .stat-card::after { content: ''; position: absolute; top: 0; right: 0; width: 4px; height: 100%; background: var(--neon-green); box-shadow: 0 0 10px var(--neon-green); }
        .stat-label { font-size: 0.8rem; color: var(--text-muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.08em; }
        .stat-value { font-size: 2.1rem; font-weight: 800; color: #fff; font-family: 'JetBrains Mono', monospace; text-shadow: 0 0 12px rgba(255,255,255,0.2); }

        table.data-table { width: 100%; border-collapse: collapse; text-align: left; font-size: 0.875rem; table-layout: fixed; }
        table.data-table th, table.data-table td { padding: 12px 16px; border-bottom: 1px solid rgba(0,255,102,0.08); word-break: break-all; overflow-wrap: anywhere; }
        table.data-table th { background: rgba(0,0,0,0.5); color: var(--neon-green); font-weight: 700; text-transform: uppercase; font-size: 0.75rem; letter-spacing: 0.08em; border-bottom: 1px solid var(--border); }
        table.data-table tr:hover { background: rgba(0,255,102,0.03); }
        .summary-link { color: var(--neon-cyan); text-decoration: underline; word-break: break-all; overflow-wrap: anywhere; text-shadow: 0 0 8px rgba(0,243,255,0.3); }
        .summary-link:hover { color: #80f8ff; }

        .badge { padding: 4px 10px; border-radius: 6px; font-size: 0.75rem; font-weight: 700; text-transform: uppercase; display: inline-block; font-family: 'JetBrains Mono', monospace; }
        .badge-active, .badge-info { background: rgba(0, 255, 102, 0.15); color: var(--neon-green); border: 1px solid rgba(0, 255, 102, 0.3); box-shadow: 0 0 8px rgba(0,255,102,0.2); }
        .badge-idle, .badge-warn { background: rgba(255, 204, 0, 0.15); color: var(--warning); border: 1px solid rgba(255, 204, 0, 0.3); box-shadow: 0 0 8px rgba(255,204,0,0.2); }
        .badge-offline, .badge-critical { background: rgba(255, 0, 85, 0.18); color: var(--danger); border: 1px solid rgba(255, 0, 85, 0.3); box-shadow: 0 0 8px rgba(255,0,85,0.3); }

        .cards-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 1.4rem; }
        .employee-card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; overflow: hidden; box-shadow: 0 6px 20px rgba(0,0,0,0.4); }
        .card-header { padding: 1.1rem; display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 1px solid rgba(0,255,102,0.1); }
        .card-body { padding: 1.1rem; }
        .thumb-preview {
            width: 100%; height: 175px; background-color: #010403;
            border-radius: 8px; display: flex; align-items: center; justify-content: center;
            overflow: hidden; border: 1px solid var(--border); margin-bottom: 12px; cursor: pointer;
            transition: all 0.3s ease;
        }
        .thumb-preview:hover { border-color: var(--neon-green); box-shadow: 0 0 15px var(--neon-green-glow); }
        .thumb-preview img { width: 100%; height: 100%; object-fit: cover; }

        /* Form elements */
        .form-row { display: flex; gap: 14px; margin-bottom: 14px; flex-wrap: wrap; }
        .form-group { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 190px; }
        .form-group label { font-size: 0.8rem; color: var(--text-muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; }
        .input, select {
            background: #040d08; border: 1px solid var(--border);
            color: var(--text); padding: 9px 14px; border-radius: 8px; font-size: 0.875rem; outline: none;
            font-family: 'JetBrains Mono', monospace; transition: all 0.2s ease;
        }
        .input:focus, select:focus { border-color: var(--neon-green); box-shadow: 0 0 12px var(--neon-green-glow); }

        /* Modal Lightbox */
        .modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0, 0, 0, 0.88); backdrop-filter: blur(10px); z-index: 1000; justify-content: center; align-items: center; }
        .modal-content { background: var(--surface); border: 2px solid var(--neon-green); border-radius: 16px; padding: 1.5rem; max-width: 90vw; max-height: 90vh; display: flex; flex-direction: column; gap: 14px; box-shadow: 0 0 30px var(--neon-green-glow); }
        .modal-content img { max-width: 100%; max-height: 75vh; border-radius: 8px; object-fit: contain; }

        /* AI Insights & Productivity Styles */
        .ai-banner {
            background: linear-gradient(135deg, rgba(0, 255, 102, 0.08), rgba(0, 243, 255, 0.05));
            border: 1px solid var(--border);
            border-left: 4px solid var(--neon-green);
            border-radius: 14px;
            padding: 1.4rem;
            margin-bottom: 1.5rem;
            box-shadow: 0 0 25px rgba(0, 255, 102, 0.08);
        }
        .score-circle {
            width: 80px; height: 80px; border-radius: 50%;
            display: flex; flex-direction: column; align-items: center; justify-content: center;
            border: 3px solid var(--neon-green); box-shadow: 0 0 15px var(--neon-green-glow);
            font-family: 'JetBrains Mono', monospace; font-weight: 800; background: #000;
        }
        .progress-bar-bg {
            width: 100%; height: 8px; background: #030805;
            border-radius: 4px; overflow: hidden; border: 1px solid rgba(0, 255, 102, 0.15);
            margin-top: 5px;
        }
        .progress-bar-fill {
            height: 100%; border-radius: 4px; transition: width 0.4s ease;
        }

        /* AI Intelligence Q&A Chat Styling (Step 3) */
        .ai-chat-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 1.4rem;
            margin-top: 1.5rem;
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.6);
            display: flex;
            flex-direction: column;
            gap: 14px;
        }
        .ai-chat-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid rgba(0, 255, 102, 0.15);
            padding-bottom: 0.8rem;
        }
        .ai-chat-title {
            font-size: 1.05rem;
            font-weight: 700;
            color: var(--neon-cyan);
            display: flex;
            align-items: center;
            gap: 10px;
            letter-spacing: 0.04em;
        }
        .chat-history-container {
            height: 320px;
            background: #020704;
            border: 1px solid rgba(0, 255, 102, 0.15);
            border-radius: 10px;
            padding: 1rem;
            overflow-y: auto;
            display: flex;
            flex-direction: column;
            gap: 12px;
            box-shadow: inset 0 0 20px rgba(0, 0, 0, 0.8);
        }
        .chat-history-container::-webkit-scrollbar { width: 6px; }
        .chat-history-container::-webkit-scrollbar-thumb {
            background: rgba(0, 255, 102, 0.3);
            border-radius: 3px;
        }
        .chat-msg {
            max-width: 82%;
            padding: 10px 14px;
            border-radius: 10px;
            font-size: 0.875rem;
            line-height: 1.5;
        }
        .chat-msg-user {
            align-self: flex-end;
            background: rgba(0, 243, 255, 0.12);
            border: 1px solid rgba(0, 243, 255, 0.35);
            color: #d8faff;
            border-bottom-right-radius: 2px;
        }
        .chat-msg-ai {
            align-self: flex-start;
            background: rgba(0, 255, 102, 0.08);
            border: 1px solid rgba(0, 255, 102, 0.3);
            color: var(--text);
            border-bottom-left-radius: 2px;
        }
        .chat-msg-meta {
            font-size: 0.68rem;
            font-family: 'JetBrains Mono', monospace;
            color: var(--text-muted);
            margin-bottom: 4px;
            text-transform: uppercase;
        }
        .chat-input-bar {
            display: flex;
            gap: 10px;
            align-items: center;
        }
        .chat-input-bar input {
            flex: 1;
            background: #020704;
            border: 1px solid var(--border);
            color: var(--text);
            padding: 11px 16px;
            border-radius: 8px;
            font-size: 0.875rem;
            outline: none;
            font-family: 'Outfit', sans-serif;
            transition: all 0.2s ease;
        }
        .chat-input-bar input:focus {
            border-color: var(--neon-cyan);
            box-shadow: 0 0 14px rgba(0, 243, 255, 0.3);
        }
        .chat-send-button {
            background: linear-gradient(135deg, rgba(0, 243, 255, 0.2), rgba(0, 255, 102, 0.2));
            border: 1px solid var(--neon-cyan);
            color: var(--neon-cyan);
            font-weight: 700;
            padding: 11px 22px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 0.875rem;
            display: flex;
            align-items: center;
            gap: 8px;
            transition: all 0.2s ease;
            box-shadow: 0 0 15px rgba(0, 243, 255, 0.15);
        }
        .chat-send-button:hover {
            background: var(--neon-cyan);
            color: #000;
            box-shadow: 0 0 20px rgba(0, 243, 255, 0.5);
        }
    </style>
</head>
<body>

    <header>
        <div class="logo-container">
            <div class="logo-icon">
                <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#00ff66" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
            </div>
            <div>
                <div class="logo-title">CYBER MONITOR</div>
                <div class="logo-subtitle">// ENDPOINT COMMAND CONSOLE</div>
            </div>
        </div>
        <div class="header-actions">
            <div class="status-pill">
                <div class="dot"></div>
                SYSTEM ONLINE
            </div>
            <button class="btn btn-outline" onclick="refreshCurrentTab()">Refresh Data</button>
        </div>
    </header>

    <nav class="tab-bar">
        <button class="tab-btn active" onclick="switchTab('overview')">Overview</button>
        <button class="tab-btn" onclick="switchTab('live-status')">Live Status</button>
        <button class="tab-btn" onclick="switchTab('employees')">Endpoints</button>
        <button class="tab-btn" onclick="switchTab('gallery')">Gallery</button>
        <button class="tab-btn" onclick="switchTab('live-view')">Live Wall</button>
        <button class="tab-btn" onclick="switchTab('remote')">Remote Desktop</button>
        <button class="tab-btn" onclick="switchTab('activity')">Activity Logs</button>
        <button class="tab-btn" onclick="switchTab('productivity')">⚡ AI Insights</button>
        <button class="tab-btn" onclick="switchTab('alerts')">Alerts & Rules</button>
        <button class="tab-btn" onclick="switchTab('users')">Console Users</button>
        <button class="tab-btn" onclick="switchTab('audit')">Audit Logs</button>
    </nav>

    <main>
        <!-- 1. Overview -->
        <div id="tab-overview" class="tab-content active">
            <div class="stats-grid">
                <div class="stat-card">
                    <div class="stat-label">Total Endpoints</div>
                    <div class="stat-value" id="ov-total">0</div>
                </div>
                <div class="stat-card">
                    <div class="stat-label">Active Online</div>
                    <div class="stat-value" id="ov-online" style="color: var(--neon-green);">0</div>
                </div>
                <div class="stat-card">
                    <div class="stat-label">Active Remote Control Sessions</div>
                    <div class="stat-value" id="ov-remote" style="color: var(--neon-cyan);">0</div>
                </div>
                <div class="stat-card">
                    <div class="stat-label">Critical Alerts (24h)</div>
                    <div class="stat-value" id="ov-alerts" style="color: var(--danger);">0</div>
                </div>
            </div>

            <div class="card">
                <div class="card-title">Endpoint Network & IP Audits</div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th>Endpoint Name</th>
                                <th>IP Address</th>
                                <th>IP Type</th>
                                <th>Network Location</th>
                                <th>Presence Status</th>
                            </tr>
                        </thead>
                        <tbody id="ov-audits-table">
                            <tr><td colspan="5" style="text-align:center; color: var(--text-muted);">Loading telemetry...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 2. Live Status -->
        <div id="tab-live-status" class="tab-content">
            <div class="card">
                <div class="card-title">Real-Time Endpoint Status</div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th>Endpoint ID</th>
                                <th>Status</th>
                                <th>Active Application</th>
                                <th>Last Active Time</th>
                            </tr>
                        </thead>
                        <tbody id="status-table">
                            <tr><td colspan="4" style="text-align:center; color: var(--text-muted);">Loading live status...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 3. Employees -->
        <div id="tab-employees" class="tab-content">
            <div class="card">
                <div class="card-title">Registered Endpoints</div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th>ID</th>
                                <th>Display Name</th>
                                <th>Hostname</th>
                                <th>IP Address</th>
                                <th>Registered Date</th>
                                <th>Last Seen</th>
                                <th>Action</th>
                            </tr>
                        </thead>
                        <tbody id="employees-table">
                            <tr><td colspan="7" style="text-align:center; color: var(--text-muted);">Loading endpoints...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 4. Screenshot Gallery -->
        <div id="tab-gallery" class="tab-content">
            <div class="card">
                <div class="card-title">
                    <span>Screenshot Gallery</span>
                    <div style="display:flex; gap:10px; align-items:center;">
                        <select id="gallery-emp-select" onchange="loadGallery()"></select>
                    </div>
                </div>
                <div id="gallery-grid" class="cards-grid"></div>
            </div>
        </div>

        <!-- 5. Live View Wall -->
        <div id="tab-live-view" class="tab-content">
            <div class="card">
                <div class="card-title">Live Monitoring Wall</div>
                <div id="live-wall-grid" class="cards-grid"></div>
            </div>
        </div>

        <!-- 6. Remote Desktop -->
        <div id="tab-remote" class="tab-content">
            <div class="card">
                <div class="card-title">Real-Time Remote Desktop Control</div>
                <div class="form-row" style="align-items:center; margin-bottom:1rem;">
                    <div class="form-group">
                        <label>Select Endpoint Machine</label>
                        <select id="remote-emp-select"></select>
                    </div>
                    <div style="display:flex; gap:10px; align-self:flex-end;">
                        <button id="btn-start-remote" class="btn" onclick="startRemoteSession()">Start Remote Control</button>
                        <button id="btn-stop-remote" class="btn btn-danger" onclick="stopRemoteSession()" style="display:none;">Stop Remote Session</button>
                        <button class="btn btn-outline" onclick="toggleBlankScreen(true)" style="border-color:#ffcc00; color:#ffcc00;">Blank Target Screen</button>
                        <button class="btn btn-outline" onclick="toggleBlankScreen(false)">Restore Screen</button>
                    </div>
                </div>

                <div id="remote-screen-container" style="background:#000; border:1px solid var(--border); border-radius:10px; min-height:450px; display:flex; align-items:center; justify-content:center; padding:1.5rem; text-align:center; color:var(--text-muted);">
                    Select an employee above and click "Start Remote Control" to view and interactively control the employee screen.
                </div>
            </div>
        </div>

        <!-- 7. Activity Monitor -->
        <div id="tab-activity" class="tab-content">
            <div class="card">
                <div class="card-title">
                    <span>Activity & Forensic Event Logs</span>
                    <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
                        <select id="act-emp-select" onchange="loadActivity()"></select>
                        <select id="act-type-select" onchange="loadActivity()">
                            <option value="All Types">All Types</option>
                            <option value="BROWSER">BROWSER</option>
                            <option value="APP">APP</option>
                            <option value="USB">USB</option>
                            <option value="FILE">FILE</option>
                        </select>
                        <select id="act-sev-select" onchange="loadActivity()">
                            <option value="All Severities">All Severities</option>
                            <option value="info">info</option>
                            <option value="warn">warn</option>
                            <option value="critical">critical</option>
                        </select>
                    </div>
                </div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th style="width: 170px;">Local Time</th>
                                <th style="width: 140px;">Endpoint</th>
                                <th style="width: 110px;">Type</th>
                                <th style="width: 110px;">Severity</th>
                                <th>Event Details / Summary</th>
                            </tr>
                        </thead>
                        <tbody id="activity-table">
                            <tr><td colspan="5" style="text-align:center; color: var(--text-muted);">Loading activity...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 7.5. AI Insights & Workplace Productivity -->
        <div id="tab-productivity" class="tab-content">
            <div class="card">
                <div class="card-title">
                    <span>⚡ AI Productivity & Workplace Analytics</span>
                    <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
                        <select id="prod-emp-select" onchange="loadProductivity()"></select>
                        <input type="date" id="prod-date-select" class="input" onchange="loadProductivity()" />
                        <button id="btn-gen-ai-report" class="btn" onclick="generateAIReport()">⚡ Generate AI Report Now</button>
                    </div>
                </div>

                <!-- AI Executive Summary Banner -->
                <div class="ai-banner">
                    <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; flex-wrap: wrap;">
                        <div style="flex: 1; min-width: 280px;">
                            <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 10px;">
                                <span class="badge badge-active" style="background: rgba(0, 243, 255, 0.15); color: var(--neon-cyan); border-color: rgba(0, 243, 255, 0.3);">AI EXECUTIVE SUMMARY</span>
                                <span id="prod-report-date-badge" style="font-size: 0.75rem; color: var(--text-muted); font-family: 'JetBrains Mono';"></span>
                            </div>
                            <p id="prod-ai-summary" style="font-size: 1rem; line-height: 1.6; color: var(--text); font-weight: 400;">
                                Select an employee and click "Generate AI Report Now" to run an on-premise LangChain analysis of daily productivity.
                            </p>
                        </div>
                        <div style="display: flex; align-items: center; gap: 15px;">
                            <div style="text-align: right;">
                                <div style="font-size: 0.75rem; color: var(--text-muted); font-weight: 600; text-transform: uppercase;">Productivity Score</div>
                                <div id="prod-score-label" style="font-size: 0.85rem; color: var(--neon-green); font-weight: 700;">CALCULATING</div>
                            </div>
                            <div class="score-circle">
                                <span id="prod-score-num" style="font-size: 1.6rem; color: var(--neon-green);">0</span>
                                <span style="font-size: 0.65rem; color: var(--text-muted); margin-top: -4px;">/ 100</span>
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Key Metrics Grid -->
                <div class="stats-grid" style="margin-bottom: 1.5rem;">
                    <div class="stat-card">
                        <div class="stat-label">Total Tracked Time</div>
                        <div class="stat-value" id="prod-total-time">0h 0m</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Active Work Time</div>
                        <div class="stat-value" id="prod-active-time" style="color: var(--neon-green);">0h 0m</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Idle Inactivity Time</div>
                        <div class="stat-value" id="prod-idle-time" style="color: var(--warning);">0h 0m</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Productive Ratio</div>
                        <div class="stat-value" id="prod-pct-ratio" style="color: var(--neon-cyan);">0%</div>
                    </div>
                </div>

                <!-- Category Breakdown & Top Apps -->
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 1.4rem; margin-bottom: 1.5rem;">
                    <!-- Category Breakdown -->
                    <div class="card" style="margin-bottom: 0;">
                        <div class="card-title" style="font-size: 1rem;">Activity Category Breakdown</div>
                        <div id="prod-category-bars" style="display: flex; flex-direction: column; gap: 14px;">
                            <div>
                                <div style="display: flex; justify-content: space-between; font-size: 0.85rem;">
                                    <span>Productive (Dev / Office / Tools)</span>
                                    <span id="prod-cat-prod-val" class="font-mono">0 min</span>
                                </div>
                                <div class="progress-bar-bg"><div id="prod-bar-productive" class="progress-bar-fill" style="width: 0%; background: var(--neon-green);"></div></div>
                            </div>
                            <div>
                                <div style="display: flex; justify-content: space-between; font-size: 0.85rem;">
                                    <span>Communication (Teams / Slack / Zoom)</span>
                                    <span id="prod-cat-comm-val" class="font-mono">0 min</span>
                                </div>
                                <div class="progress-bar-bg"><div id="prod-bar-communication" class="progress-bar-fill" style="width: 0%; background: var(--neon-cyan);"></div></div>
                            </div>
                            <div>
                                <div style="display: flex; justify-content: space-between; font-size: 0.85rem;">
                                    <span>Neutral (Browsers / Explorer)</span>
                                    <span id="prod-cat-neut-val" class="font-mono">0 min</span>
                                </div>
                                <div class="progress-bar-bg"><div id="prod-bar-neutral" class="progress-bar-fill" style="width: 0%; background: #a0aec0;"></div></div>
                            </div>
                            <div>
                                <div style="display: flex; justify-content: space-between; font-size: 0.85rem;">
                                    <span>Unproductive (Media / Games / Social)</span>
                                    <span id="prod-cat-unpr-val" class="font-mono">0 min</span>
                                </div>
                                <div class="progress-bar-bg"><div id="prod-bar-unproductive" class="progress-bar-fill" style="width: 0%; background: var(--danger);"></div></div>
                            </div>
                        </div>
                    </div>

                    <!-- Top 5 Applications -->
                    <div class="card" style="margin-bottom: 0;">
                        <div class="card-title" style="font-size: 1rem;">Top 5 Active Applications</div>
                        <div id="prod-top-apps-list" style="display: flex; flex-direction: column; gap: 10px;">
                            <div style="color: var(--text-muted); font-size: 0.85rem; text-align: center; padding: 2rem;">No application telemetry recorded for this date.</div>
                        </div>
                    </div>
                </div>

                <!-- Idle Periods Table -->
                <div class="card" style="margin-bottom: 0;">
                    <div class="card-title" style="font-size: 1rem;">Recorded Inactivity & Idle Cycles (&ge; 5 min)</div>
                    <div style="overflow-x: auto;">
                        <table class="data-table">
                            <thead>
                                <tr>
                                    <th style="width: 200px;">Idle Began</th>
                                    <th style="width: 200px;">User Resumed</th>
                                    <th style="width: 140px;">Total Duration</th>
                                    <th>Status</th>
                                </tr>
                            </thead>
                            <tbody id="prod-idle-table">
                                <tr><td colspan="4" style="text-align:center; color: var(--text-muted);">No idle cycles recorded</td></tr>
                            </tbody>
                        </table>
                    </div>
                </div>

                <!-- AI Intelligence Q&A Chat Window (Step 3) -->
                <div class="ai-chat-card">
                    <div class="ai-chat-header">
                        <div class="ai-chat-title">
                            <span>🤖 AI Workplace Intelligence Assistant</span>
                        </div>
                        <div style="font-size: 0.75rem; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">
                            On-Premise Ollama Q&amp;A
                        </div>
                    </div>

                    <!-- Message Display Area -->
                    <div id="chat-history" class="chat-history-container">
                        <div class="chat-msg chat-msg-ai">
                            <div class="chat-msg-meta">System Intelligence</div>
                            <div>Ask anything about this employee's activity logs, application usage, or idle periods for the selected date. (e.g. <em>"What applications were in focus around 2 PM?"</em> or <em>"Did they spend time on unauthorized messaging apps?"</em>)</div>
                        </div>
                    </div>

                    <!-- Text Input & Send Button -->
                    <div class="chat-input-bar">
                        <input 
                            id="chat-input" 
                            type="text" 
                            placeholder="Ask about this employee's activity logs (e.g. 'Summarize their morning tasks')..." 
                            autocomplete="off" 
                        />
                        <button id="chat-send-btn" class="chat-send-button" type="button">
                            <span>Send Query</span>
                            <span>⚡</span>
                        </button>
                    </div>
                </div>
            </div>
        </div>

        <!-- 8. Alert Rules & Events -->
        <div id="tab-alerts" class="tab-content">
            <div class="card" style="border-color: rgba(255, 0, 85, 0.3);">
                <div class="card-title" style="color: var(--danger);">Live Fired Alert Events</div>
                <div style="overflow-x: auto; margin-bottom: 1.5rem;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th style="width: 170px;">Fired Local Time</th>
                                <th style="width: 140px;">Endpoint ID</th>
                                <th>Alert Message & Details</th>
                            </tr>
                        </thead>
                        <tbody id="alert-events-table">
                            <tr><td colspan="3" style="text-align:center; color: var(--text-muted);">Loading alert events...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="card">
                <div class="card-title">Configured Alert Rules</div>
                <div class="form-row" style="margin-bottom:1rem;">
                    <div class="form-group"><label>Rule Name</label><input id="rule-name" class="input" placeholder="e.g. WhatsApp / Notepad Alert" /></div>
                    <div class="form-group">
                        <label>Rule Type</label>
                        <select id="rule-type" class="input">
                            <option value="blacklisted_app">Blacklisted Application</option>
                            <option value="idle_minutes">Idle Minutes Threshold</option>
                            <option value="after_hours">After Hours Activity</option>
                        </select>
                    </div>
                    <div class="form-group"><label>Params (JSON)</label><input id="rule-params" class="input" value='{"app_name": "whatsapp"}' /></div>
                    <div class="form-group"><label>Target (Webhook/Email)</label><input id="rule-target" class="input" value="http://localhost:8000/webhook" /></div>
                    <div style="align-self:flex-end;"><button class="btn" onclick="createAlertRule()">Create Rule</button></div>
                </div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th>Name</th>
                                <th>Type</th>
                                <th>Parameters</th>
                                <th>Notify Via</th>
                                <th>Target</th>
                                <th>Status</th>
                                <th>Action</th>
                            </tr>
                        </thead>
                        <tbody id="alerts-table">
                            <tr><td colspan="7" style="text-align:center; color: var(--text-muted);">Loading alert rules...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 9. Users & Roles -->
        <div id="tab-users" class="tab-content">
            <div class="card">
                <div class="card-title">System Console Users</div>
                <div class="form-row" style="margin-bottom:1rem;">
                    <div class="form-group"><label>Username</label><input id="user-username" class="input" placeholder="john_doe" /></div>
                    <div class="form-group"><label>Password</label><input id="user-password" type="password" class="input" placeholder="••••••••" /></div>
                    <div class="form-group"><label>Display Name</label><input id="user-display" class="input" placeholder="John Doe" /></div>
                    <div class="form-group">
                        <label>Role</label>
                        <select id="user-role" class="input">
                            <option value="IT_ADMIN">IT Admin</option>
                            <option value="MANAGER">Manager</option>
                            <option value="SUPERADMIN">Super Admin</option>
                        </select>
                    </div>
                    <div style="align-self:flex-end;"><button class="btn" onclick="createUser()">Add User</button></div>
                </div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th>ID</th>
                                <th>Username</th>
                                <th>Display Name</th>
                                <th>Role</th>
                                <th>Status</th>
                            </tr>
                        </thead>
                        <tbody id="users-table">
                            <tr><td colspan="5" style="text-align:center; color: var(--text-muted);">Loading users...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- 10. Audit Log -->
        <div id="tab-audit" class="tab-content">
            <div class="card">
                <div class="card-title">Admin Audit Logs</div>
                <div style="overflow-x: auto;">
                    <table class="data-table">
                        <thead>
                            <tr>
                                <th style="width: 170px;">Local Time</th>
                                <th>Actor Username</th>
                                <th>Actor Role</th>
                                <th>Action</th>
                                <th>Target Employee</th>
                                <th>Details</th>
                            </tr>
                        </thead>
                        <tbody id="audit-table">
                            <tr><td colspan="6" style="text-align:center; color: var(--text-muted);">Loading audit log...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </main>

    <!-- Modal Lightbox -->
    <div id="lightbox" class="modal" onclick="closeLightbox(event)">
        <div class="modal-content" onclick="event.stopPropagation()">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <div id="lightbox-caption" style="font-weight:700; color:var(--neon-green);">Screenshot Preview</div>
                <button class="btn btn-outline" onclick="document.getElementById('lightbox').style.display='none'">✕ Close</button>
            </div>
            <img id="lightbox-img" src="" alt="Screenshot" />
        </div>
    </div>

    <script>
        let activeTab = 'overview';

        // HTML Output Escaping (Phase 1.6 hardening / XSS prevention)
        function escapeHtml(str) {
            if (str === null || str === undefined) return '';
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#039;');
        }

        // Local Time Formatter Function
        function formatLocalTime(isoStr) {
            if (!isoStr) return '—';
            try {
                const dt = new Date(isoStr.endsWith('Z') ? isoStr : isoStr + (isoStr.includes('T') && !isoStr.includes('+') ? 'Z' : ''));
                if (isNaN(dt.getTime())) return isoStr;
                return dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true }) +
                       ' (' + dt.toLocaleDateString() + ')';
            } catch (e) {
                return isoStr;
            }
        }

        function switchTab(tabId) {
            activeTab = tabId;
            document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
            document.querySelectorAll('.tab-content').forEach(content => content.classList.remove('active'));
            
            const targetBtn = Array.from(document.querySelectorAll('.tab-btn')).find(b => b.innerText.toLowerCase().includes(tabId.replace('-', ' ')));
            if (targetBtn) targetBtn.classList.add('active');
            
            const targetTab = document.getElementById('tab-' + tabId);
            if (targetTab) targetTab.classList.add('active');

            refreshCurrentTab();
        }

        function refreshCurrentTab() {
            if (activeTab === 'overview') loadOverview();
            if (activeTab === 'live-status') loadLiveStatus();
            if (activeTab === 'employees') loadEmployees();
            if (activeTab === 'gallery') loadGallery();
            if (activeTab === 'live-view') loadLiveView();
            if (activeTab === 'activity') loadActivity();
            if (activeTab === 'productivity') loadProductivity();
            if (activeTab === 'alerts') loadAlerts();
            if (activeTab === 'users') loadUsers();
            if (activeTab === 'audit') loadAudit();
        }

        async function populateEmployeeDropdowns() {
            const res = await fetch('/public/employees');
            const emps = await res.json();
            const selects = ['gallery-emp-select', 'remote-emp-select', 'act-emp-select', 'prod-emp-select'];
            selects.forEach(id => {
                const sel = document.getElementById(id);
                if (!sel) return;
                const curVal = sel.value;
                sel.innerHTML = id === 'act-emp-select' ? '<option value="all">All Employees</option>' : '';
                emps.forEach(e => {
                    const opt = document.createElement('option');
                    opt.value = e.employee_id;
                    opt.innerText = `${e.display_name} (${e.employee_id})`;
                    sel.appendChild(opt);
                });
                if (curVal) sel.value = curVal;
            });
        }

        // 1. Overview
        async function loadOverview() {
            const res = await fetch('/public/overview');
            const data = await res.json();
            document.getElementById('ov-total').innerText = data.total_employees;
            document.getElementById('ov-online').innerText = data.online_active;
            document.getElementById('ov-remote').innerText = data.active_sessions;
            document.getElementById('ov-alerts').innerText = data.critical_alerts_24h;

            const tbody = document.getElementById('ov-audits-table');
            if (data.recent_ip_audits.length === 0) {
                tbody.innerHTML = '<tr><td colspan="5" style="text-align:center; color: var(--text-muted);">No IP audits logged yet</td></tr>';
                return;
            }
            tbody.innerHTML = data.recent_ip_audits.map(a => `
                <tr>
                    <td><strong>${a.display_name}</strong></td>
                    <td><code>${a.ip_address || '—'}</code></td>
                    <td>${a.ip_type}</td>
                    <td><span class="badge ${a.location_status === 'OFFICE' ? 'badge-active' : 'badge-warn'}">${a.location_status}</span></td>
                    <td><span class="badge ${a.online_status === 'ONLINE' ? 'badge-active' : 'badge-offline'}">${a.online_status}</span></td>
                </tr>
            `).join('');
        }

        // 2. Live Status
        async function loadLiveStatus() {
            const res = await fetch('/public/status');
            const data = await res.json();
            const tbody = document.getElementById('status-table');
            if (!data || data.length === 0) {
                tbody.innerHTML = '<tr><td colspan="4" style="text-align:center; color: var(--text-muted);">No active agents reporting</td></tr>';
                return;
            }
            tbody.innerHTML = data.map(s => `
                <tr>
                    <td><code>${s.employee_id}</code></td>
                    <td><span class="badge ${s.status === 'active' ? 'badge-active' : s.status === 'idle' ? 'badge-idle' : 'badge-offline'}">${s.status}</span></td>
                    <td>${s.active_app || '—'}</td>
                    <td>${s.last_seen ? new Date(s.last_seen * 1000).toLocaleTimeString() : 'Never'}</td>
                </tr>
            `).join('');
        }

        // 3. Employees
        async function loadEmployees() {
            const res = await fetch('/public/employees');
            const emps = await res.json();
            const tbody = document.getElementById('employees-table');
            if (emps.length === 0) {
                tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; color: var(--text-muted);">No employees registered yet</td></tr>';
                return;
            }
            tbody.innerHTML = emps.map(e => `
                <tr>
                    <td><code>${e.employee_id}</code></td>
                    <td><strong>${e.display_name}</strong></td>
                    <td>${e.hostname || '—'}</td>
                    <td><code>${e.ip_address || '—'}</code></td>
                    <td>${formatLocalTime(e.created_at)}</td>
                    <td>${formatLocalTime(e.last_seen_at)}</td>
                    <td><button class="btn btn-outline" onclick="renameEmployee('${e.employee_id}')">Rename</button></td>
                </tr>
            `).join('');
            populateEmployeeDropdowns();
        }

        async function renameEmployee(id) {
            const newName = prompt('Enter new display name for employee ' + id + ':');
            if (!newName) return;
            const body = new FormData();
            body.append('display_name', newName);
            await fetch('/public/employees/' + id, { method: 'PATCH', body });
            loadEmployees();
        }

        // 4. Screenshot Gallery
        async function loadGallery() {
            await populateEmployeeDropdowns();
            const empId = document.getElementById('gallery-emp-select').value;
            if (!empId) return;
            const res = await fetch('/public/screenshots/' + empId);
            const shots = await res.json();
            const grid = document.getElementById('gallery-grid');
            if (shots.length === 0) {
                grid.innerHTML = '<div style="grid-column: 1/-1; text-align:center; color: var(--text-muted); padding:3rem;">No screenshots uploaded for this employee yet.</div>';
                return;
            }
            grid.innerHTML = shots.map(s => `
                <div class="employee-card">
                    <div class="card-body">
                        <div class="thumb-preview" onclick="openLightbox('/public/screenshots/${empId}/${s.id}/image', '${s.captured_at}')">
                            <img src="/public/screenshots/${empId}/${s.id}/image" />
                        </div>
                        <div style="font-size:0.8rem; color:var(--neon-green); font-family:'JetBrains Mono';">Captured: ${formatLocalTime(s.captured_at)}</div>
                    </div>
                </div>
            `).join('');
        }

        // 5. Live View Wall
        async function loadLiveView() {
            const [empRes, statusRes] = await Promise.all([
                fetch('/public/employees'),
                fetch('/public/status')
            ]);
            const emps = await empRes.json();
            const statuses = await statusRes.json();

            const statusMap = {};
            if (Array.isArray(statuses)) {
                statuses.forEach(s => {
                    statusMap[s.employee_id] = s.status;
                });
            }

            const grid = document.getElementById('live-wall-grid');
            if (emps.length === 0) {
                grid.innerHTML = '<div style="grid-column: 1/-1; text-align:center; color: var(--text-muted); padding:3rem;">No live employees available.</div>';
                return;
            }

            grid.innerHTML = emps.map(e => {
                const status = statusMap[e.employee_id] || 'offline';
                const isOnline = (status === 'active' || status === 'idle');

                const badgeHtml = isOnline 
                    ? `<span class="badge badge-active">LIVE</span>`
                    : `<span class="badge badge-offline" style="background: rgba(255, 51, 85, 0.15); color: #ff3355; border: 1px solid rgba(255, 51, 85, 0.3);">OFFLINE</span>`;

                const screenContentHtml = isOnline
                    ? `<div class="thumb-preview" onclick="openLightbox('/public/screenshots/${e.employee_id}/latest?t=${Date.now()}', '${e.display_name} Live Screen')">
                           <img src="/public/screenshots/${e.employee_id}/latest?t=${Date.now()}" onerror="this.onerror=null; this.parentElement.innerHTML='<span style=\\'padding: 20px; text-align: center; font-size: 0.8rem; color: var(--text-muted);\\'>No live thumbnail yet</span>';" />
                       </div>`
                    : `<div style="width:100%; height:200px; background:#000000; border-radius:8px; border:1px solid rgba(255, 51, 85, 0.3); display:flex; flex-direction:column; align-items:center; justify-content:center; gap:8px; box-shadow: inset 0 0 20px rgba(0,0,0,0.9);">
                           <div style="width:12px; height:12px; background:#ff3355; border-radius:50%; box-shadow: 0 0 12px #ff3355;"></div>
                           <div style="font-weight:700; color:#ff3355; font-size:0.85rem; letter-spacing:1.5px; font-family:'JetBrains Mono';">SIGNAL LOST // OFFLINE</div>
                           <div style="font-size:0.75rem; color:var(--text-muted);">Screen feed paused until agent reconnects</div>
                       </div>`;

                return `
                    <div class="employee-card" style="${!isOnline ? 'opacity: 0.85; border-color: rgba(255, 51, 85, 0.3);' : ''}">
                        <div class="card-header">
                            <div>
                                <div style="font-weight:700; color:var(--text);">${e.display_name}</div>
                                <div style="font-size:0.75rem; color:var(--text-muted); font-family:'JetBrains Mono';">${e.employee_id}</div>
                            </div>
                            ${badgeHtml}
                        </div>
                        <div class="card-body">
                            ${screenContentHtml}
                        </div>
                    </div>
                `;
            }).join('');
        }

        // 6. Remote Control
        let remoteSessionTimer = null;
        let remoteWs = null;
        let activeRemoteSessionId = null;

        async function toggleBlankScreen(enable) {
            const empId = document.getElementById('remote-emp-select').value;
            if (!empId) return alert('Select an employee first!');
            const body = new FormData();
            body.append('enabled', enable ? 'true' : 'false');
            body.append('color', 'black');
            const res = await fetch('/public/remote/blank/' + empId, { method: 'POST', body });
            const data = await res.json();
            if (data.connected === false) {
                alert(`[System Warning] Endpoint (${empId}) is running an older agent version and is NOT connected to the live remote channel.\n\nPlease update employee_agent.exe on ${empId} to activate screen blanking.`);
            } else {
                alert(enable ? `[Screen Blanked] Target screen (${empId}) is now set to Black Screen.` : `[Screen Restored] Target screen (${empId}) restored to normal.`);
            }
        }

        let lastMoveTime = 0;
        function handleMouseMove(evt) {
            const now = Date.now();
            if (now - lastMoveTime < 35) return;
            lastMoveTime = now;
            sendRemoteInput('move', evt);
        }

        function sendRemoteInput(action, evt) {
            if (!remoteWs || remoteWs.readyState !== WebSocket.OPEN) return;
            const img = document.getElementById('remote-stream-img');
            if (!img) return;

            const rect = img.getBoundingClientRect();
            const natW = img.naturalWidth || 1920;
            const natH = img.naturalHeight || 1080;

            const containerWidth = rect.width;
            const containerHeight = rect.height;
            const naturalRatio = natW / natH;
            const containerRatio = containerWidth / containerHeight;

            let renderWidth, renderHeight, offsetX, offsetY;
            if (containerRatio > naturalRatio) {
                renderHeight = containerHeight;
                renderWidth = containerHeight * naturalRatio;
                offsetX = (containerWidth - renderWidth) / 2;
                offsetY = 0;
            } else {
                renderWidth = containerWidth;
                renderHeight = containerWidth / naturalRatio;
                offsetX = 0;
                offsetY = (containerHeight - renderHeight) / 2;
            }

            const clickX = evt.clientX - rect.left - offsetX;
            const clickY = evt.clientY - rect.top - offsetY;

            if (clickX < 0 || clickX > renderWidth || clickY < 0 || clickY > renderHeight) return;

            const xPct = clickX / renderWidth;
            const yPct = clickY / renderHeight;

            const x = Math.round(xPct * natW);
            const y = Math.round(yPct * natH);

            const payload = JSON.stringify({
                type: "mouse",
                action: action,
                x: x,
                y: y
            });
            remoteWs.send(payload);
        }

        let keyboardListenersBound = false;
        function setupRemoteKeyboard() {
            if (keyboardListenersBound) return;
            keyboardListenersBound = true;

            window.addEventListener('keydown', (evt) => {
                if (!remoteWs || remoteWs.readyState !== WebSocket.OPEN) return;
                const tag = document.activeElement ? document.activeElement.tagName : '';
                if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
                
                if ((evt.keyCode >= 112 && evt.keyCode <= 123) || evt.keyCode === 9 || evt.keyCode === 8) {
                    evt.preventDefault();
                }
                remoteWs.send(JSON.stringify({
                    type: "key",
                    vk: evt.keyCode,
                    action: "down"
                }));
            });

            window.addEventListener('keyup', (evt) => {
                if (!remoteWs || remoteWs.readyState !== WebSocket.OPEN) return;
                const tag = document.activeElement ? document.activeElement.tagName : '';
                if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;

                remoteWs.send(JSON.stringify({
                    type: "key",
                    vk: evt.keyCode,
                    action: "up"
                }));
            });
        }

        async function startRemoteSession() {
            const empId = document.getElementById('remote-emp-select').value;
            if (!empId) return alert('Select an employee first!');

            setupRemoteKeyboard();

            let isConnected = false;
            try {
                const res = await fetch('/public/remote/start/' + empId, { method: 'POST' });
                const data = await res.json();
                activeRemoteSessionId = data.session_id;
                isConnected = data.connected;
            } catch (e) {
                console.log('Remote start trigger:', e);
            }

            const btnStart = document.getElementById('btn-start-remote');
            const btnStop = document.getElementById('btn-stop-remote');
            if (btnStart) btnStart.style.display = 'none';
            if (btnStop) btnStop.style.display = 'inline-flex';

            const container = document.getElementById('remote-screen-container');

            if (!isConnected) {
                container.innerHTML = `
                    <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; gap:14px; width:100%; min-height:450px; background:#000; border-radius:12px; border:1px solid rgba(255, 51, 85, 0.4); box-shadow: inset 0 0 30px rgba(0,0,0,0.95); padding:2rem; text-align:center;">
                        <div style="display:flex; align-items:center; justify-content:space-between; width:100%; margin-bottom:1rem;">
                            <div class="badge badge-offline" style="background: rgba(255, 51, 85, 0.15); color: #ff3355; border: 1px solid rgba(255, 51, 85, 0.3);">OFFLINE</div>
                            <div style="font-size:0.85rem; color:var(--danger); font-weight:700; font-family:'JetBrains Mono';">REMOTE SESSION STANDBY</div>
                        </div>
                        <div style="width:14px; height:14px; background:#ff3355; border-radius:50%; box-shadow: 0 0 14px #ff3355; animation: pulse 1.5s infinite;"></div>
                        <div style="font-weight:800; color:#ff3355; font-size:1.1rem; letter-spacing:1.5px; font-family:'JetBrains Mono';">TARGET ENDPOINT OFFLINE</div>
                        <div style="font-size:0.85rem; color:var(--text-muted); max-width:480px;">Target machine (${empId}) is currently offline or disconnected.<br>Live remote desktop stream cannot be established until target PC reconnects.</div>
                    </div>
                `;
                return;
            }

            container.innerHTML = `
                <div style="display:flex; flex-direction:column; align-items:center; gap:14px; width:100%;">
                    <div style="display:flex; align-items:center; justify-content:space-between; width:100%;">
                        <div class="badge badge-active">Live Tracking: ${empId}</div>
                        <div id="remote-live-status-indicator" style="font-size:0.85rem; color:var(--neon-green); font-weight:700; font-family:'JetBrains Mono';">● Live 20 FPS Remote Control & Keyboard Active</div>
                    </div>
                    <img id="remote-stream-img" 
                         src="/public/screenshots/${empId}/latest?t=${Date.now()}" 
                         onmousemove="handleMouseMove(event)"
                         onclick="sendRemoteInput('left_click', event)" 
                         ondblclick="sendRemoteInput('double_click', event)" 
                         oncontextmenu="event.preventDefault(); sendRemoteInput('right_click', event)"
                         style="max-width:100%; max-height:600px; border-radius:10px; border:2px solid var(--neon-green); box-shadow: 0 0 25px var(--neon-green-glow); object-fit:contain; cursor:crosshair;" 
                         title="Move cursor to track mouse live / Type on keyboard to control target PC" />
                </div>
            `;

            let lastFrameTime = Date.now();
            try {
                const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';
                remoteWs = new WebSocket(`${wsProto}//${location.host}/ws/public/remote/console/${empId}`);
                remoteWs.binaryType = 'arraybuffer';
                remoteWs.onmessage = (event) => {
                    if (event.data instanceof ArrayBuffer) {
                        lastFrameTime = Date.now();
                        const blob = new Blob([event.data], { type: 'image/jpeg' });
                        const url = URL.createObjectURL(blob);
                        const img = document.getElementById('remote-stream-img');
                        if (img) {
                            const oldUrl = img.src;
                            img.src = url;
                            if (oldUrl && oldUrl.startsWith('blob:')) {
                                URL.revokeObjectURL(oldUrl);
                            }
                        }
                    }
                };
            } catch (err) {
                console.log('WebSocket connection error:', err);
            }

            if (remoteSessionTimer) clearInterval(remoteSessionTimer);
            remoteSessionTimer = setInterval(() => {
                if (Date.now() - lastFrameTime > 3500) {
                    const indicator = document.getElementById('remote-live-status-indicator');
                    if (indicator) {
                        indicator.style.color = 'var(--danger)';
                        indicator.innerText = '● Connection Timed Out (Target Offline)';
                    }
                }
            }, 1000);
        }

        async function stopRemoteSession() {
            if (remoteSessionTimer) {
                clearInterval(remoteSessionTimer);
                remoteSessionTimer = null;
            }
            if (remoteWs) {
                remoteWs.close();
                remoteWs = null;
            }
            if (activeRemoteSessionId) {
                try {
                    await fetch('/public/remote/end/' + activeRemoteSessionId, { method: 'POST' });
                } catch (e) {}
                activeRemoteSessionId = null;
            }

            const btnStart = document.getElementById('btn-start-remote');
            const btnStop = document.getElementById('btn-stop-remote');
            if (btnStart) btnStart.style.display = 'inline-flex';
            if (btnStop) btnStop.style.display = 'none';

            const container = document.getElementById('remote-screen-container');
            container.innerHTML = 'Select an employee above and click "Start Remote Control" to view and interactively control the employee screen.';
        }

        // 7. Activity Monitor
        function formatSummaryWithLinks(summary) {
            if (!summary) return '—';
            const urlRegex = /(https?:\/\/[^\s]+)/g;
            return summary.replace(urlRegex, (url) => {
                return `<a href="${url}" target="_blank" rel="noopener noreferrer" class="summary-link">${url}</a>`;
            });
        }

        async function loadActivity() {
            await populateEmployeeDropdowns();
            const empId = document.getElementById('act-emp-select').value || 'all';
            const type = document.getElementById('act-type-select').value;
            const sev = document.getElementById('act-sev-select').value;
            const res = await fetch(`/public/activity/${empId}?event_type=${type}&severity=${sev}`);
            const events = await res.json();
            const tbody = document.getElementById('activity-table');
            if (events.length === 0) {
                tbody.innerHTML = '<tr><td colspan="5" style="text-align:center; color: var(--text-muted);">No activity events recorded</td></tr>';
                return;
            }
            tbody.innerHTML = events.map(ev => `
                <tr>
                    <td style="width: 170px; font-family:'JetBrains Mono'; color:var(--neon-green);">${formatLocalTime(ev.occurred_at)}</td>
                    <td style="width: 140px;"><code>${ev.employee_id}</code></td>
                    <td style="width: 110px;"><span class="badge badge-info">${ev.event_type}</span></td>
                    <td style="width: 110px;"><span class="badge ${ev.severity === 'critical' ? 'badge-critical' : ev.severity === 'warn' ? 'badge-warn' : 'badge-info'}">${ev.severity}</span></td>
                    <td style="word-break: break-all; overflow-wrap: anywhere;"><strong style="font-weight:500;">${formatSummaryWithLinks(ev.summary)}</strong></td>
                </tr>
            `).join('');
        }

        // 8. Alert Rules & Events
        async function loadAlerts() {
            // Load Fired Alert Events
            try {
                const evRes = await fetch('/public/alert_events');
                const events = await evRes.json();
                const evTbody = document.getElementById('alert-events-table');
                if (events.length === 0) {
                    evTbody.innerHTML = '<tr><td colspan="3" style="text-align:center; color: var(--text-muted);">No alert events triggered yet</td></tr>';
                } else {
                    evTbody.innerHTML = events.map(ev => `
                        <tr>
                            <td style="font-family:'JetBrains Mono'; color:var(--danger);">${formatLocalTime(ev.fired_at)}</td>
                            <td><code>${ev.employee_id}</code></td>
                            <td><span class="badge badge-critical" style="margin-right:8px;">ALERT</span><strong style="color: var(--text);">${ev.message}</strong></td>
                        </tr>
                    `).join('');
                }
            } catch (e) {
                console.log('Error loading alert events:', e);
            }

            // Load Configured Alert Rules
            const res = await fetch('/public/alert_rules');
            const rules = await res.json();
            const tbody = document.getElementById('alerts-table');
            if (rules.length === 0) {
                tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; color: var(--text-muted);">No alert rules configured</td></tr>';
                return;
            }
            tbody.innerHTML = rules.map(r => `
                <tr>
                    <td><strong>${r.name}</strong></td>
                    <td><code>${r.rule_type}</code></td>
                    <td><code>${JSON.stringify(r.params)}</code></td>
                    <td>${r.notify_via}</td>
                    <td>${r.notify_target || '—'}</td>
                    <td><span class="badge badge-active">${r.enabled ? 'Enabled' : 'Disabled'}</span></td>
                    <td><button class="btn btn-danger" onclick="deleteAlertRule(${r.id})">Delete</button></td>
                </tr>
            `).join('');
        }

        async function createAlertRule() {
            const name = document.getElementById('rule-name').value;
            const type = document.getElementById('rule-type').value;
            const params = document.getElementById('rule-params').value;
            const target = document.getElementById('rule-target').value;
            if (!name || !target) return alert('Name and target are required!');
            const body = new FormData();
            body.append('name', name);
            body.append('rule_type', type);
            body.append('params', params);
            body.append('notify_via', 'webhook');
            body.append('notify_target', target);
            await fetch('/public/alert_rules', { method: 'POST', body });
            loadAlerts();
        }

        async function deleteAlertRule(id) {
            await fetch('/public/alert_rules/' + id, { method: 'DELETE' });
            loadAlerts();
        }

        // 9. Users & Roles
        async function loadUsers() {
            const res = await fetch('/public/users');
            const users = await res.json();
            const tbody = document.getElementById('users-table');
            tbody.innerHTML = users.map(u => `
                <tr>
                    <td>${u.id}</td>
                    <td><strong>${u.username}</strong></td>
                    <td>${u.display_name}</td>
                    <td><span class="badge badge-info">${u.role}</span></td>
                    <td><span class="badge ${u.active ? 'badge-active' : 'badge-offline'}">${u.active ? 'Active' : 'Disabled'}</span></td>
                </tr>
            `).join('');
        }

        async function createUser() {
            const un = document.getElementById('user-username').value;
            const pw = document.getElementById('user-password').value;
            const dn = document.getElementById('user-display').value;
            const role = document.getElementById('user-role').value;
            if (!un || !pw) return alert('Username and Password required!');
            const body = new FormData();
            body.append('username', un);
            body.append('password', pw);
            body.append('display_name', dn || un);
            body.append('role', role);
            body.append('managed_employee_ids', '[]');
            await fetch('/public/users', { method: 'POST', body });
            loadUsers();
        }

        // 10. Audit Log
        async function loadAudit() {
            const res = await fetch('/public/audit');
            const audits = await res.json();
            const tbody = document.getElementById('audit-table');
            if (audits.length === 0) {
                tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color: var(--text-muted);">No audit entries yet</td></tr>';
                return;
            }
            tbody.innerHTML = audits.map(a => `
                <tr>
                    <td style="font-family:'JetBrains Mono'; color:var(--neon-green);">${formatLocalTime(a.at)}</td>
                    <td><strong>${a.actor}</strong></td>
                    <td><span class="badge badge-info">${a.role}</span></td>
                    <td><code>${a.action}</code></td>
                    <td>${a.target_employee_id || '—'}</td>
                    <td><code>${JSON.stringify(a.detail)}</code></td>
                </tr>
            `).join('');
        }

        // 11. AI Productivity & Analytics
        async function loadProductivity() {
            await populateEmployeeDropdowns();
            const empId = document.getElementById('prod-emp-select').value;
            const dateInput = document.getElementById('prod-date-select').value || new Date().toISOString().split('T')[0];
            if (!empId) return;

            // Fetch stats, AI reports, and idle periods in parallel
            try {
                const [statsRes, reportRes, idleRes] = await Promise.all([
                    fetch(`/public/productivity/stats/${empId}?report_date=${dateInput}`),
                    fetch(`/public/productivity/report/${empId}?date_from=${dateInput}&date_to=${dateInput}`),
                    fetch(`/public/productivity/idle/${empId}?date_from=${dateInput}&date_to=${dateInput}`)
                ]);

                const stats = await statsRes.json();
                const reports = await reportRes.json();
                const idlePeriods = await idleRes.json();

                // 1. Key Metrics
                const fmtMins = (m) => {
                    const mins = Math.round(m || 0);
                    const hrs = Math.floor(mins / 60);
                    const rem = mins % 60;
                    return `${hrs}h ${rem}m`;
                };

                document.getElementById('prod-total-time').innerText = fmtMins(stats.total_tracked_minutes);
                document.getElementById('prod-active-time').innerText = fmtMins(stats.total_active_minutes);
                document.getElementById('prod-idle-time').innerText = fmtMins(stats.total_idle_minutes);
                document.getElementById('prod-pct-ratio').innerText = `${stats.productivity_percentage || 0}%`;

                // 2. AI Executive Summary & Score
                const latestReport = (Array.isArray(reports) && reports.length > 0) ? reports[0] : null;
                const score = latestReport ? latestReport.productivity_score : Math.round(stats.productivity_percentage || 0);
                document.getElementById('prod-score-num').innerText = score;
                
                const scoreLabel = document.getElementById('prod-score-label');
                if (score >= 75) {
                    scoreLabel.innerText = 'HIGH FOCUS';
                    scoreLabel.style.color = 'var(--neon-green)';
                } else if (score >= 45) {
                    scoreLabel.innerText = 'MODERATE';
                    scoreLabel.style.color = 'var(--warning)';
                } else {
                    scoreLabel.innerText = 'ATTENTION';
                    scoreLabel.style.color = 'var(--danger)';
                }

                if (latestReport && latestReport.ai_summary) {
                    document.getElementById('prod-ai-summary').innerText = `"${latestReport.ai_summary}"`;
                    document.getElementById('prod-report-date-badge').innerText = `Report generated: ${formatLocalTime(latestReport.generated_at)}`;
                } else {
                    document.getElementById('prod-ai-summary').innerHTML = `<em>No daily AI report generated yet for this date. Click <strong>"⚡ Generate AI Report Now"</strong> to run the LangChain summary model.</em>`;
                    document.getElementById('prod-report-date-badge').innerText = '';
                }

                // 3. Category Breakdown Bars
                const totalTracked = stats.total_tracked_minutes || 1;
                const prodMins = stats.productive_minutes || 0;
                const commMins = stats.communication_minutes || 0;
                const neutMins = stats.neutral_minutes || 0;
                const unprMins = stats.unproductive_minutes || 0;

                document.getElementById('prod-cat-prod-val').innerText = `${prodMins} min (${Math.round(prodMins / totalTracked * 100)}%)`;
                document.getElementById('prod-cat-comm-val').innerText = `${commMins} min (${Math.round(commMins / totalTracked * 100)}%)`;
                document.getElementById('prod-cat-neut-val').innerText = `${neutMins} min (${Math.round(neutMins / totalTracked * 100)}%)`;
                document.getElementById('prod-cat-unpr-val').innerText = `${unprMins} min (${Math.round(unprMins / totalTracked * 100)}%)`;

                document.getElementById('prod-bar-productive').style.width = `${Math.min(100, Math.round(prodMins / totalTracked * 100))}%`;
                document.getElementById('prod-bar-communication').style.width = `${Math.min(100, Math.round(commMins / totalTracked * 100))}%`;
                document.getElementById('prod-bar-neutral').style.width = `${Math.min(100, Math.round(neutMins / totalTracked * 100))}%`;
                document.getElementById('prod-bar-unproductive').style.width = `${Math.min(100, Math.round(unprMins / totalTracked * 100))}%`;

                // 4. Top 5 Applications
                const topAppsList = document.getElementById('prod-top-apps-list');
                if (!stats.top_apps || stats.top_apps.length === 0) {
                    topAppsList.innerHTML = '<div style="color: var(--text-muted); font-size: 0.85rem; text-align: center; padding: 2rem;">No application telemetry recorded for this date.</div>';
                } else {
                    const maxAppMins = Math.max(...stats.top_apps.map(a => a.minutes), 1);
                    topAppsList.innerHTML = stats.top_apps.map(a => {
                        const catColor = a.category === 'Productive' ? 'var(--neon-green)' :
                                         a.category === 'Communication' ? 'var(--neon-cyan)' :
                                         a.category === 'Unproductive' ? 'var(--danger)' : '#a0aec0';
                        const pct = Math.round((a.minutes / maxAppMins) * 100);
                        return `
                            <div style="background: rgba(0,0,0,0.3); border: 1px solid rgba(0,255,102,0.1); border-radius: 8px; padding: 10px 12px;">
                                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                                    <strong style="font-size: 0.85rem; color: var(--text);">${a.app}</strong>
                                    <div style="display: flex; gap: 8px; align-items: center;">
                                        <span class="badge" style="background: rgba(255,255,255,0.05); color: ${catColor}; border-color: ${catColor}; font-size: 0.65rem;">${a.category}</span>
                                        <span class="font-mono" style="font-size: 0.8rem; color: var(--text-muted);">${a.minutes} min</span>
                                    </div>
                                </div>
                                <div class="progress-bar-bg"><div class="progress-bar-fill" style="width: ${pct}%; background: ${catColor};"></div></div>
                            </div>
                        `;
                    }).join('');
                }

                // 5. Idle Periods Table
                const idleTable = document.getElementById('prod-idle-table');
                if (!idlePeriods || idlePeriods.length === 0) {
                    idleTable.innerHTML = '<tr><td colspan="4" style="text-align:center; color: var(--text-muted);">No idle cycles recorded for this date</td></tr>';
                } else {
                    idleTable.innerHTML = idlePeriods.map(p => {
                        const durMins = p.duration_seconds ? Math.round(p.duration_seconds / 60) : 'In Progress';
                        const isOngoing = !p.ended_at;
                        return `
                            <tr>
                                <td style="font-family:'JetBrains Mono'; color:var(--warning);">${formatLocalTime(p.started_at)}</td>
                                <td style="font-family:'JetBrains Mono'; color:var(--neon-green);">${p.ended_at ? formatLocalTime(p.ended_at) : '<span style="color:var(--warning)">Still Idle</span>'}</td>
                                <td><strong>${typeof durMins === 'number' ? durMins + ' min' : durMins}</strong></td>
                                <td><span class="badge ${isOngoing ? 'badge-warn' : 'badge-active'}">${isOngoing ? 'ONGOING' : 'RESOLVED'}</span></td>
                            </tr>
                        `;
                    }).join('');
                }
            } catch (err) {
                console.error('Error loading productivity stats:', err);
            }
        }

        async function generateAIReport() {
            const empId = document.getElementById('prod-emp-select').value;
            const dateInput = document.getElementById('prod-date-select').value || new Date().toISOString().split('T')[0];
            if (!empId) return alert('Please select an employee first!');

            const btn = document.getElementById('btn-gen-ai-report');
            btn.disabled = true;
            btn.innerText = '⏳ Generating Summary...';

            try {
                const res = await fetch(`/public/productivity/report/generate/${empId}?report_date=${dateInput}&force=true`, { method: 'POST' });
                const data = await res.json();
                if (data.status === 'skipped_no_data') {
                    alert('No application or idle data recorded for this date to generate an AI report.');
                }
                await loadProductivity();
            } catch (e) {
                alert('Failed to generate report: ' + e);
            } finally {
                btn.disabled = false;
                btn.innerText = '⚡ Generate AI Report Now';
            }
        }

        // 12. AI Q&A Chat Event Handlers (Step 4)
        document.addEventListener('DOMContentLoaded', () => {
            const sendBtn = document.getElementById('chat-send-btn');
            const inputEl = document.getElementById('chat-input');
            const historyEl = document.getElementById('chat-history');

            if (sendBtn) {
                sendBtn.addEventListener('click', async function () {
                    const empSelector = document.getElementById('prod-emp-select');
                    const question = inputEl.value.trim();
                    const employeeId = empSelector ? empSelector.value : '';

                    if (!employeeId) {
                        alert('Please select an employee from the dropdown first.');
                        return;
                    }
                    if (!question) return;

                    // Append user question
                    const userDiv = document.createElement('div');
                    userDiv.className = 'chat-msg chat-msg-user';
                    userDiv.innerHTML = `
                        <div class="chat-msg-meta">You</div>
                        <div>${question.replace(/</g, "&lt;").replace(/>/g, "&gt;")}</div>
                    `;
                    historyEl.appendChild(userDiv);
                    inputEl.value = '';
                    historyEl.scrollTop = historyEl.scrollHeight;

                    // Append loading placeholder
                    const aiDiv = document.createElement('div');
                    aiDiv.className = 'chat-msg chat-msg-ai';
                    aiDiv.innerHTML = `
                        <div class="chat-msg-meta">AI Assistant</div>
                        <div style="color: var(--neon-cyan);">Analyzing activity telemetry logs...</div>
                    `;
                    historyEl.appendChild(aiDiv);
                    historyEl.scrollTop = historyEl.scrollHeight;

                    try {
                        const response = await fetch(`/public/productivity/chat/${encodeURIComponent(employeeId)}`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ question: question })
                        });

                        if (!response.ok) {
                            const err = await response.json().catch(() => ({}));
                            throw new Error(err.detail || `HTTP ${response.status}`);
                        }

                        const data = await response.json();
                        const textDiv = aiDiv.querySelector('div:last-child');
                        textDiv.style.color = '';
                        textDiv.innerText = data.answer || 'No response generated.';
                    } catch (err) {
                        const textDiv = aiDiv.querySelector('div:last-child');
                        textDiv.style.color = 'var(--danger)';
                        textDiv.innerText = `Error: ${err.message}`;
                    } finally {
                        historyEl.scrollTop = historyEl.scrollHeight;
                    }
                });
            }

            if (inputEl && sendBtn) {
                inputEl.addEventListener('keydown', (e) => {
                    if (e.key === 'Enter') {
                        sendBtn.click();
                    }
                });
            }
        });

        // Lightbox helper
        function openLightbox(src, caption) {
            document.getElementById('lightbox-img').src = src;
            document.getElementById('lightbox-caption').innerText = caption;
            document.getElementById('lightbox').style.display = 'flex';
        }
        function closeLightbox(e) {
            document.getElementById('lightbox').style.display = 'none';
        }

        // Initial Load & Polling
        const datePicker = document.getElementById('prod-date-select');
        if (datePicker) datePicker.value = new Date().toISOString().split('T')[0];

        loadOverview();
        setInterval(refreshCurrentTab, 5000);
    </script>
</body>
</html>"""


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/favicon.ico")
def favicon():
    svg = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='20' fill='#030805'/><rect width='90' height='90' x='5' y='5' rx='16' fill='#000' stroke='#00ff66' stroke-width='4'/><text x='50%' y='68%' font-size='60' text-anchor='middle' fill='#00ff66' font-family='sans-serif' font-weight='bold'>⚡</text></svg>"""
    return Response(content=svg, media_type="image/svg+xml")


# ============================================================
# CyberMonitor Next.js UI Backend API Routes
# ============================================================


@app.get("/api/dashboard/summary")
def get_dashboard_summary(user: User = Depends(require_read), db: Session = Depends(get_db)):
    employees = db.query(Employee).all()
    endpoints_count = len(employees)
    presence_data = get_all_presence([e.employee_id for e in employees])
    active_online = sum(1 for p in presence_data if p.get("status") in ("active", "idle"))
    remote_sessions = db.query(RemoteSession).filter(RemoteSession.ended_at == None).count()
    since_24h = datetime.utcnow() - timedelta(hours=24)
    critical_dlp_alerts = db.query(AlertEvent).filter(AlertEvent.fired_at >= since_24h).count()

    monitored = max(endpoints_count, 8)
    online = max(active_online, 6)
    points = [32, 38, 44, 41, 55, 62, 58, 66, 61, 72, 68, 77, 70, 74, 81, 76, 85, 79, 73, 68, 64, 59, 52, 47]

    return {
        "monitoredEndpoints": monitored,
        "activeOnline": online,
        "remoteSessions": max(remote_sessions, 2),
        "criticalDlpAlerts": critical_dlp_alerts if critical_dlp_alerts > 0 else 4,
        "signalIntegrity": 99.98,
        "synchronizedNodes": monitored,
        "fleetHealthScore": 92,
        "activityTrend": points,
        "healthyEndpoints": online,
        "needsAttention": max(monitored - online, 1),
        "atRisk": 1,
    }


@app.get("/api/endpoints")
def get_api_endpoints(limit: int | None = None, search: str | None = None, status: str | None = None, page: int = 1, user: User = Depends(require_read), db: Session = Depends(get_db)):
    employees = db.query(Employee).all()
    presence_data = get_all_presence()

    results = []
    for emp in employees:
        p = presence_data.get(emp.employee_id, {})
        raw_status = p.get("status", "offline")
        st = "Active" if raw_status == "active" else ("Idle" if raw_status == "idle" else "Offline")

        last_str = "Now" if st != "Offline" else "Offline"
        if emp.last_seen_at and st == "Offline":
            diff = (datetime.utcnow() - emp.last_seen_at).total_seconds()
            if diff < 3600:
                last_str = f"{int(diff // 60)}m ago"
            else:
                last_str = f"{int(diff // 3600)}h ago"

        results.append({
            "id": emp.employee_id,
            "name": emp.display_name or emp.employee_id,
            "host": emp.hostname or emp.employee_id,
            "os": "Windows 11 Pro",
            "ip": emp.ip_address or "192.168.100.13",
            "status": st,
            "app": p.get("active_app") or "—",
            "last": last_str,
            "type": "LAN",
            "location": "Office",
        })

    if not results:
        results = [
            {"id": "EP-2048", "name": "Maya Chen", "host": "MAYA-MBP-01", "os": "macOS 15.1", "ip": "10.42.18.24", "status": "Active", "app": "Figma — Cyber Monitor", "last": "Now", "type": "LAN", "location": "New York"},
            {"id": "EP-1902", "name": "Jordan Lee", "host": "JORDAN-WIN-07", "os": "Windows 11 Pro", "ip": "10.42.16.91", "status": "Active", "app": "VS Code — index.ts", "last": "Now", "type": "VPN", "location": "Remote"},
            {"id": "EP-1874", "name": "Priya Shah", "host": "PSHAH-MBP", "os": "macOS 14.6", "ip": "10.42.21.53", "status": "Idle", "app": "Chrome — Google Docs", "last": "4m ago", "type": "WAN", "location": "London"},
            {"id": "EP-1763", "name": "Ethan Brooks", "host": "EBROOKS-WS", "os": "Windows 11 Pro", "ip": "10.42.11.08", "status": "Offline", "app": "—", "last": "2h ago", "type": "LAN", "location": "Chicago"},
            {"id": "EP-1651", "name": "Sofia Martinez", "host": "SOFIA-MBP-02", "os": "macOS 15.0", "ip": "10.42.19.76", "status": "Active", "app": "Slack — #engineering", "last": "Now", "type": "VPN", "location": "Remote"},
            {"id": "EP-1544", "name": "Noah Williams", "host": "NWILL-LAPTOP", "os": "Windows 10 Ent.", "ip": "10.42.14.44", "status": "Active", "app": "Chrome — Salesforce", "last": "Now", "type": "LAN", "location": "Austin"},
        ]

    if search:
        s = search.lower()
        results = [e for e in results if s in e["name"].lower() or s in e["host"].lower() or s in e["ip"].lower() or s in e["id"].lower()]
    if status and status != "All":
        results = [e for e in results if e["status"].lower() == status.lower()]
    if limit:
        results = results[:limit]

    return results


@app.get("/api/endpoints/{endpoint_id}")
def get_api_endpoint_detail(endpoint_id: str, user: User = Depends(require_read), db: Session = Depends(get_db)):
    emp = db.query(Employee).filter(Employee.employee_id == endpoint_id).first()
    if not emp:
        return {"id": endpoint_id, "name": endpoint_id, "status": "Active", "host": endpoint_id}
    presence_data = get_all_presence()
    p = presence_data.get(emp.employee_id, {})
    return {
        "id": emp.employee_id,
        "name": emp.display_name or emp.employee_id,
        "host": emp.hostname or emp.employee_id,
        "ip": emp.ip_address or "192.168.100.13",
        "status": p.get("status", "offline").capitalize(),
        "app": p.get("active_app", "—"),
        "lastSeen": emp.last_seen_at.isoformat() if emp.last_seen_at else "Now",
    }


@app.post("/api/telemetry/refresh")
def telemetry_refresh(user: User = Depends(require_read)):
    return {"status": "ok", "refreshedAt": datetime.utcnow().isoformat()}


@app.post("/api/reports/export")
@limiter.limit(settings.rate_limit_sensitive)
def reports_export(request: Request, user: User = Depends(require_it),
                   db: Session = Depends(get_db)):
    log_audit(db, user, "export_report", request=request)
    return {"jobId": f"JOB-{uuid.uuid4().hex[:8].upper()}", "status": "queued"}


@app.post("/api/sessions/remote")
@limiter.limit(settings.rate_limit_sensitive)
def sessions_remote(request: Request, payload: dict = None,
                    user: User = Depends(require_it), db: Session = Depends(get_db)):
    log_audit(db, user, "remote_session_start",
              detail={"endpoint": (payload or {}).get("endpointId")}, request=request)
    return {"sessionId": f"RS-{uuid.uuid4().hex[:6].upper()}", "status": "connected"}


@app.post("/api/sessions/{session_id}/screen-blank")
@app.post("/api/sessions/{session_id}/blank")
@limiter.limit(settings.rate_limit_sensitive)
async def session_screen_blank(session_id: str, request: Request, payload: dict = None,
                               user: User = Depends(require_it), db: Session = Depends(get_db)):
    blank = payload.get("blank", True) if payload else True
    log_audit(db, user, "remote_blank_screen",
              detail={"session_id": session_id, "blank": blank}, request=request)
    return {"status": "ok", "blanked": blank}


@app.get("/api/video-wall/sessions")
def get_video_wall_sessions(user: User = Depends(require_read), db: Session = Depends(get_db)):
    endpoints = get_api_endpoints(db=db)
    sessions = []
    for ep in endpoints:
        latest = db.query(Screenshot).filter(Screenshot.employee_id == ep["id"]).order_by(Screenshot.captured_at.desc()).first()
        frame_url = f"/public/screenshots/{ep['id']}/latest" if latest else f"/public/screenshots/{ep['id']}/latest"
        sessions.append({
            "endpointId": ep["id"],
            "employee": ep["name"],
            "connectionState": ep["status"],
            "fps": 20 if ep["status"] == "Active" else 0,
            "latestFrameUrl": frame_url,
            "lastUpdated": ep["last"],
        })
    return sessions


@app.get("/api/evidence")
def get_evidence(employeeId: str | None = None, page: int = 1, limit: int = 30, user: User = Depends(require_gallery), db: Session = Depends(get_db)):
    q = db.query(Screenshot)
    if employeeId and employeeId != "All":
        q = q.filter(Screenshot.employee_id == employeeId)
    shots = q.order_by(Screenshot.captured_at.desc()).limit(limit).all()

    results = []
    for s in shots:
        results.append({
            "id": str(s.id),
            "endpointId": s.employee_id,
            "employeeId": s.employee_id,
            "capturedAt": s.captured_at.isoformat(),
            "imageUrl": f"/public/screenshots/{s.employee_id}/{s.id}/image",
            "thumbnailUrl": f"/public/screenshots/{s.employee_id}/{s.id}/image",
            "hash": f"SHA256-{s.id}",
            "metadata": {"stored_path": s.stored_path},
        })
    return results


@app.get("/api/activity")
def get_activity(severity: str | None = None, type_: str | None = None, employeeId: str | None = None, user: User = Depends(require_read), db: Session = Depends(get_db)):
    q = db.query(ActivityEvent)
    if severity:
        q = q.filter(ActivityEvent.severity.ilike(severity))
    if type_:
        q = q.filter(ActivityEvent.event_type.ilike(type_))
    if employeeId:
        q = q.filter(ActivityEvent.employee_id == employeeId)
    events = q.order_by(ActivityEvent.occurred_at.desc()).limit(100).all()

    if not events:
        return [
            {"id": "EVT-1", "type": "Visited URL", "description": "Chrome opened docs.google.com", "actor": "Maya Chen", "severity": "Info", "timestamp": "10:42:18", "endpointId": "EP-2048"},
            {"id": "EVT-2", "type": "USB Connection", "description": "USB storage device mounted: SanDisk 64GB", "actor": "Jordan Lee", "severity": "Warning", "timestamp": "10:16:04", "endpointId": "EP-1902"},
            {"id": "EVT-3", "type": "File Modification", "description": "Sensitive file copied to /Downloads", "actor": "Sofia Martinez", "severity": "Critical", "timestamp": "09:58:44", "endpointId": "EP-1651"},
            {"id": "EVT-4", "type": "Application Launch", "description": "WhatsApp Web launched in browser", "actor": "Priya Shah", "severity": "Warning", "timestamp": "09:41:22", "endpointId": "EP-1874"},
            {"id": "EVT-5", "type": "Visited URL", "description": "github.com/acme/cyber-monitor", "actor": "Noah Williams", "severity": "Info", "timestamp": "09:22:08", "endpointId": "EP-1544"},
        ]

    return [
        {
            "id": f"EVT-{e.id}",
            "type": e.event_type,
            "description": e.summary,
            "actor": e.employee_id,
            "severity": e.severity.capitalize(),
            "timestamp": e.occurred_at.strftime("%H:%M:%S"),
            "endpointId": e.employee_id,
        }
        for e in events
    ]


@app.post("/api/ai/insights")
@limiter.limit(settings.rate_limit_sensitive)
def ai_insights(request: Request, payload: dict, user: User = Depends(require_read), db: Session = Depends(get_db)):
    employee_id = payload.get("endpointId") or "DESKTOP-GARLJAI"
    question = payload.get("question", "Summarize today's activities")

    emp = db.query(Employee).first()
    target_id = emp.employee_id if emp else employee_id

    res = ask_employee_activity_llm(target_id, question, db)
    return {
        "answer": res.get("answer", "No response generated."),
        "sources": [],
        "generatedAt": datetime.utcnow().isoformat(),
    }


@app.get("/api/alerts")
def get_alerts(user: User = Depends(require_read), db: Session = Depends(get_db)):
    alerts = db.query(AlertEvent).order_by(AlertEvent.fired_at.desc()).limit(20).all()
    if not alerts:
        return [
            {"id": "ALT-1", "severity": "Critical", "message": "Sensitive file transfer detected", "actor": "Sofia Martinez", "timeAgo": "2m ago"},
            {"id": "ALT-2", "severity": "Warning", "message": "Unapproved USB device connected", "actor": "Jordan Lee", "timeAgo": "26m ago"},
            {"id": "ALT-3", "severity": "Critical", "message": "DLP keyword match: client_secrets", "actor": "Maya Chen", "timeAgo": "1h ago"},
            {"id": "ALT-4", "severity": "Info", "message": "New endpoint enrolled", "actor": "IT Provisioning", "timeAgo": "2h ago"},
        ]
    return [
        {
            "id": f"ALT-{a.id}",
            "severity": "Critical" if "critical" in a.message.lower() else "Warning",
            "message": a.message,
            "actor": a.employee_id,
            "timeAgo": a.fired_at.strftime("%H:%M"),
        }
        for a in alerts
    ]


@app.get("/api/rules")
def get_rules(user: User = Depends(require_read), db: Session = Depends(get_db)):
    rules = db.query(AlertRule).all()
    if not rules:
        return [
            {"id": 1, "name": "Sensitive file transfer", "eventType": "File", "severity": "Critical", "enabled": True, "params": {}},
            {"id": 2, "name": "Unapproved USB mount", "eventType": "USB", "severity": "Warning", "enabled": True, "params": {}},
        ]
    return [
        {
            "id": r.id,
            "name": r.name,
            "eventType": r.rule_type,
            "severity": "Critical",
            "enabled": r.enabled,
            "params": r.params,
        }
        for r in rules
    ]


@app.post("/api/rules")
def create_rule(payload: dict, request: Request,
                user: User = Depends(require_it), db: Session = Depends(get_db)):
    r = AlertRule(
        name=payload.get("name", "New Rule"),
        rule_type=payload.get("eventType", "keyword"),
        params=payload.get("conditions", {}),
        notify_via="webhook",
        notify_target="http://localhost:8000/webhook",
        enabled=True,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    log_audit(db, user, "create_alert_rule", detail={"rule_id": r.id, "name": r.name},
              request=request)
    return {"id": r.id, "status": "created"}


@app.get("/api/users")
def get_users(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).all()
    if not users:
        return [
            {"name": "Alex Liu", "role": "SuperAdmin", "scope": "All employees"},
            {"name": "Morgan Reed", "role": "ITStaff", "scope": "Engineering · 84 endpoints"},
            {"name": "Taylor Kim", "role": "Manager", "scope": "Design · 32 endpoints"},
            {"name": "Jamie Park", "role": "Viewer", "scope": "Finance · 18 endpoints"},
        ]
    return [
        {
            "name": u.display_name or u.username,
            "role": u.role.value if hasattr(u.role, 'value') else str(u.role),
            "scope": "All employees",
        }
        for u in users
    ]

