"""High-level orchestration used by the API, CLI and tests."""
from __future__ import annotations
from datetime import datetime, timedelta
from ..excel_validation import validate_workbook, ValidationResult
from ..mail.base import InboundEmail
from ..models import Event, Guest
from sqlalchemy import select
from .core import Core, BusinessError
from .events import create_or_replace_event, launch_event, record_upload
from .inbound import process_inbound
from .jobs import process_jobs
from .scheduler import tick


def validate_upload(core: Core, data: bytes, filename: str) -> ValidationResult:
    return validate_workbook(data, filename, core.settings.max_upload_bytes, core.settings.max_guests)


def notify_validation_failure(core: Core, res: ValidationResult, filename: str, real_now: datetime | None = None, live: bool = False) -> bool:
    """Tell the host what is wrong (only when a syntactically valid host address could be read from the file)."""
    if res.ok or not core.settings.notify_host_on_validation_failure or not res.host_email_hint:
        return False
    import hashlib
    key = "valfail:" + hashlib.sha256((res.host_email_hint + filename + str([e.message for e in res.errors])).encode()).hexdigest()[:24]
    job = core.enqueue("VALIDATION_FAILURE", None, None, key, real_now or datetime.utcnow(),
                       {"to": res.host_email_hint, "event_code": res.event_code_hint, "filename": filename,
                        "errors": [e.to_dict() for e in res.errors], "live": bool(live)})
    return job is not None


def submit_upload(core: Core, data: bytes, filename: str, launch: bool, real_now: datetime | None = None, live: bool = False) -> dict:
    """validate -> (create event -> optionally launch). Nothing is created or sent if validation fails."""
    res = validate_upload(core, data, filename)
    record_upload(core, filename, res)
    if not res.ok:
        queued = notify_validation_failure(core, res, filename, real_now, live)
        core.session.commit()
        if queued:
            process_jobs(core, real_now)
        return {"created": False, "validation": res.to_dict(), "host_notified": queued}
    ev, replaced = create_or_replace_event(core, res, filename, live)
    core.session.commit()
    if launch:
        launch_event(core, ev.id, real_now)
        core.session.commit()
        tick(core, real_now)
    return {"created": True, "validation": res.to_dict(), "event_id": ev.id, "event_code": ev.event_code, "launched": launch, "replaced_existing": replaced}


def inbound_from_guest(core: Core, event_id: int, guest_id: int, body: str, at: datetime | None = None,
                       message_id: str | None = None) -> InboundEmail:
    """Build a reply that looks exactly like a real one (threaded + subject-prefixed). Mock mode / tests only."""
    from ..models import EmailMessage
    import uuid
    ev, g = core.session.get(Event, event_id), core.session.get(Guest, guest_id)
    inv = core.session.execute(select(EmailMessage).where(EmailMessage.direction == "OUT", EmailMessage.guest_id == g.id)
                               .order_by(EmailMessage.id.desc())).scalars().first()
    return InboundEmail(message_id=message_id or f"<sim-{uuid.uuid4().hex}@guest.local>", from_addr=g.email,
                        subject=f"Re: [{ev.event_code}] Invitation to {ev.name}", body=body, to_addr=ev.host_email,
                        in_reply_to=inv.message_id if inv else "", references=inv.message_id if inv else "",
                        date=at or core.eff_now(ev))


def advance_clock(core: Core, event_id: int, minutes: int) -> dict:
    """Mock-mode demo: move the event's clock forward minute by minute so reminders/close behave as in real life."""
    if core.session.get(Event, event_id).email_mode != "mock":
        raise BusinessError("Time can only be advanced for simulated (non-live) events.", "NOT_SIMULATION", 403)
    if not (1 <= minutes <= 240):
        raise BusinessError("minutes must be between 1 and 240", "BAD_REQUEST", 400)
    last = {}
    for _ in range(minutes):
        ev = core.session.get(Event, event_id)
        ev.sim_offset_seconds += 60
        core.session.commit()
        last = tick(core)
    return last


_last_poll = 0.0


def poll_inbox(core: Core, force: bool = False) -> int:
    """Pull new mail from the real mailbox (Gmail API or IMAP) when live email is available. Throttled."""
    global _last_poll
    import time
    if not core.settings.live_available:
        return 0
    if not force and time.time() - _last_poll < 15:
        return 0
    _last_poll = time.time()
    from datetime import timedelta
    from ..clock import utcnow
    evs = core.session.execute(select(Event).where(Event.email_mode == "live", (Event.status == "ACTIVE") | (
        (Event.status == "COMPLETED") & (Event.finalized_at >= utcnow() - timedelta(days=1))))).scalars().all()
    codes = [e.event_code for e in evs]
    core.session.commit()
    if not codes:
        return 0                            # no live event => the mailbox is never read
    adapter = core.adapter_for(None, True)
    n = 0
    from ..models import EmailMessage
    known = {r[0] for r in core.session.execute(select(EmailMessage.message_id).where(EmailMessage.direction == "IN"))}
    core.session.commit()
    for m in adapter.fetch_inbound(codes, known)[:10]:
        num = m.headers.pop("_imap_num", None)
        process_inbound(core, m)
        n += 1
        if num:
            adapter.mark_seen(num)
    if hasattr(adapter, "close"):
        adapter.close()
    return n


def run_cycle(core: Core, real_now: datetime | None = None) -> dict:
    """One full worker cycle: poll inbox -> reminders / replies / close / sends."""
    polled = 0
    try:
        polled = poll_inbox(core)
    except Exception as exc:       # noqa: BLE001 - provider outage must not stop scheduled processing
        core.session.rollback()
        core.audit(None, None, "SYSTEM", "INBOX_POLL_FAILED", error=f"{type(exc).__name__}: {exc}"[:200])
        core.session.commit()
    out = tick(core, real_now)
    out["polled"] = polled
    return out
