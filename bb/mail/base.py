from __future__ import annotations
from dataclasses import dataclass, field


class TransientEmailError(Exception):
    """Temporary failure (network, 4xx SMTP, provider outage): the job is retried with backoff."""


class PermanentEmailError(Exception):
    """Permanent failure (invalid recipient, 5xx rejection): the job is marked dead and surfaced."""


@dataclass
class OutboundEmail:
    to: str
    subject: str
    body: str
    message_id: str
    in_reply_to: str = ""
    references: str = ""
    from_addr: str = ""


@dataclass
class SendResult:
    provider: str
    simulated: bool
    provider_message_id: str = ""


@dataclass
class InboundEmail:
    message_id: str
    from_addr: str
    subject: str
    body: str
    to_addr: str = ""
    in_reply_to: str = ""
    references: str = ""
    date: object = None        # datetime (naive UTC) or None
    headers: dict = field(default_factory=dict)


class EmailAdapter:
    name = "base"
    simulated = True

    def send(self, msg: OutboundEmail) -> SendResult:  # pragma: no cover - interface
        raise NotImplementedError

    def fetch_inbound(self, codes: list[str] | None = None, known: set | None = None) -> list[InboundEmail]:
        """Fetch unread replies ONLY for mail whose subject contains one of the given [EVENT-ID] codes."""
        return []
