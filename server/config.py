"""Server configuration (Phase 1.1).

All settings come from environment variables / ``.env`` via pydantic-settings.
No IPs, ports, or secrets are hardcoded as usable production defaults: the
dev defaults below are clearly non-production and the server refuses to start
in production with the placeholder JWT secret (see ``validate_production``).
"""
import os

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-secret-change-me"  # noqa: S105 - placeholder, rejected in prod


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---------- Environment ----------
    # "dev" | "prod". Controls fail-fast checks and insecure dev conveniences.
    cm_env: str = os.getenv("CM_ENV", "dev")

    # ---------- Database ----------
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg2://monitoring:monitoring@127.0.0.1:5432/monitoring",
    )
    redis_url: str = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")

    # ---------- Auth / JWT ----------
    jwt_secret: str = os.getenv("JWT_SECRET", DEFAULT_JWT_SECRET)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))
    # Agent tokens are short-lived and refreshed automatically (Phase 1.3).
    agent_jwt_expire_minutes: int = int(os.getenv("AGENT_JWT_EXPIRE_MINUTES", "15"))

    # Login lockout (Phase 1.6): N failures within the window locks the
    # account for `login_lockout_minutes`.
    login_max_failures: int = int(os.getenv("LOGIN_MAX_FAILURES", "5"))
    login_lockout_minutes: int = int(os.getenv("LOGIN_LOCKOUT_MINUTES", "15"))

    # Rate limiting (Phase 1.6 / slowapi)
    rate_limit_enabled: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"
    rate_limit_default: str = os.getenv("RATE_LIMIT_DEFAULT", "300/minute")
    rate_limit_login: str = os.getenv("RATE_LIMIT_LOGIN", "20/minute")
    rate_limit_sensitive: str = os.getenv("RATE_LIMIT_SENSITIVE", "30/minute")

    # ---------- HTTP hardening (Phase 1.6) ----------
    # Comma-separated allowed CORS origins. Empty = same-origin only (no CORS).
    cors_origins: str = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    # Max request body size in bytes (default 25 MB, enough for screenshots).
    max_request_bytes: int = int(os.getenv("MAX_REQUEST_BYTES", str(25 * 1024 * 1024)))
    # Send HSTS header (only meaningful once TLS is in front; off in dev).
    enable_hsts: bool = os.getenv("ENABLE_HSTS", "false").lower() == "true"

    # ---------- Legacy unauthenticated API gate (Phase 1.4 / R-01) ----------
    # The /public/* routes serve the legacy inline HTML console with NO auth.
    # OFF by default (secure). Turn on only to use that demo console.
    allow_public_api: bool = os.getenv("ALLOW_PUBLIC_API", "false").lower() == "true"

    # ---------- Screenshot / evidence storage ----------
    storage_root: str = os.getenv("STORAGE_ROOT", "./storage")

    # ---------- Email alerts (SMTP) ----------
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "monitoring@example.com")

    # ---------- AI / LLM ----------
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")  # "ollama" | "groq"
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.1-70b-versatile")

    # ---------- Daily report scheduler ----------
    daily_report_hour: int = int(os.getenv("DAILY_REPORT_HOUR", "18"))
    daily_report_minute: int = int(os.getenv("DAILY_REPORT_MINUTE", "0"))

    @property
    def is_dev(self) -> bool:
        return self.cm_env.lower() != "prod"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @field_validator("cm_env")
    @classmethod
    def _normalize_env(cls, v: str) -> str:
        return (v or "dev").strip().lower()

    def validate_production(self) -> None:
        """Fail fast on insecure production config. Called once at startup."""
        if self.is_dev:
            return
        problems = []
        if self.jwt_secret == DEFAULT_JWT_SECRET or len(self.jwt_secret) < 32:
            problems.append(
                "JWT_SECRET is the placeholder or too short (<32 chars). "
                "Generate one: python -c \"import secrets;print(secrets.token_urlsafe(48))\""
            )
        if problems:
            raise RuntimeError(
                "Refusing to start in production (CM_ENV=prod) with insecure config:\n  - "
                + "\n  - ".join(problems)
            )


settings = Settings()
