"""Relational schema. See docs/DATABASE_SCHEMA.md for the entity-relationship description."""
from __future__ import annotations
from datetime import datetime
from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from .clock import utcnow


class Base(DeclarativeBase):
    pass


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_code: Mapped[str] = mapped_column(String(40), unique=True, index=True)   # e.g. EV-01
    name: Mapped[str] = mapped_column(String(200))
    venue_capacity: Mapped[int] = mapped_column(Integer)
    host_email: Mapped[str] = mapped_column(String(320))
    reminder_gap_minutes: Mapped[int] = mapped_column(Integer)
    rsvp_window_minutes: Mapped[int] = mapped_column(Integer)
    # DRAFT (validated, nothing sent) -> ACTIVE (invitations queued) -> COMPLETED (window closed, report queued)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closes_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Demo-only clock skew; only ever non-zero when the mock email provider is active.
    sim_offset_seconds: Mapped[int] = mapped_column(Integer, default=0)
    source_filename: Mapped[str] = mapped_column(String(300), default="")
    email_mode: Mapped[str] = mapped_column(String(20), default="mock")   # provider at creation time
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    guests: Mapped[list["Guest"]] = relationship(back_populates="event", cascade="all, delete-orphan",
                                                 order_by="Guest.row_order")


class Guest(Base):
    __tablename__ = "guests"
    __table_args__ = (UniqueConstraint("event_id", "guest_code", name="uq_guest_event_code"),
                      Index("ix_guest_event_email", "event_id", "email"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    guest_code: Mapped[str] = mapped_column(String(40))          # G001
    row_order: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))               # stored lower-cased
    is_vip: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="INVITED", index=True)
    status_reason: Mapped[str] = mapped_column(Text, default="")
    plus_ones: Mapped[int] = mapped_column(Integer, default=0)
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0)
    clarification_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    # Ordering reference for seat allocation: timestamp of the reply that first committed the guest to attend.
    first_attend_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_attend_seq: Mapped[int] = mapped_column(Integer, default=0)   # tie-break (inbound message row id)
    last_reply_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_reply_excerpt: Mapped[str] = mapped_column(Text, default="")
    last_email_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_email_kind: Mapped[str] = mapped_column(String(30), default="")
    initial_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_reminder_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    waitlist_reason: Mapped[str] = mapped_column(Text, default="")

    event: Mapped[Event] = relationship(back_populates="guests")
    dietary: Mapped[list["DietaryRequirement"]] = relationship(cascade="all, delete-orphan")

    @property
    def party_size(self) -> int:
        return 1 + (self.plus_ones or 0)


class DietaryRequirement(Base):
    __tablename__ = "dietary_requirements"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(80))       # normalised, e.g. "Vegetarian"
    persons: Mapped[int | None] = mapped_column(Integer, nullable=True)   # people in the party with it; NULL = whole party
    raw_text: Mapped[str] = mapped_column(Text, default="")
    response_id: Mapped[int | None] = mapped_column(ForeignKey("rsvp_responses.id"), nullable=True)


class EmailMessage(Base):
    """Every inbound and outbound message. Outbound rows are unique per idempotency key."""
    __tablename__ = "email_messages"
    __table_args__ = (UniqueConstraint("direction", "message_id", name="uq_email_direction_msgid"),
                      Index("ix_email_event", "event_id", "created_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=True)
    guest_id: Mapped[int | None] = mapped_column(ForeignKey("guests.id", ondelete="SET NULL"), nullable=True)
    direction: Mapped[str] = mapped_column(String(3))          # OUT | IN
    kind: Mapped[str] = mapped_column(String(30))
    # OUT: SENT | SIMULATED | FAILED     IN: RECEIVED | UNMATCHED | LATE | IGNORED
    status: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(20), default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    from_addr: Mapped[str] = mapped_column(String(320), default="")
    to_addr: Mapped[str] = mapped_column(String(320), default="")
    message_id: Mapped[str] = mapped_column(String(400))
    in_reply_to: Mapped[str] = mapped_column(String(400), default="")
    references: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)
    match_method: Mapped[str] = mapped_column(String(40), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    original_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)   # reply's own timestamp
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EmailJob(Base):
    """Durable outbox. A tick claims PENDING jobs with a lease, so crashes/duplicate workers are safe."""
    __tablename__ = "email_jobs"
    __table_args__ = (Index("ix_job_due", "status", "next_attempt_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=True, index=True)
    guest_id: Mapped[int | None] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    # PENDING | IN_PROGRESS | SENT | SKIPPED | CANCELLED | DEAD
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RsvpResponse(Base):
    """Original reply + what the interpreter extracted + what the business rules did with it."""
    __tablename__ = "rsvp_responses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"), index=True)
    email_message_id: Mapped[int] = mapped_column(ForeignKey("email_messages.id"), unique=True)
    received_at: Mapped[datetime] = mapped_column(DateTime)
    interpreter: Mapped[str] = mapped_column(String(60), default="")
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    decision: Mapped[str] = mapped_column(String(20), default="")     # ATTEND | DECLINE | AMBIGUOUS
    outcome: Mapped[str] = mapped_column(Text, default="")            # human-readable effect
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WaitlistRecord(Base):
    __tablename__ = "waitlist_records"
    __table_args__ = (UniqueConstraint("event_id", "guest_id", name="uq_waitlist_guest"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"))
    party_size: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class VipEscalation(Base):
    __tablename__ = "vip_escalations"
    __table_args__ = (UniqueConstraint("event_id", "guest_id", name="uq_escalation_guest"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EventReport(Base):
    __tablename__ = "event_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    text: Mapped[str] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_event", "event_id", "id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=True)
    guest_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(20))            # SYSTEM | AI | HOST | GUEST
    action: Mapped[str] = mapped_column(String(50))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UploadAttempt(Base):
    """Rejected uploads (kept for audit; nothing is sent to guests for these)."""
    __tablename__ = "upload_attempts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(300), default="")
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class KeyValue(Base):
    """Tiny shared state (e.g. when the scheduler last ran) so serverless instances can throttle each other."""
    __tablename__ = "kv"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
