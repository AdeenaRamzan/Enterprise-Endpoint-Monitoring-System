from datetime import datetime, timedelta

import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from config import settings
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from models import Role, User, get_db
from sqlalchemy.orm import Session

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

# Phase 1.4: argon2id is the password hashing standard. Existing bcrypt hashes
# still verify (fallback below) so no one is locked out; they transparently
# upgrade to argon2 on next successful login (see needs_rehash / login flow).
_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    # argon2 hashes start with "$argon2"; anything else is a legacy bcrypt hash.
    if password_hash.startswith("$argon2"):
        try:
            return _ph.verify(password_hash, password)
        except VerifyMismatchError:
            return False
        except Exception:
            return False
    # Legacy bcrypt verification (truncate to bcrypt's 72-byte limit).
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def validate_password_strength(password: str) -> list[str]:
    """Return a list of problems (empty = acceptable). Used by the first-run
    wizard and any password change (Phase 1.7)."""
    problems = []
    if len(password) < 12:
        problems.append("at least 12 characters")
    if not any(c.islower() for c in password):
        problems.append("a lowercase letter")
    if not any(c.isupper() for c in password):
        problems.append("an uppercase letter")
    if not any(c.isdigit() for c in password):
        problems.append("a digit")
    return problems


def needs_rehash(password_hash: str) -> bool:
    """True if the stored hash should be upgraded to current argon2 params
    (also true for any legacy bcrypt hash)."""
    if not password_hash.startswith("$argon2"):
        return True
    try:
        return _ph.check_needs_rehash(password_hash)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Login lockout (Phase 1.6): after `login_max_failures` failed attempts for a
# username, lock that username for `login_lockout_minutes`. In-memory is fine
# for the single-process v1 (it fails safe: a restart clears locks, it never
# unlocks early). Keyed by username so an attacker can't lock a victim out by
# guessing — a successful login clears the counter.
# ---------------------------------------------------------------------------
_login_failures: dict[str, list[datetime]] = {}
_login_locked_until: dict[str, datetime] = {}


def login_is_locked(username: str) -> tuple[bool, int]:
    """Return (locked, seconds_remaining)."""
    until = _login_locked_until.get(username)
    if until and datetime.utcnow() < until:
        return True, int((until - datetime.utcnow()).total_seconds())
    if until:
        _login_locked_until.pop(username, None)
    return False, 0


def record_login_failure(username: str) -> None:
    window = timedelta(minutes=settings.login_lockout_minutes)
    now = datetime.utcnow()
    recent = [t for t in _login_failures.get(username, []) if now - t < window]
    recent.append(now)
    _login_failures[username] = recent
    if len(recent) >= settings.login_max_failures:
        _login_locked_until[username] = now + window
        _login_failures[username] = []


def clear_login_failures(username: str) -> None:
    _login_failures.pop(username, None)
    _login_locked_until.pop(username, None)


def create_access_token(user: User) -> str:
    payload = {
        "sub": user.username,
        "role": user.role.value,
        "exp": datetime.utcnow() + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from None


# ---------------------------------------------------------------------------
# Agent tokens (Phase 1.3). Short-lived JWTs an enrolled agent obtains by
# presenting its per-agent secret. Carry typ="agent" so they can never be used
# as an admin/user token and vice versa.
# ---------------------------------------------------------------------------
def create_agent_token(agent_id: str) -> str:
    payload = {
        "sub": agent_id,
        "typ": "agent",
        "exp": datetime.utcnow() + timedelta(minutes=settings.agent_jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_agent_token(token: str) -> str | None:
    """Return the agent_id for a valid agent token, or None (never raises).
    Used on the WebSocket path where we close rather than HTTP-error."""
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    if payload.get("typ") != "agent":
        return None
    return payload.get("sub")


# ---------------------------------------------------------------------------
# TOTP partial tokens (Phase 1 tail / D-009). When a user with TOTP enabled
# logs in, they get a short-lived "totp_pending" token instead of a full one.
# The client then presents the TOTP code + this token to /api/auth/totp/verify
# to receive the real access token.
# ---------------------------------------------------------------------------
def create_totp_pending_token(user: User) -> str:
    payload = {
        "sub": user.username,
        "typ": "totp_pending",
        "exp": datetime.utcnow() + timedelta(minutes=5),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_totp_pending_token(token: str) -> str | None:
    """Return the username from a valid totp_pending token, or None."""
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    if payload.get("typ") != "totp_pending":
        return None
    return payload.get("sub")


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    payload = decode_token(token)
    username = payload.get("sub")
    user = db.query(User).filter(User.username == username, User.active == True).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


def require_roles(*allowed: Role):
    """
    Dependency factory for RBAC. This is enforced server-side on every
    protected route -- a Manager-role JWT gets a 403 from FastAPI itself
    if it hits an ITStaff/SuperAdmin-only route, regardless of what the
    console UI does or doesn't show.
    """
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=403, detail=f"Role {user.role.value} not permitted")
        return user
    return dependency


require_admin = require_roles(Role.SUPERADMIN)
require_it = require_roles(Role.SUPERADMIN, Role.ITSTAFF)
require_read = require_roles(Role.SUPERADMIN, Role.ITSTAFF, Role.MANAGER, Role.VIEWER)
require_gallery = require_roles(Role.SUPERADMIN, Role.ITSTAFF, Role.MANAGER)

# ---------------------------------------------------------------------------
# Plan role model (Owner / Admin / Viewer) mapped onto the existing roles.
# See docs/DECISIONS.md D-004. These aliases are the names the plan uses;
# they intentionally point at the same enforcement as the originals so no
# behavior changes and nothing is deleted.
#   Owner  = SuperAdmin : everything (users, license, settings)
#   Admin  = ITStaff    : monitoring, remote control, blanking, rules, reports
#   Viewer = Viewer     : dashboards & logs only, no remote control
#   (Manager stays: a team-scoped viewer, see visible_employee_ids)
# ---------------------------------------------------------------------------
require_owner = require_admin                     # Owner-only (users/license/settings)
require_remote_control = require_it               # Admin+Owner (remote control, blanking)
require_manage_rules = require_it                 # Admin+Owner (alert rules, policies)


def visible_employee_ids(user: User, db: Session) -> list[str] | None:
    """
    None means "all employees" (IT/SuperAdmin/Viewer-with-no-restriction).
    A list means the caller is restricted to exactly those employee_ids
    -- this is how a Manager's JWT only ever sees their own team, even
    if they guess another employee_id and call the API directly.
    """
    if user.role in (Role.SUPERADMIN, Role.ITSTAFF):
        return None
    return user.managed_employee_ids or []
