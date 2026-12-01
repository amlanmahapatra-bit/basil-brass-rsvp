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
    email_provider: str            # default mode for new events: "mock" | "smtp" | "gmail"
    live_provider_opt: str         # LIVE_PROVIDER: real provider offered as a per-event opt-in
    live_access_code: str          # optional code required to tick "send real emails"
    live_daily_cap: int
    live_max_guests: int
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str
    gmail_sender: str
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
    def live_provider(self) -> str:
        """Which real provider is configured ('gmail' | 'smtp' | '')."""
        if self.live_provider_opt in ("gmail", "smtp"):
            return self.live_provider_opt
        return self.email_provider if self.email_provider in ("gmail", "smtp") else ""

    @property
    def default_live(self) -> bool:
        return self.email_provider in ("gmail", "smtp")

    @property
    def gmail_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_refresh_token and self.gmail_sender)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_username and self.smtp_password and self.smtp_from)

    @property
    def live_available(self) -> bool:
        """Real sending needs a provider, complete credentials AND the deliberate LIVE_EMAIL_ENABLED switch."""
        ok = self.gmail_configured if self.live_provider == "gmail" else self.smtp_configured if self.live_provider == "smtp" else False
        return bool(self.live_email_enabled and ok)

    @property
    def is_mock(self) -> bool:
        return not self.default_live

    @property
    def live_sending(self) -> bool:
        return self.live_available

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
            live_provider_opt=os.environ.get("LIVE_PROVIDER", "").strip().lower(),
            live_access_code=os.environ.get("LIVE_ACCESS_CODE", "").strip(),
            live_daily_cap=_int("LIVE_DAILY_SEND_CAP", 150),
            live_max_guests=_int("LIVE_MAX_GUESTS_PER_EVENT", 30),
            google_client_id=os.environ.get("GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", "").strip(),
            google_refresh_token=os.environ.get("GOOGLE_REFRESH_TOKEN", "").strip(),
            gmail_sender=os.environ.get("GMAIL_SENDER", "").strip(),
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
