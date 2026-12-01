from __future__ import annotations
from .base import EmailAdapter
from .mock import MockAdapter

_mock_singleton: MockAdapter | None = None


def build_adapter(settings) -> EmailAdapter:
    """Real sending needs BOTH EMAIL_PROVIDER=smtp and LIVE_EMAIL_ENABLED=true (deliberate activation)."""
    global _mock_singleton
    if settings.email_provider == "smtp":
        if not settings.live_email_enabled:
            raise RuntimeError("EMAIL_PROVIDER=smtp but LIVE_EMAIL_ENABLED is not true; refusing to send real email.")
        from .smtp import SmtpAdapter
        return SmtpAdapter(settings)
    if _mock_singleton is None:
        _mock_singleton = MockAdapter()
    return _mock_singleton
