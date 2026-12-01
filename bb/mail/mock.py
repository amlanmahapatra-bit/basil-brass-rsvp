"""Mock adapter: nothing leaves the process. Messages are recorded with status SIMULATED, never SENT."""
from __future__ import annotations
import threading
from .base import EmailAdapter, OutboundEmail, SendResult, TransientEmailError, PermanentEmailError


class MockAdapter(EmailAdapter):
    name = "mock"
    simulated = True

    def __init__(self):
        self._lock = threading.Lock()
        self.outage = False                 # test hook: simulate provider outage
        self.reject: set[str] = set()       # test hook: permanently rejected recipients
        self.deliveries: list[OutboundEmail] = []

    def send(self, msg: OutboundEmail) -> SendResult:
        with self._lock:
            if self.outage:
                raise TransientEmailError("mock provider outage")
            if msg.to.lower() in self.reject:
                raise PermanentEmailError(f"mock provider rejected recipient {msg.to}")
            self.deliveries.append(msg)
        return SendResult(provider="mock", simulated=True, provider_message_id=msg.message_id)
