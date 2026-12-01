from __future__ import annotations
from .base import EmailAdapter
from .mock import MockAdapter

_mock_singleton: MockAdapter | None = None


def build_mock_adapter() -> MockAdapter:
    global _mock_singleton
    if _mock_singleton is None:
        _mock_singleton = MockAdapter()
    return _mock_singleton


_live_cache: dict = {}


def get_live_adapter(settings) -> EmailAdapter:
    """Cached so the OAuth access token is reused between requests/cycles."""
    key = (settings.live_provider, settings.google_client_id, settings.google_refresh_token, settings.smtp_host, settings.smtp_username)
    if key not in _live_cache:
        _live_cache.clear()
        _live_cache[key] = build_live_adapter(settings)
    return _live_cache[key]


def build_live_adapter(settings) -> EmailAdapter:
    """Real sending needs a provider, full credentials AND LIVE_EMAIL_ENABLED=true (deliberate activation)."""
    if not settings.live_email_enabled:
        raise RuntimeError("Real email is not activated: set LIVE_EMAIL_ENABLED=true.")
    if settings.live_provider == "gmail":
        from .gmail_api import GmailApiAdapter
        return GmailApiAdapter(settings)
    if settings.live_provider == "smtp":
        from .smtp import SmtpAdapter
        return SmtpAdapter(settings)
    raise RuntimeError("No real email provider configured (LIVE_PROVIDER=gmail|smtp).")


def build_adapter(settings) -> EmailAdapter:
    """Default adapter for new events: mock unless EMAIL_PROVIDER is gmail/smtp."""
    return build_mock_adapter()
