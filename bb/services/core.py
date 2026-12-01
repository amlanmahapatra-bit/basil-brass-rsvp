"""Shared context for the service layer: DB session + email adapter + interpreter + settings."""
from __future__ import annotations
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from .. import state_machine as sm
from ..clock import utcnow
from ..models import AuditLog, EmailJob, Event, Guest
from ..config import Settings


class BusinessError(Exception):
    def __init__(self, message: str, code: str = "BUSINESS_RULE", status: int = 409):
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


@dataclass
class Core:
    session: Session
    adapter: object
    interpreter: object
    settings: Settings
    live_adapter: object | None = None

    # ---- email adapter selection ----------------------------------------------
    def adapter_for(self, ev: Event | None, live_flag: bool = False):
        """Live events (and live-flagged host notices) use the real provider; everything else stays simulated."""
        use_live = (ev.email_mode == "live") if ev is not None else live_flag
        if not use_live:
            return self.adapter
        if self.live_adapter is None:
            from ..mail import get_live_adapter
            self.live_adapter = get_live_adapter(self.settings)
        return self.live_adapter

    # ---- time ------------------------------------------------------------
    def eff_now(self, ev: Event, real_now: datetime | None = None) -> datetime:
        """Event-local 'now'. Equals real time except in mock-mode demos where the clock can be advanced."""
        return (real_now or utcnow()) + timedelta(seconds=ev.sim_offset_seconds or 0)

    # ---- audit -----------------------------------------------------------
    def audit(self, event_id, guest_id, actor: str, action: str, **detail) -> None:
        self.session.add(AuditLog(event_id=event_id, guest_id=guest_id, actor=actor, action=action, detail=detail))

    # ---- locking ---------------------------------------------------------
    def lock_event(self, event_id: int) -> Event:
        """Row-lock the event (PostgreSQL). On SQLite BEGIN IMMEDIATE already serialises writers."""
        ev = self.session.execute(select(Event).where(Event.id == event_id).with_for_update()).scalar_one_or_none()
        if ev is None:
            raise BusinessError("Event not found", "NOT_FOUND", 404)
        self.session.refresh(ev)
        return ev

    # ---- state machine ---------------------------------------------------
    def set_status(self, g: Guest, new: str, reason: str, actor: str = "SYSTEM") -> bool:
        old = g.status
        if old == new:
            return False
        sm.check(old, new)
        g.status = new
        g.status_reason = reason[:500]
        self.audit(g.event_id, g.id, actor, "STATE_TRANSITION", frm=old, to=new, reason=reason)
        return True

    # ---- jobs ------------------------------------------------------------
    def enqueue(self, kind: str, event_id: int | None, guest_id: int | None, key: str, run_at: datetime,
                payload: dict | None = None) -> EmailJob | None:
        existing = self.session.execute(select(EmailJob).where(EmailJob.idempotency_key == key)).scalar_one_or_none()
        if existing is not None:
            return None
        job = EmailJob(event_id=event_id, guest_id=guest_id, kind=kind, idempotency_key=key,
                       next_attempt_at=run_at, payload=payload or {}, max_attempts=self.settings.job_max_attempts)
        self.session.add(job)
        self.session.flush()
        return job

    def cancel_guest_jobs(self, guest_id: int, kinds: tuple[str, ...], why: str) -> int:
        jobs = self.session.execute(select(EmailJob).where(
            EmailJob.guest_id == guest_id, EmailJob.kind.in_(kinds),
            EmailJob.status.in_(("PENDING", "IN_PROGRESS")))).scalars().all()
        for j in jobs:
            j.status = "CANCELLED"
            j.last_error = why
            j.completed_at = utcnow()
        return len(jobs)


def message_id_for(key: str, domain: str) -> str:
    h = hashlib.sha256(key.encode()).hexdigest()[:32]
    return f"<{h}@{domain}>"
