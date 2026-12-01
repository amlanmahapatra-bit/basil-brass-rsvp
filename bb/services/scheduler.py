"""Tick: the single entry point for time-driven work. Safe to call from a worker loop, Vercel Cron,
or lazily on API requests - everything it does is idempotent and state-based (no in-memory timers)."""
from __future__ import annotations
from datetime import datetime, timedelta
from sqlalchemy import select
from ..clock import utcnow
from ..models import Event, Guest, EmailMessage
from .core import Core
from .finalize import finalize_event
from .jobs import process_jobs
from .inbound import process_orphans


def enqueue_due_reminders(core: Core, ev: Event, now: datetime) -> int:
    n_new = 0
    gap = timedelta(minutes=ev.reminder_gap_minutes)
    guests = core.session.execute(select(Guest).where(Guest.event_id == ev.id, Guest.status == "INVITED")).scalars().all()
    for g in guests:
        if g.do_not_contact or g.initial_sent_at is None or g.reminders_sent >= 2:
            continue
        n = g.reminders_sent + 1
        base = g.initial_sent_at if n == 1 else g.last_reminder_at
        if base is None:
            continue
        due = base + gap
        if due >= ev.closes_at or now < due:         # nothing is sent at/after the close; not yet due
            continue
        if core.enqueue("REMINDER", ev.id, g.id, f"rem:{ev.id}:{g.id}:{n}", due, {"n": n}):
            n_new += 1
    return n_new


def tick(core: Core, real_now: datetime | None = None) -> dict:
    real_now = real_now or utcnow()
    s = core.session
    summary = {"reminders_queued": 0, "finalized": [], "jobs": {}, "orphans": 0}
    summary["orphans"] = process_orphans(core, real_now)
    events = s.execute(select(Event).where(Event.status == "ACTIVE")).scalars().all()
    for ev in events:
        now = core.eff_now(ev, real_now)
        if now < ev.closes_at:
            summary["reminders_queued"] += enqueue_due_reminders(core, ev, now)
    s.commit()
    j1 = process_jobs(core, real_now)
    for ev in events:
        if finalize_event(core, ev.id, real_now):
            summary["finalized"].append(ev.event_code)
        s.commit()
    j2 = process_jobs(core, real_now)
    for k, v in {**j1}.items():
        summary["jobs"][k] = summary["jobs"].get(k, 0) + v
    for k, v in j2.items():
        summary["jobs"][k] = summary["jobs"].get(k, 0) + v
    return summary
