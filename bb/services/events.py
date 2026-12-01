from __future__ import annotations
from datetime import datetime, timedelta
from sqlalchemy import select, func, delete
from ..excel_validation import ValidationResult
from ..models import Event, Guest, UploadAttempt
from .core import Core, BusinessError
from ..clock import utcnow


def get_event_by_code(core: Core, code: str) -> Event | None:
    return core.session.execute(select(Event).where(func.lower(Event.event_code) == code.lower())).scalar_one_or_none()


def record_upload(core: Core, filename: str, res: ValidationResult) -> None:
    core.session.add(UploadAttempt(filename=filename[:300], ok=res.ok, errors=[e.to_dict() for e in res.errors]))
    core.audit(None, None, "HOST", "UPLOAD_VALIDATED" if res.ok else "UPLOAD_REJECTED",
               filename=filename, errors=len(res.errors), warnings=len(res.warnings))


def create_event(core: Core, res: ValidationResult, filename: str, live: bool = False) -> Event:
    ev, _ = create_or_replace_event(core, res, filename, live)
    return ev


def create_or_replace_event(core: Core, res: ValidationResult, filename: str, live: bool = False) -> tuple[Event, bool]:
    if not res.ok or res.event is None:
        raise BusinessError("Workbook failed validation", "VALIDATION_FAILED", 422)
    if live:
        if not core.settings.live_available:
            raise BusinessError("Real email is not available on this deployment (provider credentials / LIVE_EMAIL_ENABLED missing).",
                                "LIVE_UNAVAILABLE", 409)
        if len(res.guests) > core.settings.live_max_guests:
            raise BusinessError(f"Real-email events are limited to {core.settings.live_max_guests} guests "
                                f"(this file has {len(res.guests)}).", "LIVE_GUEST_CAP", 422)
    pe = res.event
    existing = get_event_by_code(core, pe.event_code)
    replaced = False
    if existing is not None:
        # Re-uploading an event ID replaces the old event (so test runs can be repeated). The one exception: an
        # ACTIVE event that really sent live email is never overwritten - its guests have been contacted.
        if existing.email_mode == "live" and existing.status == "ACTIVE":
            raise BusinessError(f"Event '{pe.event_code}' is running with live email and cannot be replaced. "
                                "Use a different event ID.", "DUPLICATE_EVENT", 409)
        old = (existing.id, existing.status, existing.name)
        core.session.execute(delete(Event).where(Event.id == existing.id))   # DB-level ON DELETE CASCADE
        core.session.flush()
        core.session.expire_all()
        core.audit(None, None, "HOST", "EVENT_REPLACED", event_code=pe.event_code, old_event_id=old[0],
                   old_status=old[1], old_name=old[2], filename=filename)
        replaced = True
    ev = Event(event_code=pe.event_code, name=pe.name, venue_capacity=pe.venue_capacity, host_email=pe.host_email,
               reminder_gap_minutes=pe.reminder_gap_minutes, rsvp_window_minutes=pe.rsvp_window_minutes,
               status="DRAFT", source_filename=filename[:300], email_mode="live" if live else "mock")
    core.session.add(ev)
    core.session.flush()
    for i, g in enumerate(res.guests):
        core.session.add(Guest(event_id=ev.id, guest_code=g.guest_code, row_order=i, name=g.name, email=g.email,
                               is_vip=g.is_vip, status="INVITED"))
    core.audit(ev.id, None, "HOST", "EVENT_CREATED", guests=len(res.guests), capacity=pe.venue_capacity,
               filename=filename, mode="live" if live else "mock")
    core.session.flush()
    return ev, replaced


def launch_event(core: Core, event_id: int, real_now: datetime | None = None) -> Event:
    """Start the RSVP process: queue exactly one invitation per guest and open the window."""
    ev = core.lock_event(event_id)
    if ev.status != "DRAFT":
        raise BusinessError(f"Event {ev.event_code} is already {ev.status}; invitations are only queued once.",
                            "ALREADY_LAUNCHED", 409)
    if ev.email_mode == "live" and not core.settings.live_available:
        raise BusinessError("Live email is not available/activated (LIVE_EMAIL_ENABLED and provider credentials).", "LIVE_EMAIL_DISABLED", 409)
    now = core.eff_now(ev, real_now)
    ev.status = "ACTIVE"
    ev.launched_at = now
    ev.closes_at = now + timedelta(minutes=ev.rsvp_window_minutes)
    guests = core.session.execute(select(Guest).where(Guest.event_id == ev.id).order_by(Guest.row_order)).scalars().all()
    for g in guests:
        core.enqueue("INVITATION", ev.id, g.id, f"inv:{ev.id}:{g.id}", now)
    core.audit(ev.id, None, "HOST", "EVENT_LAUNCHED", invitations_queued=len(guests),
               closes_at=ev.closes_at.isoformat(), mode=ev.email_mode)
    core.session.flush()
    return ev
