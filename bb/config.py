"""Runtime configuration. Everything comes from environment variables; nothing is hard-coded."""
from __future__ import annotations
import os
from dataclasses import dataclass


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    email_provider: str            # "mock" | "smtp"
    live_email_enabled: bool       # second, deliberate switch required for real sending
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    smtp_from: str
    smtp_use_ssl: bool
    smtp_starttls: bool
    email_test_recipient: str
    imap_host: str
    imap_port: int
    imap_username: str
    imap_password: str
    imap_folder: str
    inbound_webhook_secret: str
    llm_provider: str              # "rules" | "anthropic"
    anthropic_api_key: str
    anthropic_model: str
    llm_confidence_threshold: float
    auth_mode: str                 # "none" | "token"
    app_access_token: str
    cron_secret: str
    max_upload_bytes: int
    max_guests: int
    notify_host_on_validation_failure: bool
    auto_create_schema: bool
    job_max_attempts: int
    worker_poll_seconds: int
    lazy_tick: bool
    allow_simulation: bool

    @property
    def is_mock(self) -> bool:
        return self.email_provider == "mock"

    @property
    def live_sending(self) -> bool:
        return self.email_provider == "smtp" and self.live_email_enabled

    @staticmethod
    def from_env() -> "Settings":
        db = os.environ.get("DATABASE_URL", "").strip()
        if not db:
            # Serverless (Vercel) has a read-only FS except /tmp. This fallback is EPHEMERAL.
            db = "sqlite:////tmp/basilbrass.db" if os.environ.get("VERCEL") else "sqlite:///./basilbrass.db"
        if db.startswith("postgres://"):
            db = "postgresql+psycopg://" + db[len("postgres://"):]
        elif db.startswith("postgresql://"):
            db = "postgresql+psycopg://" + db[len("postgresql://"):]
        return Settings(
            database_url=db,
            email_provider=os.environ.get("EMAIL_PROVIDER", "mock").strip().lower(),
            live_email_enabled=_bool("LIVE_EMAIL_ENABLED", False),
            smtp_host=os.environ.get("SMTP_HOST", ""),
            smtp_port=_int("SMTP_PORT", 587),
            smtp_username=os.environ.get("SMTP_USERNAME", ""),
            smtp_password=os.environ.get("SMTP_PASSWORD", ""),
            smtp_from=os.environ.get("SMTP_FROM", ""),
            smtp_use_ssl=_bool("SMTP_USE_SSL", False),
            smtp_starttls=_bool("SMTP_STARTTLS", True),
            email_test_recipient=os.environ.get("EMAIL_TEST_RECIPIENT", "").strip(),
            imap_host=os.environ.get("IMAP_HOST", ""),
            imap_port=_int("IMAP_PORT", 993),
            imap_username=os.environ.get("IMAP_USERNAME", ""),
            imap_password=os.environ.get("IMAP_PASSWORD", ""),
            imap_folder=os.environ.get("IMAP_FOLDER", "INBOX"),
            inbound_webhook_secret=os.environ.get("INBOUND_WEBHOOK_SECRET", ""),
            llm_provider=os.environ.get("LLM_PROVIDER", "").strip().lower()
            or ("anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "rules"),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            anthropic_model=os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"),
            llm_confidence_threshold=float(os.environ.get("LLM_CONFIDENCE_THRESHOLD", "0.7")),
            auth_mode=os.environ.get("AUTH_MODE", "none").strip().lower(),
            app_access_token=os.environ.get("APP_ACCESS_TOKEN", ""),
            cron_secret=os.environ.get("CRON_SECRET", ""),
            max_upload_bytes=_int("MAX_UPLOAD_BYTES", 2 * 1024 * 1024),
            max_guests=_int("MAX_GUESTS", 1000),
            notify_host_on_validation_failure=_bool("NOTIFY_HOST_ON_VALIDATION_FAILURE", True),
            auto_create_schema=_bool("AUTO_CREATE_SCHEMA", True),
            job_max_attempts=_int("JOB_MAX_ATTEMPTS", 5),
            worker_poll_seconds=_int("WORKER_POLL_SECONDS", 10),
            lazy_tick=_bool("LAZY_TICK", True),
            allow_simulation=_bool("ALLOW_SIMULATION", True),
        )


def get_settings() -> Settings:
    return Settings.from_env()
