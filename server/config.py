import os

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql+psycopg2://monitoring:monitoring@127.0.0.1:5432/monitoring"
    )
    redis_url: str = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-secret-change-me")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))

    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "monitoring@example.com")

    storage_root: str = os.getenv("STORAGE_ROOT", "./storage")

    # ---------- AI / LLM Configuration ----------
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")  # "ollama" | "groq"
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.1-70b-versatile")

    # ---------- Daily Report Scheduler ----------
    daily_report_hour: int = int(os.getenv("DAILY_REPORT_HOUR", "18"))  # 6 PM server-local
    daily_report_minute: int = int(os.getenv("DAILY_REPORT_MINUTE", "0"))

    class Config:
        env_file = ".env"


settings = Settings()
