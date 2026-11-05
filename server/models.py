"""
Full schema, running on real PostgreSQL (tested against a local
instance in dev -- see README for connection setup).
"""

import enum
from datetime import datetime

from config import settings
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import declarative_base, sessionmaker

db_url = settings.database_url
if "postgresql" in db_url:
    try:
        import socket
        s = socket.socket()
        s.settimeout(1.0)
        s.connect(("127.0.0.1", 5432))
        s.close()
    except Exception:
        print("[DB] PostgreSQL not running on 127.0.0.1:5432. Falling back to SQLite: sqlite:///./monitoring.db")
        db_url = "sqlite:///./monitoring.db"

engine_args = {}
if db_url.startswith("sqlite"):
    engine_args["connect_args"] = {"check_same_thread": False}
else:
    engine_args["pool_pre_ping"] = True

engine = create_engine(db_url, **engine_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class Role(str, enum.Enum):
    SUPERADMIN = "SuperAdmin"
    ITSTAFF = "ITStaff"
    MANAGER = "Manager"
    VIEWER = "Viewer"


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False, index=True)
    password_hash = Column(String, nullable=False)
    role = Column(SAEnum(Role, native_enum=False, length=20), nullable=False)
    display_name = Column(String, nullable=False)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # TOTP 2FA (Phase 1 tail / D-009). NULL = not set up.
    # When set, login returns a partial token requiring TOTP verification.
    totp_secret = Column(String, nullable=True)

    # For Manager/Viewer roles: which employees they're allowed to see.
    # Empty list for IT/SuperAdmin means "all" (enforced in RBAC layer).
    managed_employee_ids = Column(JSON, default=list)


class Employee(Base):
    __tablename__ = "employees"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, unique=True, nullable=False, index=True)
    display_name = Column(String, nullable=False)
    hostname = Column(String)
    ip_address = Column(String)  # captured from the actual connection, not self-reported
    active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_seen_at = Column(DateTime, nullable=True)


class ConsentLog(Base):
    __tablename__ = "consent_log"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    hostname = Column(String, nullable=False)
    policy_version = Column(String, nullable=False)
    accepted_at = Column(DateTime, nullable=False)


class Screenshot(Base):
    __tablename__ = "screenshots"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    captured_at = Column(DateTime, nullable=False)
    stored_path = Column(String, nullable=False)
    uploaded_at = Column(DateTime, nullable=False)


class ActivityEvent(Base):
    """
    Feeds the Activity Monitor: browser history, USB connect/disconnect,
    file operations, flagged app launches. Deliberately separate from
    Screenshot -- this is structured, searchable data (a URL, a file
    path, a device name), which is a different sensitivity tier than a
    screenshot someone has to look at to read -- see require_it gating
    on the /activity read endpoint in main.py.
    """
    __tablename__ = "activity_events"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    event_type = Column(String, nullable=False, index=True)  # BROWSER | USB | FILE | APP | TELEMETRY
    severity = Column(String, nullable=False, default="info")  # info | warn | critical
    summary = Column(String, nullable=False)  # short human-readable line for the Details column
    detail = Column(JSON, default=dict)  # structured extra fields (url, device, path, etc.)
    occurred_at = Column(DateTime, nullable=False)  # when the agent observed it
    logged_at = Column(DateTime, default=datetime.utcnow)  # when the backend received it


class AlertRule(Base):
    __tablename__ = "alert_rules"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    rule_type = Column(String, nullable=False)  # idle_minutes | after_hours | blacklisted_app
    # e.g. {"minutes": 30} / {"start": "18:00", "end": "08:00"} / {"app_name": "steam.exe"}
    params = Column(JSON, nullable=False)
    notify_via = Column(String, nullable=False, default="webhook")  # webhook | smtp
    notify_target = Column(String, nullable=False)  # webhook URL or email address
    enabled = Column(Boolean, default=True)
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class AlertEvent(Base):
    """A fired alert -- what the Manager UI reads to show plain-language cards."""
    __tablename__ = "alert_events"
    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey("alert_rules.id"))
    employee_id = Column(String, nullable=False, index=True)
    message = Column(String, nullable=False)  # plain-language, e.g. "Ahmed idle 30 min"
    fired_at = Column(DateTime, default=datetime.utcnow)
    acknowledged = Column(Boolean, default=False)


class AuditLog(Base):
    """
    Every view of employee data, and every remote session action, lands
    here automatically. This is a feature (accountability trail), not
    just a compliance checkbox -- see log_audit() in audit.py.
    """
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    actor_username = Column(String, nullable=False, index=True)
    actor_role = Column(String, nullable=False)
    action = Column(String, nullable=False)  # e.g. "view_screenshots", "remote_session_start"
    target_employee_id = Column(String, index=True)
    detail = Column(JSON, default=dict)
    ip = Column(String, nullable=True)  # source IP of the actor (Phase 1.3/1.5)
    at = Column(DateTime, default=datetime.utcnow)


class RemoteSession(Base):
    __tablename__ = "remote_sessions"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    started_by = Column(String, nullable=False)
    started_at = Column(DateTime, default=datetime.utcnow)
    ended_at = Column(DateTime, nullable=True)
    blank_screen_seconds = Column(Integer, default=0)  # cumulative time blanked


# ============================================================
# Productivity Tracking Models (Feature 1, 2, 3)
# ============================================================

class IdleTimePeriod(Base):
    """Persists each idle->active cycle. An open record (ended_at IS NULL)
    means the employee is currently in idle state."""
    __tablename__ = "idle_time_periods"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    started_at = Column(DateTime, nullable=False)  # when idle state began
    ended_at = Column(DateTime, nullable=True)      # when user returned to active (null = still idle)
    duration_seconds = Column(Float, nullable=True)  # computed on end
    logged_at = Column(DateTime, default=datetime.utcnow)


class AppCategory(Base):
    """Keyword-to-category mapping for window title classification.
    The keyword is matched case-insensitively as a substring of the
    window title. First match wins (ordered by specificity -- longer
    keywords should be checked first)."""
    __tablename__ = "app_categories"
    id = Column(Integer, primary_key=True)
    keyword = Column(String, nullable=False, unique=True, index=True)
    category = Column(String, nullable=False)  # Productive | Unproductive | Neutral | Communication
    created_at = Column(DateTime, default=datetime.utcnow)


class AppUsageLog(Base):
    """Each 60-second window title snapshot from the agent, categorized
    at insert time against the AppCategory table."""
    __tablename__ = "app_usage_logs"
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    window_title = Column(String, nullable=False)
    category = Column(String, nullable=False, default="Uncategorized")
    captured_at = Column(DateTime, nullable=False)
    logged_at = Column(DateTime, default=datetime.utcnow)


class DailyReport(Base):
    """AI-generated end-of-day productivity summary. One per employee
    per calendar day; the unique constraint prevents duplicates."""
    __tablename__ = "daily_reports"
    __table_args__ = (
        UniqueConstraint("employee_id", "report_date", name="uq_daily_report_employee_date"),
    )
    id = Column(Integer, primary_key=True)
    employee_id = Column(String, nullable=False, index=True)
    report_date = Column(Date, nullable=False, index=True)
    total_active_minutes = Column(Float, default=0.0)
    total_idle_minutes = Column(Float, default=0.0)
    productive_minutes = Column(Float, default=0.0)
    unproductive_minutes = Column(Float, default=0.0)
    neutral_minutes = Column(Float, default=0.0)
    communication_minutes = Column(Float, default=0.0)
    top_apps = Column(JSON, default=list)  # [{"app": "VS Code", "minutes": 120, "category": "Productive"}, ...]
    ai_summary = Column(Text, nullable=False)  # 2-3 sentence LLM-generated summary
    productivity_score = Column(Integer, default=0)  # 0-100 score from LLM
    generated_at = Column(DateTime, default=datetime.utcnow)


class EnrollmentToken(Base):
    """A one-time (or limited-use) token an admin issues so an agent can
    enroll (Phase 1.3). The token value is stored as-is because it is only
    ever valid before enrollment and is short-lived; it is never a standing
    credential (that is the per-agent secret below)."""
    __tablename__ = "enrollment_tokens"
    id = Column(Integer, primary_key=True)
    token = Column(String, unique=True, nullable=False, index=True)
    max_uses = Column(Integer, nullable=False, default=1)
    uses = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, default=False)
    created_by = Column(String)  # username of the issuing admin
    created_at = Column(DateTime, default=datetime.utcnow)

    def is_usable(self, now: datetime | None = None) -> bool:
        now = now or datetime.utcnow()
        return (
            not self.revoked
            and self.uses < self.max_uses
            and now < self.expires_at
        )


class Agent(Base):
    """An enrolled endpoint agent identity (Phase 1.3). Distinct from Employee
    (the person): one machine = one Agent, authenticated by a per-agent secret
    whose hash is stored here. The agent exchanges the secret for short-lived
    JWTs; revoking sets ``revoked`` so new tokens and connections are refused."""
    __tablename__ = "agents"
    id = Column(Integer, primary_key=True)
    agent_id = Column(String, unique=True, nullable=False, index=True)
    secret_hash = Column(String, nullable=False)  # argon2 hash of the agent secret
    employee_id = Column(String, index=True)      # links to the person/hostname identity
    hostname = Column(String)
    machine_guid = Column(String, index=True)
    os_version = Column(String)
    agent_version = Column(String)
    enrolled_at = Column(DateTime, default=datetime.utcnow)
    last_token_at = Column(DateTime, nullable=True)
    revoked = Column(Boolean, default=False, index=True)


class AppSetting(Base):
    """Simple key/value store for admin-editable settings (org name, branding,
    and later consent/notice text — Phase 1.7 / 8.3). Kept generic so new
    settings don't need schema changes."""
    __tablename__ = "app_settings"
    key = Column(String, primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


def get_setting(db, key: str, default: str | None = None) -> str | None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else default


def set_setting(db, key: str, value: str) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.commit()


# ============================================================
# DB Initialization
# ============================================================

_DEFAULT_CATEGORIES = [
    # Productive
    ("VS Code", "Productive"), ("Visual Studio", "Productive"), ("PyCharm", "Productive"),
    ("IntelliJ", "Productive"), ("Sublime Text", "Productive"), ("Notepad++", "Productive"),
    ("Android Studio", "Productive"), ("Eclipse", "Productive"), ("Xcode", "Productive"),
    ("Terminal", "Productive"), ("PowerShell", "Productive"), ("Command Prompt", "Productive"),
    ("cmd.exe", "Productive"), ("Git Bash", "Productive"),
    ("Word", "Productive"), ("Excel", "Productive"), ("PowerPoint", "Productive"),
    ("Outlook", "Productive"), ("OneNote", "Productive"), ("Notion", "Productive"),
    ("Jira", "Productive"), ("Confluence", "Productive"), ("GitHub", "Productive"),
    ("GitLab", "Productive"), ("Bitbucket", "Productive"), ("Postman", "Productive"),
    ("pgAdmin", "Productive"), ("DBeaver", "Productive"), ("SQL Server", "Productive"),
    ("Figma", "Productive"), ("Adobe Photoshop", "Productive"), ("Adobe Illustrator", "Productive"),
    # Communication
    ("Microsoft Teams", "Communication"), ("Slack", "Communication"), ("Zoom", "Communication"),
    ("Google Meet", "Communication"), ("Skype", "Communication"), ("Discord", "Communication"),
    ("WhatsApp", "Communication"), ("Telegram", "Communication"),
    # Unproductive
    ("YouTube", "Unproductive"), ("Netflix", "Unproductive"), ("Reddit", "Unproductive"),
    ("Twitter", "Unproductive"), ("Facebook", "Unproductive"), ("Instagram", "Unproductive"),
    ("TikTok", "Unproductive"), ("Twitch", "Unproductive"), ("Steam", "Unproductive"),
    ("Epic Games", "Unproductive"), ("Spotify", "Unproductive"),
    # Neutral
    ("Chrome", "Neutral"), ("Firefox", "Neutral"), ("Edge", "Neutral"),
    ("Safari", "Neutral"), ("File Explorer", "Neutral"), ("Settings", "Neutral"),
    ("Calculator", "Neutral"), ("Snipping Tool", "Neutral"),
]


def init_db():
    Base.metadata.create_all(bind=engine)
    # Seed default app categories on first run
    db = SessionLocal()
    try:
        existing_count = db.query(AppCategory).count()
        if existing_count == 0:
            for keyword, category in _DEFAULT_CATEGORIES:
                db.add(AppCategory(keyword=keyword, category=category))
            db.commit()
            print(f"[DB] Seeded {len(_DEFAULT_CATEGORIES)} default app categories")
    except Exception as e:
        db.rollback()
        print(f"[DB] Category seeding skipped: {e}")
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
