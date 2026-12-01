"""Inbound reply pipeline:  store+dedupe+match  ->  interpret (AI, no DB lock)  ->  apply business rules (locked).

Safety properties:
  * A reply is attributed to a guest only if the sender address equals the guest's address AND the event is
    identified by our Message-ID thread or by the [EVENT-ID] in the subject. Everything else is quarantined
    as UNMATCHED and changes nothing.
  * The provider Message-ID is unique, so a duplicate webhook/poll can never be applied twice.
  * Seat allocation is recomputed from scratch (pure function) after every change, under the event lock, so
    concurrent replies can never overbook the venue and arrival order never affects who gets a seat.
"""
from __future__ import annotations
import hashlib
import re
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from ..allocation import Party, allocate
from ..clock import utcnow
from ..interpreter import decide
from ..mail.base import InboundEmail
from ..mail.parse import clean_reply_body, event_code_from_subject, is_auto_reply
from ..models import (DietaryRequirement, EmailMessage, Event, Guest, RsvpResponse, WaitlistRecord)
from .core import Core

REPLY_JOBS = ("REMINDER", "CLARIFICATION")


def _norm_mid(m: InboundEmail) -> str:
    mid = (m.message_id or "").strip()
    if mid:
        return mid[:400]
    h = hashlib.sha256(f"{m.from_addr}|{m.subject}|{m.date}|{m.body}".encode()).hexdigest()[:32]
    return f"<synthetic-{h}@inbound>"


def _refs(m: InboundEmail) -> list[str]:
    return [x for x in re.findall(r"<[^<>\s]+>", f"{m.in_reply_to} {m.references}")]


def _match(core: Core, m: InboundEmail) -> tuple[Event | None, Guest | None, str, str]:
    """-> (event, guest, method, problem). problem != '' means UNMATCHED."""
    s = core.session
    sender = (m.from_addr or "").strip().lower()
    ev_from_subject = None
    code = event_code_from_subject(m.subject)
    if code:
        ev_from_subject = s.execute(select(Event).where(Event.event_code.ilike(code))).scalar_one_or_none()
    thread_msg = None
    refs = _refs(m)
    if refs:
        thread_msg = s.execute(select(EmailMessage).where(
            EmailMessage.direction == "OUT", EmailMessage.message_id.in_(refs),
            EmailMessage.guest_id.is_not(None)).order_by(EmailMessage.id.desc())).scalars().first()
    ev_from_thread = s.get(Event, thread_msg.event_id) if thread_msg and thread_msg.event_id else None

    if ev_from_subject and ev_from_thread and ev_from_subject.id != ev_from_thread.id:
        return None, None, "", "subject event ID conflicts with the email thread"
    ev = ev_from_thread or ev_from_subject
    if ev is None:
        return None, None, "", "no event identified (no [EVENT-ID] in subject and no known thread)"
    if ev.status == "DRAFT":
        return ev, None, "", "event has not started; no invitations were sent"
    if thread_msg is not None and ev_from_thread is not None:
        g = s.get(Guest, thread_msg.guest_id)
        if g is not None and g.event_id == ev.id:
            if g.email != sender:
                return ev, None, "", "sender address does not match the invited guest for this thread"
            return ev, g, "thread+sender" + ("+subject" if ev_from_subject else ""), ""
    cands = s.execute(select(Guest).where(Guest.event_id == ev.id, Guest.email == sender)).scalars().all()
    if not cands:
        return ev, None, "", "sender is not on this event's guest list"
    if len(cands) > 1:
        return ev, None, "", "sender address is shared by several guests and the thread could not disambiguate"
    return ev, cands[0], "subject+sender", ""


def process_inbound(core: Core, m: InboundEmail, real_now: datetime | None = None) -> dict:
    """Entry point for webhook / poller / simulated replies. Returns a small status dict."""
    s = core.session
    real_now = real_now or utcnow()
    mid = _norm_mid(m)
    if s.execute(select(EmailMessage.id).where(EmailMessage.direction == "IN", EmailMessage.message_id == mid)).first():
        return {"status": "DUPLICATE", "message_id": mid}
    sender = (m.from_addr or "").strip().lower()
    if s.execute(select(EmailMessage.id).where(EmailMessage.direction == "OUT", EmailMessage.message_id == mid)).first():
        return _store(core, m, mid, None, None, "IGNORED", "", "our own outbound message seen in the inbox", real_now)

    if is_auto_reply(m.subject, m.headers):
        return _store(core, m, mid, None, None, "IGNORED", "", "auto-reply / bounce ignored", real_now)

    ev, g, method, problem = _match(core, m)
    if problem:
        return _store(core, m, mid, ev, None, "UNMATCHED", "", problem, real_now)

    now = core.eff_now(ev, real_now)
    ts = m.date if isinstance(m.date, datetime) and ev.launched_at and ev.launched_at <= m.date <= now + timedelta(minutes=5) else now
    late = ev.status != "ACTIVE" or (ev.closes_at is not None and ts >= ev.closes_at)
    if late:
        from ..clock import to_ist_str
        if ev.closes_at is not None and ts < ev.closes_at:
            note = (f"written at {to_ist_str(ts)}, BEFORE the deadline, but only received after the event was finalised; the final "
                    "headcount had already been issued and was NOT changed - host: please review")
        else:
            note = "received after the RSVP window closed; recorded for audit, no RSVP change"
        return _store(core, m, mid, ev, g, "LATE", method, note, real_now, ts)
    res = _store(core, m, mid, ev, g, "QUEUED", method, "", real_now, ts)
    if res["status"] != "QUEUED":
        return res
    s.commit()                                   # release the write lock before the (possibly slow) AI call
    return _interpret_and_apply(core, res["email_id"], real_now)


def _store(core, m, mid, ev, g, status, method, note, real_now, ts=None) -> dict:
    s = core.session
    row = EmailMessage(event_id=ev.id if ev else None, guest_id=g.id if g else None, direction="IN", kind="REPLY",
                       status=status, provider="inbound", subject=(m.subject or "")[:300] if ev else "(unrelated)", body=(m.body or "")[:20000] if ev else "",
                       from_addr=(m.from_addr or "")[:320], to_addr=(m.to_addr or "")[:320], message_id=mid,
                       in_reply_to=(m.in_reply_to or "")[:400], references=(m.references or "")[:4000],
                       match_method=method, note=note, original_ts=ts, created_at=ts or (core.eff_now(ev, real_now) if ev else real_now))
    try:
        with s.begin_nested():
            s.add(row)
            s.flush()
    except IntegrityError:
        s.expire_all()
        return {"status": "DUPLICATE", "message_id": mid}
    core.audit(ev.id if ev else None, g.id if g else None, "GUEST" if g else "SYSTEM", f"INBOUND_{status}",
               message_id=mid, sender=(m.from_addr or ""), note=note)
    s.commit()
    return {"status": status, "email_id": row.id, "note": note, "message_id": mid}


def _interpret_and_apply(core: Core, email_id: int, real_now: datetime) -> dict:
    s = core.session
    msg = s.get(EmailMessage, email_id)
    guest = s.get(Guest, msg.guest_id)
    ev = s.get(Event, msg.event_id)
    body = clean_reply_body(msg.body)
    ctx = {"event_name": ev.name, "status": guest.status}
    s.commit()
    interp = core.interpreter.interpret(body, ctx)       # AI step: no DB transaction open
    return apply_interpretation(core, email_id, interp, body, real_now)


def apply_interpretation(core: Core, email_id: int, interp, cleaned_body: str, real_now: datetime) -> dict:
    s = core.session
    msg0 = s.get(EmailMessage, email_id)
    ev = core.lock_event(msg0.event_id)
    msg = s.get(EmailMessage, email_id)
    s.refresh(msg)
    if msg.status != "QUEUED":
        s.commit()
        return {"status": "DUPLICATE", "email_id": email_id}
    g = s.get(Guest, msg.guest_id)
    s.refresh(g)
    ts = msg.original_ts or core.eff_now(ev, real_now)
    now = core.eff_now(ev, real_now)
    if ev.status != "ACTIVE" or ts >= ev.closes_at:
        msg.status, msg.note = "LATE", "window closed before the reply could be applied"
        core.audit(ev.id, g.id, "SYSTEM", "INBOUND_LATE", message_id=msg.message_id)
        s.commit()
        return {"status": "LATE", "email_id": email_id}

    dec = decide(interp, core.settings.llm_confidence_threshold)
    resp = RsvpResponse(event_id=ev.id, guest_id=g.id, email_message_id=msg.id, received_at=ts,
                        interpreter=interp.interpreter, extraction=interp.public(), confidence=interp.confidence,
                        decision=dec.action)
    s.add(resp)
    s.flush()
    core.audit(ev.id, g.id, "AI", "REPLY_INTERPRETED", interpreter=interp.interpreter, extraction=interp.public(),
               decision=dec.action, decision_reason=dec.reason)
    g.last_reply_at = ts
    g.last_reply_excerpt = cleaned_body[:400]
    outcome = []

    if interp.do_not_contact and not g.do_not_contact:
        g.do_not_contact = True
        n = core.cancel_guest_jobs(g.id, ("REMINDER", "CLARIFICATION", "WAITLIST"), "guest asked not to be contacted")
        outcome.append("do-not-contact recorded; guest suppressed from all further emails")
        core.audit(ev.id, g.id, "GUEST", "DO_NOT_CONTACT", pending_jobs_cancelled=n)

    cur = g.status
    if dec.action == "DECLINE":
        core.set_status(g, "DECLINED", "guest declined", "GUEST")
        g.plus_ones = 0
        g.first_attend_at, g.first_attend_seq = None, 0
        _set_dietary(s, g, [], resp.id, clear=True)
        g.waitlist_reason = ""
        _resolve_waitlist(s, g, now)
        core.cancel_guest_jobs(g.id, REPLY_JOBS, "guest declined")
        outcome.append("declined")
    elif dec.action == "ATTEND":
        if interp.plus_ones is not None:
            g.plus_ones = interp.plus_ones
        elif cur not in ("ATTENDING", "WAITLISTED"):
            g.plus_ones = 0                      # "never assume": unstated -> 0 plus-ones (host sees this in the audit)
        if interp.dietary_requirements:
            _set_dietary(s, g, interp.dietary_requirements, resp.id)
        elif interp.no_dietary_requirements:
            _set_dietary(s, g, [], resp.id, clear=True)
        if g.first_attend_at is None:
            g.first_attend_at, g.first_attend_seq = ts, msg.id
        if cur not in ("ATTENDING", "WAITLISTED"):
            core.set_status(g, "ATTENDING", "guest accepted", "GUEST")
        core.cancel_guest_jobs(g.id, REPLY_JOBS, "guest replied")
        outcome.append(f"attending with {g.plus_ones} plus-one(s)")
    else:   # AMBIGUOUS
        if cur in ("ATTENDING", "WAITLISTED", "DECLINED"):
            outcome.append(f"ambiguous follow-up ({dec.reason}); established RSVP '{cur}' left unchanged")
        elif cur == "NO_REPLY":
            outcome.append("still unclear; already counted as not attending")
        elif cur == "CLARIFICATION_PENDING":
            if g.clarification_sent_at is None:
                outcome.append("clarification email still being delivered; reply noted")
            else:
                core.set_status(g, "NO_REPLY", "still unclear after the one clarification email - counted as not attending", "SYSTEM")
                core.cancel_guest_jobs(g.id, REPLY_JOBS, "unclear after clarification")
                outcome.append("still unclear after clarification -> counted as not attending")
        else:   # INVITED or MAYBE
            if cur == "INVITED":
                core.set_status(g, "MAYBE", f"unclear reply: {dec.reason}", "SYSTEM")
            if g.do_not_contact:
                outcome.append("unclear, but guest must not be contacted: no clarification sent")
            elif g.clarification_sent_at is None:
                core.set_status(g, "CLARIFICATION_PENDING", "one clarification email requested", "SYSTEM")
                core.cancel_guest_jobs(g.id, ("REMINDER",), "clarification supersedes reminders")
                core.enqueue("CLARIFICATION", ev.id, g.id, f"clar:{ev.id}:{g.id}", now)
                outcome.append(f"unclear ({dec.reason}) -> clarification email queued")
    resp.outcome = "; ".join(outcome)
    msg.status = "RECEIVED"
    reallocate(core, ev, now)
    s.commit()
    from .jobs import process_jobs
    process_jobs(core, real_now)          # send e.g. the clarification email promptly (still idempotent)
    return {"status": "PROCESSED", "email_id": email_id, "decision": dec.action, "outcome": resp.outcome}


def _set_dietary(s, g: Guest, items, response_id: int, clear: bool = False) -> None:
    for d in list(g.dietary):
        g.dietary.remove(d)
    s.flush()
    for it in items:
        s.add(DietaryRequirement(guest_id=g.id, event_id=g.event_id, label=it.label, persons=it.persons,
                                 raw_text=it.raw, response_id=response_id))
    s.flush()
    s.refresh(g)


def _resolve_waitlist(s, g: Guest, now) -> None:
    wl = s.execute(select(WaitlistRecord).where(WaitlistRecord.guest_id == g.id, WaitlistRecord.active.is_(True))).scalar_one_or_none()
    if wl:
        wl.active, wl.resolved_at = False, now


def reallocate(core: Core, ev: Event, now: datetime) -> None:
    """Recompute who holds seats among guests who want to attend. Pure policy in allocation.allocate()."""
    s = core.session
    gs = s.execute(select(Guest).where(Guest.event_id == ev.id, Guest.status.in_(("ATTENDING", "WAITLISTED", "CONFIRMED")))).scalars().all()
    parties = [Party(g.id, g.guest_code, g.is_vip, g.party_size, g.first_attend_at or now, g.first_attend_seq) for g in gs
               if g.status != "CONFIRMED"]
    confirmed = [g for g in gs if g.status == "CONFIRMED"]
    locked = sum(g.party_size for g in confirmed)
    alloc = allocate(parties, ev.venue_capacity - locked)
    by_id = {g.id: g for g in gs}
    for p in alloc.seated:
        g = by_id[p.guest_id]
        if g.status == "WAITLISTED":
            core.set_status(g, "ATTENDING", "seat became available", "SYSTEM")
            g.waitlist_reason = ""
            _resolve_waitlist(s, g, now)
    for p, why in alloc.waitlisted:
        g = by_id[p.guest_id]
        was = g.status
        if was == "ATTENDING":
            core.set_status(g, "WAITLISTED", why, "SYSTEM")
        g.waitlist_reason = why
        wl = s.execute(select(WaitlistRecord).where(WaitlistRecord.event_id == ev.id, WaitlistRecord.guest_id == g.id)).scalar_one_or_none()
        if wl is None:
            s.add(WaitlistRecord(event_id=ev.id, guest_id=g.id, party_size=g.party_size, reason=why))
        else:
            wl.party_size, wl.reason, wl.active, wl.resolved_at = g.party_size, why, True, None
        if was == "ATTENDING":
            core.audit(ev.id, g.id, "SYSTEM", "WAITLISTED", reason=why, party_size=g.party_size,
                       capacity=ev.venue_capacity, vip=g.is_vip)
    s.flush()


def process_orphans(core: Core, real_now: datetime) -> int:
    """Crash recovery: replies stored as QUEUED but never interpreted (process died between phases)."""
    s = core.session
    ids = [r[0] for r in s.execute(select(EmailMessage.id).where(
        EmailMessage.direction == "IN", EmailMessage.status == "QUEUED"))]
    n = 0
    for i in ids:
        m = s.get(EmailMessage, i)
        ev = s.get(Event, m.event_id)
        age_ok = (core.eff_now(ev, real_now) - (m.original_ts or m.created_at)) >= timedelta(seconds=60) if ev else True
        if not age_ok:
            continue
        try:
            _interpret_and_apply(core, i, real_now)
            n += 1
        except Exception:   # noqa: BLE001
            s.rollback()
    return n
