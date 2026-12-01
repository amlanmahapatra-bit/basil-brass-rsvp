"""Window close: one atomic transaction decides every guest's final state, creates escalations, the waitlist
notices and the final report. The emails themselves go through the durable outbox afterwards."""
from __future__ import annotations
from datetime import datetime
from sqlalchemy import select
from ..models import Event, Guest, VipEscalation, EventReport
from .core import Core
from .inbound import reallocate
from .reports import build_report, render_text


def finalize_event(core: Core, event_id: int, real_now: datetime | None = None) -> bool:
    ev = core.lock_event(event_id)
    if ev.status != "ACTIVE":
        return False                                   # idempotent: already finalised (or never launched)
    now = core.eff_now(ev, real_now)
    if now < ev.closes_at:
        return False
    s = core.session
    reallocate(core, ev, now)
    guests = s.execute(select(Guest).where(Guest.event_id == ev.id).order_by(Guest.row_order)).scalars().all()
    for g in guests:
        core.cancel_guest_jobs(g.id, ("INVITATION", "REMINDER", "CLARIFICATION"), "RSVP window closed")
        if g.status == "ATTENDING":
            core.set_status(g, "CONFIRMED", "seat allocated at window close")
        elif g.status in ("INVITED", "MAYBE", "CLARIFICATION_PENDING"):
            why = {"INVITED": "no reply before the window closed",
                   "MAYBE": "unresolved (no clarification possible) at window close - counted as not attending",
                   "CLARIFICATION_PENDING": "no clear answer after the one clarification email - counted as not attending"}[g.status]
            core.set_status(g, "NO_REPLY", why)
    ev.status, ev.finalized_at = "COMPLETED", now
    s.flush()
    # VIP escalations (host decides; VIP is not counted in the headcount)
    for g in guests:
        if g.is_vip and g.status == "NO_REPLY":
            had_reply = g.last_reply_at is not None
            reason = (f"VIP {g.name} ({g.guest_code}) replied but the answer stayed unclear after one clarification, "
                      "so they are NOT counted in the final headcount."
                      if had_reply else
                      f"VIP {g.name} ({g.guest_code}) has not responded to the invitation or reminders, "
                      "so they are NOT counted in the final headcount.")
            if g.do_not_contact:
                reason += " Note: this guest asked not to be contacted."
            s.add(VipEscalation(event_id=ev.id, guest_id=g.id, reason=reason))
            s.flush()
            core.enqueue("ESCALATION", ev.id, g.id, f"esc:{ev.id}:{g.id}", now)
            core.audit(ev.id, g.id, "SYSTEM", "VIP_ESCALATION", reason=reason)
    for g in guests:
        if g.status == "WAITLISTED" and not g.do_not_contact:
            core.enqueue("WAITLIST", ev.id, g.id, f"wl:{ev.id}:{g.id}", now)
    rep = build_report(core, ev)
    text = render_text(rep)
    existing = s.execute(select(EventReport).where(EventReport.event_id == ev.id)).scalar_one_or_none()
    if existing is None:
        s.add(EventReport(event_id=ev.id, payload=rep, text=text))
    core.enqueue("FINAL_REPORT", ev.id, None, f"final:{ev.id}", now)
    core.audit(ev.id, None, "SYSTEM", "EVENT_FINALIZED", headcount=rep["totals"]["headcount"], totals=rep["totals"],
               escalations=len(rep["vip_escalations"]))
    s.flush()
    return True
