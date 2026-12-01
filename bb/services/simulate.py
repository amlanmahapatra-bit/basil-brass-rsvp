"""Stateless end-to-end simulation: upload -> invitations -> replies -> reminders -> window close -> report.
Runs on a private in-memory database with the MOCK mail adapter and a simulated clock. Nothing is persisted
and nothing is ever sent. Handy for demos, automated checks and the 'no real emails in dev' rule."""
from __future__ import annotations
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from ..config import Settings
from ..db import make_engine
from ..mail.mock import MockAdapter
from ..models import Base, EmailMessage, Event, Guest, AuditLog
from .core import Core
from .reports import build_report, render_text, render_csv
from .runner import submit_upload, inbound_from_guest
from .inbound import process_inbound
from .scheduler import tick
from .jobs import process_jobs
from ..mail.base import InboundEmail

T0 = datetime(2026, 1, 1, 9, 0, 0)


def run_simulation(data: bytes, filename: str, replies: list[dict], settings: Settings, interpreter) -> dict:
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    adapter = MockAdapter()
    core = Core(factory(), adapter, interpreter, settings)
    try:
        out = submit_upload(core, data, filename, launch=False, real_now=T0)
        if not out["created"]:
            return {"ok": False, "validation": out["validation"], "emails": [], "note": "Nothing was sent."}
        ev = core.session.execute(select(Event)).scalar_one()
        from .events import launch_event
        launch_event(core, ev.id, T0)
        core.session.commit()
        window = ev.rsvp_window_minutes
        guests = {g.guest_code.lower(): g for g in core.session.execute(select(Guest)).scalars()}
        sched: dict[int, list[dict]] = {}
        ignored = []
        for r in replies[:300]:
            g = guests.get(str(r.get("guest_id", "")).strip().lower())
            if g is None:
                ignored.append({**r, "reason": "unknown guest_id"})
                continue
            try:
                minute = int(r.get("at_minute", 1))
            except (TypeError, ValueError):
                ignored.append({**r, "reason": "at_minute must be an integer"})
                continue
            sched.setdefault(max(0, min(minute, window + 30)), []).append({**r, "_g": g})
        tick(core, T0)
        for minute in range(0, window + 31):
            now = T0 + timedelta(minutes=minute)
            if minute > 0:
                for r in sched.get(minute, []):
                    m = inbound_from_guest(core, ev.id, r["_g"].id, str(r.get("body", ""))[:4000], now)
                    if r.get("from"):
                        m.from_addr = str(r["from"]).lower()
                    if r.get("message_id"):
                        m.message_id = str(r["message_id"])
                    process_inbound(core, m, now)
                tick(core, now)
            if minute > window + 1 and not core.session.execute(select(Event.id).where(Event.status == "ACTIVE")).first():
                break
        ev = core.session.get(Event, ev.id)
        rep = build_report(core, ev)
        emails = [{"at": e.created_at.isoformat(), "direction": e.direction, "kind": e.kind, "status": e.status, "to": e.to_addr,
                   "from": e.from_addr, "subject": e.subject, "body": e.body, "note": e.note}
                  for e in core.session.execute(select(EmailMessage).order_by(EmailMessage.id)).scalars()]
        return {"ok": True, "simulated": True, "note": "SIMULATION: nothing was persisted and no real email was sent.",
                "validation": out["validation"], "event": rep["event"], "report": rep, "final_email": render_text(rep),
                "csv": render_csv(rep), "emails": emails, "ignored_replies": ignored,
                "audit_entries": core.session.execute(select(AuditLog)).scalars().all().__len__()}
    finally:
        core.session.close()
        engine.dispose()
