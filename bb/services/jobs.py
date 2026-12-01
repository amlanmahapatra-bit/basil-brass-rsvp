"""Durable outbox processing. Each job is claimed with a lease (safe against duplicate workers and crashes),
re-validated against current state right before sending, and deduplicated by idempotency key."""
from __future__ import annotations
from datetime import datetime, timedelta
from sqlalchemy import select, update, or_, and_, func
from ..clock import utcnow
from ..mail import templates
from ..mail.base import OutboundEmail, TransientEmailError, PermanentEmailError
from ..models import EmailJob, EmailMessage, Event, Guest, VipEscalation, EventReport
from .core import Core, message_id_for

LEASE_SECONDS = 120
GUEST_KINDS = ("INVITATION", "REMINDER", "CLARIFICATION", "WAITLIST")


def _domain(core: Core) -> str:
    frm = core.settings.smtp_from or ""
    return frm.rsplit("@", 1)[-1].strip(" >") or "basilbrass.local"


def claim(core: Core, job_id: int, now_real: datetime) -> bool:
    res = core.session.execute(
        update(EmailJob).where(EmailJob.id == job_id, or_(
            EmailJob.status == "PENDING",
            and_(EmailJob.status == "IN_PROGRESS", EmailJob.locked_until < now_real)))
        .values(status="IN_PROGRESS", locked_until=now_real + timedelta(seconds=LEASE_SECONDS),
                attempts=EmailJob.attempts + 1))
    core.session.commit()
    return res.rowcount == 1


def _eligible(core: Core, job: EmailJob, ev: Event | None, g: Guest | None, now: datetime) -> tuple[bool, str]:
    k = job.kind
    if k == "VALIDATION_FAILURE":
        return True, ""
    if ev is None:
        return False, "event missing"
    if k in ("INVITATION", "REMINDER", "CLARIFICATION"):
        if ev.status != "ACTIVE":
            return False, f"event is {ev.status}"
        if ev.closes_at and now >= ev.closes_at and k != "INVITATION":
            return False, "RSVP window closed"
        if g is None or g.do_not_contact:
            return False, "guest suppressed (do-not-contact)"
        if k == "REMINDER":
            n = int(job.payload.get("n", 0))
            if g.status != "INVITED":
                return False, f"guest is {g.status}; no reminder"
            if n < 1 or n > 2 or g.reminders_sent != n - 1:
                return False, "reminder count mismatch (max two reminders)"
        if k == "CLARIFICATION":
            if g.status != "CLARIFICATION_PENDING" or g.clarification_sent_at is not None:
                return False, "clarification not needed / already sent"
        if k == "INVITATION" and g.initial_sent_at is not None:
            return False, "invitation already sent"
        return True, ""
    if k == "WAITLIST":
        if g is None or g.status != "WAITLISTED" or g.do_not_contact:
            return False, "guest not waitlisted or suppressed"
        return True, ""
    if k == "ESCALATION":
        if g is None:
            return False, "guest missing"
        return True, ""
    if k == "FINAL_REPORT":
        return True, ""
    return False, f"unknown job kind {k}"


def _compose(core: Core, job: EmailJob, ev: Event | None, g: Guest | None) -> tuple[str, str, str]:
    k = job.kind
    if k == "INVITATION":
        s, b = templates.invitation(ev, g); return g.email, s, b
    if k == "REMINDER":
        s, b = templates.reminder(ev, g, int(job.payload["n"])); return g.email, s, b
    if k == "CLARIFICATION":
        s, b = templates.clarification(ev, g); return g.email, s, b
    if k == "WAITLIST":
        s, b = templates.waitlist(ev, g); return g.email, s, b
    if k == "ESCALATION":
        esc = core.session.execute(select(VipEscalation).where(VipEscalation.event_id == ev.id, VipEscalation.guest_id == g.id)).scalar_one()
        s, b = templates.escalation(ev, g, esc.reason); return ev.host_email, s, b
    if k == "FINAL_REPORT":
        rep = core.session.execute(select(EventReport).where(EventReport.event_id == ev.id)).scalar_one()
        return ev.host_email, f"[{ev.event_code}] Final headcount", rep.text
    if k == "VALIDATION_FAILURE":
        p = job.payload
        s, b = templates.validation_failure(p.get("event_code", ""), p.get("filename", ""), p.get("errors", []))
        return p["to"], s, b
    raise ValueError(k)


def execute(core: Core, job: EmailJob, now_real: datetime) -> str:
    """Run one already-claimed job. Returns the final job status."""
    s = core.session
    ev = s.get(Event, job.event_id) if job.event_id else None
    g = s.get(Guest, job.guest_id) if job.guest_id else None
    now = core.eff_now(ev, now_real) if ev else now_real

    ok, why = _eligible(core, job, ev, g, now)
    if not ok:
        job.status, job.last_error, job.completed_at = "SKIPPED", why, utcnow()
        core.audit(job.event_id, job.guest_id, "SYSTEM", "EMAIL_SKIPPED", kind=job.kind, reason=why)
        s.commit()
        return "SKIPPED"

    done = s.execute(select(EmailMessage).where(EmailMessage.idempotency_key == job.idempotency_key)).scalar_one_or_none()
    if done is not None:        # message-level dedupe: a previous attempt already delivered it
        job.status, job.completed_at = "SENT", utcnow()
        s.commit()
        return "SENT"

    to, subject, body = _compose(core, job, ev, g)
    mid = message_id_for(job.idempotency_key, _domain(core))
    try:
        adapter = core.adapter_for(ev, bool(job.payload.get("live")))
    except RuntimeError as exc:       # live provider not usable (missing credentials / not activated)
        return _dead(core, job, ev, g, to, subject, body, mid, f"live email unavailable: {exc}", now, "live")
    if not adapter.simulated and _over_daily_cap(core, now_real):
        job.status, job.locked_until, job.attempts = "PENDING", None, max(0, job.attempts - 1)
        job.next_attempt_at = now + timedelta(minutes=10)
        job.last_error = f"daily send cap ({core.settings.live_daily_cap}) reached; will retry"
        core.audit(job.event_id, job.guest_id, "SYSTEM", "EMAIL_DEFERRED_CAP", kind=job.kind, cap=core.settings.live_daily_cap)
        s.commit()
        return "PENDING"
    in_reply_to = ""
    if g is not None and job.kind in ("REMINDER", "CLARIFICATION", "WAITLIST"):
        inv = s.execute(select(EmailMessage).where(EmailMessage.idempotency_key == f"inv:{ev.id}:{g.id}")).scalar_one_or_none()
        in_reply_to = inv.message_id if inv else ""
    out = OutboundEmail(to=to, subject=subject, body=body, message_id=mid, in_reply_to=in_reply_to,
                        references=in_reply_to, from_addr=core.settings.smtp_from)
    try:
        result = adapter.send(out)
    except TransientEmailError as exc:
        job.last_error = str(exc)[:300]
        if job.attempts >= job.max_attempts:
            return _dead(core, job, ev, g, to, subject, body, mid, f"gave up after {job.attempts} attempts: {exc}", now, adapter.name)
        delay = min(30 * 2 ** (job.attempts - 1), 600)
        job.status, job.locked_until = "PENDING", None
        job.next_attempt_at = now + timedelta(seconds=delay)
        core.audit(job.event_id, job.guest_id, "SYSTEM", "EMAIL_RETRY", kind=job.kind, attempt=job.attempts, error=str(exc)[:200])
        s.commit()
        return "PENDING"
    except PermanentEmailError as exc:
        return _dead(core, job, ev, g, to, subject, body, mid, f"permanent failure: {exc}", now, adapter.name)

    s.add(EmailMessage(event_id=job.event_id, guest_id=job.guest_id, direction="OUT", kind=job.kind,
                       status="SIMULATED" if result.simulated else "SENT", provider=result.provider,
                       subject=subject, body=body, from_addr=core.settings.smtp_from, to_addr=to, message_id=mid,
                       in_reply_to=in_reply_to, references=in_reply_to, idempotency_key=job.idempotency_key,
                       created_at=now))
    if g is not None:
        g.last_email_at, g.last_email_kind = now, job.kind
        if job.kind == "INVITATION":
            g.initial_sent_at = now
        elif job.kind == "REMINDER":
            g.reminders_sent, g.last_reminder_at = int(job.payload["n"]), now
        elif job.kind == "CLARIFICATION":
            g.clarification_sent_at = now
    job.status, job.completed_at, job.locked_until = "SENT", utcnow(), None
    core.audit(job.event_id, job.guest_id, "SYSTEM", "EMAIL_SENT" if not result.simulated else "EMAIL_SIMULATED",
               kind=job.kind, to=to, subject=subject, provider=result.provider)
    s.commit()
    return "SENT"


def _over_daily_cap(core: Core, now_real: datetime) -> bool:
    since = now_real - timedelta(hours=24)
    n = core.session.execute(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.direction == "OUT", EmailMessage.status == "SENT", EmailMessage.created_at >= since)).scalar()
    return n >= core.settings.live_daily_cap


def _dead(core, job, ev, g, to, subject, body, mid, error, now, provider="") -> str:
    job.status, job.last_error, job.completed_at, job.locked_until = "DEAD", error[:300], utcnow(), None
    core.session.add(EmailMessage(event_id=job.event_id, guest_id=job.guest_id, direction="OUT", kind=job.kind,
                                  status="FAILED", provider=provider, subject=subject, body=body,
                                  to_addr=to, message_id=mid + f"#failed{job.id}", error=error[:500],
                                  note=f"delivery failure for job {job.id}", created_at=now))
    core.audit(job.event_id, job.guest_id, "SYSTEM", "EMAIL_FAILED", kind=job.kind, to=to, error=error[:300])
    core.session.commit()
    return "DEAD"


def process_jobs(core: Core, now_real: datetime | None = None, limit: int = 200) -> dict:
    now_real = now_real or utcnow()
    s = core.session
    counts: dict[str, int] = {}
    open_jobs = s.execute(select(EmailJob).where(EmailJob.status.in_(("PENDING", "IN_PROGRESS"))).order_by(EmailJob.id)).scalars().all()
    ev_cache: dict[int, Event] = {}
    due: list[int] = []
    for j in open_jobs:
        ev = None
        if j.event_id:
            ev = ev_cache.get(j.event_id) or s.get(Event, j.event_id)
            ev_cache[j.event_id] = ev
        now = core.eff_now(ev, now_real) if ev else now_real
        if j.status == "PENDING" and j.next_attempt_at <= now:
            due.append(j.id)
        elif j.status == "IN_PROGRESS" and j.locked_until and j.locked_until < now_real:
            due.append(j.id)        # crashed worker: lease expired
    s.commit()
    for jid in due[:limit]:
        if not claim(core, jid, now_real):
            continue                 # another worker has it
        job = s.get(EmailJob, jid)
        s.refresh(job)
        try:
            st = execute(core, job, now_real)
        except Exception as exc:     # noqa: BLE001 - never let one job kill the batch; lease expiry retries it
            s.rollback()
            job = s.get(EmailJob, jid)
            job.last_error = f"unexpected: {type(exc).__name__}: {exc}"[:300]
            if job.attempts >= job.max_attempts:
                job.status, job.completed_at = "DEAD", utcnow()
            else:
                job.status, job.locked_until = "PENDING", None
            s.commit()
            st = job.status
        counts[st] = counts.get(st, 0) + 1
    return counts
