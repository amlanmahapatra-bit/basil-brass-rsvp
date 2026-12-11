"""REST API (FastAPI). All routes live under /api. See docs/API_SPECIFICATION.md."""
from __future__ import annotations
import hmac
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from .clock import utcnow, to_ist_str
from .config import get_settings
from .db import get_factory
from .interpreter import build_interpreter
from .mail import build_adapter, build_mock_adapter
from .mail.base import InboundEmail
from .models import (KeyValue, AuditLog, EmailJob, EmailMessage, Event, EventReport, Guest, UploadAttempt, VipEscalation)
from .services import runner
from .services.core import BusinessError, Core
from .services.events import get_event_by_code, launch_event
from .services.inbound import process_inbound
from .services.reports import build_report, render_csv, render_text
from .services.simulate import run_simulation
from .state_machine import InvalidTransition

log = logging.getLogger("bb.api")
app = FastAPI(title="Basil & Brass RSVP Automation", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
_interp = None
_last_lazy = 0.0
_lazy_lock = threading.Lock()


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


# ---------------------------------------------------------------- plumbing
def get_core():
    global _interp
    s = get_settings()
    if _interp is None:
        _interp = build_interpreter(s)
    sess = get_factory()()
    try:
        yield Core(sess, build_mock_adapter(), _interp, s)
    finally:
        sess.close()


def require_auth(authorization: str = Header(default=""), x_api_key: str = Header(default="")):
    s = get_settings()
    if s.auth_mode != "token":
        return
    if not s.app_access_token:
        raise HTTPException(503, "AUTH_MODE=token but APP_ACCESS_TOKEN is not configured")
    supplied = x_api_key or (authorization[7:] if authorization.lower().startswith("bearer ") else "")
    if not hmac.compare_digest(supplied.encode(), s.app_access_token.encode()):
        raise HTTPException(401, "Missing or invalid access token")


LAZY_TICK_MIN_SECONDS = 20


def lazy_tick(core: Core) -> None:
    """Serverless-friendly: due work (reminders, window close, sends, inbox) also advances when someone looks.
    Throttled across ALL instances through a timestamp in the database, so most requests pay one cheap query."""
    global _last_lazy
    if not core.settings.lazy_tick:
        return
    with _lazy_lock:
        if time.time() - _last_lazy < 3:
            return
        _last_lazy = time.time()
    try:
        now = utcnow()
        row = core.session.get(KeyValue, "last_tick")
        if row is not None and (now - row.updated_at).total_seconds() < LAZY_TICK_MIN_SECONDS:
            core.session.commit()
            return
        if row is None:
            core.session.add(KeyValue(key="last_tick", value="", updated_at=now))
        else:
            row.updated_at = now
        core.session.commit()                      # claim the slot first so concurrent requests skip
        from datetime import timedelta
        busy = (core.session.execute(select(Event.id).where(Event.status == "ACTIVE").limit(1)).first()
                or core.session.execute(select(EmailJob.id).where(EmailJob.status.in_(("PENDING", "IN_PROGRESS"))).limit(1)).first()
                or core.session.execute(select(Event.id).where(Event.email_mode == "live", Event.finalized_at >= now - timedelta(days=1)).limit(1)).first())
        if busy:
            runner.run_cycle(core)
    except Exception:       # noqa: BLE001
        core.session.rollback()
        log.exception("lazy tick failed")


@app.exception_handler(BusinessError)
async def _biz(_: Request, exc: BusinessError):
    return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)


@app.exception_handler(InvalidTransition)
async def _inv(_: Request, exc: InvalidTransition):
    return JSONResponse({"error": {"code": "INVALID_TRANSITION", "message": str(exc)}}, status_code=409)


@app.exception_handler(RequestValidationError)
async def _val(_: Request, exc: RequestValidationError):
    return JSONResponse({"error": {"code": "BAD_REQUEST", "message": "Invalid request",
                                   "details": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}}, status_code=422)


@app.exception_handler(Exception)
async def _any(_: Request, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse({"error": {"code": "INTERNAL", "message": "Unexpected server error. The app is still running."}}, status_code=500)


def _event_or_404(core: Core, code: str) -> Event:
    ev = get_event_by_code(core, code)
    if ev is None:
        raise BusinessError(f"Event '{code}' not found", "NOT_FOUND", 404)
    return ev



class Input:
    """What a client sent: the workbook bytes, a filename and any extra fields (launch, live, replies ...)."""
    def __init__(self, data: bytes | None, filename: str, fields: dict):
        self.data, self.filename, self.fields = data, filename, fields

    def field(self, name: str, default: str = "") -> str:
        v = self.fields.get(name, default)
        return v if isinstance(v, str) else (json.dumps(v) if name == "replies" else str(v))


async def read_input(request: Request) -> Input:
    """Accept the workbook however a client might send it, so an automated script cannot fail on format alone:
    multipart under ANY field name, a raw .xlsx body (any content type), or JSON with a base64 string."""
    import base64
    ctype = (request.headers.get("content-type") or "").lower()
    q = dict(request.query_params)
    raw_first = None
    if "application/x-www-form-urlencoded" in ctype:
        raw_first = await request.body()
        if raw_first[:4] == b"PK\x03\x04":               # an .xlsx posted with a form content-type: treat it as raw bytes
            return Input(raw_first, request.headers.get("x-filename") or q.get("filename") or "", q)
    if "multipart/form-data" in ctype or "application/x-www-form-urlencoded" in ctype:
        form = await request.form()
        fields, upload = dict(q), None
        for key, val in form.multi_items():
            if hasattr(val, "read") and hasattr(val, "filename"):
                if upload is None or key.lower() == "file":
                    upload = val
            else:
                fields[key] = val
        if upload is not None:
            return Input(await upload.read(), upload.filename or "", fields)
        for key in ("file", "upload", "workbook", "excel", "xlsx", "content", "data", "file_base64"):   # base64 text in a form field
            if isinstance(fields.get(key), str) and len(fields[key]) > 100:
                try:
                    return Input(base64.b64decode(fields[key].split(",")[-1], validate=False), fields.get("filename", ""), fields)
                except Exception:       # noqa: BLE001
                    pass
        return Input(None, "", fields)
    body = await request.body()
    if "json" in ctype:
        try:
            j = json.loads(body or b"{}")
        except ValueError:
            return Input(None, "", q)
        if isinstance(j, dict):
            fields = {**q, **{k: v for k, v in j.items() if not isinstance(v, (bytes,))}}
            for key in ("file", "file_base64", "workbook", "upload", "excel", "xlsx", "content", "data", "base64"):
                v = j.get(key)
                if isinstance(v, str) and v:
                    try:
                        return Input(base64.b64decode(v.split(",")[-1]), str(j.get("filename") or j.get("file_name") or ""), fields)
                    except Exception:       # noqa: BLE001
                        pass
            return Input(None, "", fields)
        return Input(None, "", q)
    if body:                                              # raw bytes: .xlsx sent as the request body
        name = request.headers.get("x-filename") or q.get("filename") or ""
        return Input(body, name, q)
    return Input(None, "", q)


def need_upload(inp: Input, max_bytes: int) -> tuple[bytes, str]:
    if inp.data is None:
        raise BusinessError("No workbook was received. Send the .xlsx as a multipart file (any field name), as the raw request body, "
                            "or as JSON {\"file\": \"<base64>\"}.", "NO_FILE", 400)
    return inp.data[:max_bytes + 1], inp.filename or ""


async def _read_upload(file: UploadFile | None, max_bytes: int) -> tuple[bytes, str]:
    if file is None:
        raise BusinessError("No file was uploaded. Send the Excel workbook as multipart field 'file'.", "NO_FILE", 400)
    data = await file.read(max_bytes + 1)
    return data, file.filename or ""


# ---------------------------------------------------------------- summaries
SEAT_STATES = ("ATTENDING", "CONFIRMED")
PENDING_STATES = ("INVITED", "MAYBE", "CLARIFICATION_PENDING")


def event_summaries(core: Core, evs: list[Event]) -> list[dict]:
    """Summaries for many events using a FIXED number of queries (5), however many events there are.
    (The old per-event version did ~15 round-trips each, which made /api/events and /api/dashboard take 6-10 s on a remote DB.)"""
    if not evs:
        return []
    s = core.session
    ids = [e.id for e in evs]
    rows = s.execute(select(Guest.event_id, Guest.status, Guest.is_vip, Guest.do_not_contact, func.count(), func.coalesce(func.sum(Guest.plus_ones), 0))
                     .where(Guest.event_id.in_(ids)).group_by(Guest.event_id, Guest.status, Guest.is_vip, Guest.do_not_contact)).all()
    dead = dict(s.execute(select(EmailJob.event_id, func.count()).where(EmailJob.event_id.in_(ids), EmailJob.status == "DEAD").group_by(EmailJob.event_id)).all())
    unmatched = dict(s.execute(select(EmailMessage.event_id, func.count()).where(EmailMessage.event_id.in_(ids), EmailMessage.status == "UNMATCHED")
                               .group_by(EmailMessage.event_id)).all())
    esc = dict(s.execute(select(VipEscalation.event_id, func.count()).where(VipEscalation.event_id.in_(ids)).group_by(VipEscalation.event_id)).all())
    missed = dict(s.execute(select(EmailMessage.event_id, func.count()).join(Event, Event.id == EmailMessage.event_id)
                            .where(EmailMessage.event_id.in_(ids), EmailMessage.status == "LATE", EmailMessage.original_ts < Event.closes_at)
                            .group_by(EmailMessage.event_id)).all())
    agg: dict[int, dict] = {i: {k: 0 for k in ("invited", "attending_guests", "plus_ones", "headcount", "pending", "declined", "waitlisted",
                                               "waitlisted_seats", "no_reply", "vip_total", "vip_attending", "vip_pending", "vip_declined",
                                               "vip_waitlisted", "do_not_contact")} for i in ids}
    for eid, status, vip, dnc, n, plus in rows:
        c, plus = agg[eid], int(plus or 0)
        c["invited"] += n
        if vip:
            c["vip_total"] += n
        if dnc:
            c["do_not_contact"] += n
        if status in SEAT_STATES:
            c["attending_guests"] += n; c["plus_ones"] += plus; c["headcount"] += n + plus
            c["vip_attending"] += n if vip else 0
        elif status in PENDING_STATES:
            c["pending"] += n; c["vip_pending"] += n if vip else 0
        elif status == "DECLINED":
            c["declined"] += n; c["vip_declined"] += n if vip else 0
        elif status == "WAITLISTED":
            c["waitlisted"] += n; c["waitlisted_seats"] += n + plus; c["vip_waitlisted"] += n if vip else 0
        elif status == "NO_REPLY":
            c["no_reply"] += n
    out = []
    for ev in evs:
        c = agg[ev.id]
        c["seats_left"] = ev.venue_capacity - c["headcount"]
        attention = []
        if dead.get(ev.id):
            attention.append(f"{dead[ev.id]} email(s) failed to send")
        if unmatched.get(ev.id):
            attention.append(f"{unmatched[ev.id]} unmatched reply(ies) quarantined")
        if esc.get(ev.id):
            attention.append(f"{esc[ev.id]} VIP escalation(s) need a host decision")
        if c["vip_waitlisted"]:
            attention.append(f"{c['vip_waitlisted']} VIP(s) waitlisted")
        if missed.get(ev.id):
            attention.append(f"{missed[ev.id]} reply(ies) written before the deadline arrived after the final report - please review")
        now = core.eff_now(ev)
        remaining = max(0, int((ev.closes_at - now).total_seconds())) if ev.status == "ACTIVE" and ev.closes_at else None
        if ev.status == "ACTIVE" and c["vip_pending"] and remaining is not None and remaining < 15 * 60:
            attention.append(f"{c['vip_pending']} VIP(s) have not replied and the window closes soon")
        out.append({
            "id": ev.id, "event_code": ev.event_code, "name": ev.name, "venue_capacity": ev.venue_capacity,
            "host_email": ev.host_email, "status": ev.status, "reminder_gap_minutes": ev.reminder_gap_minutes,
            "rsvp_window_minutes": ev.rsvp_window_minutes, "launched_at": iso(ev.launched_at), "closes_at": iso(ev.closes_at),
            "closes_at_ist": to_ist_str(ev.closes_at), "finalized_at": iso(ev.finalized_at), "seconds_remaining": remaining,
            "email_mode": ev.email_mode, "live": ev.email_mode == "live", "simulated_clock_offset_seconds": ev.sim_offset_seconds, "counts": c,
            "attention": attention, "source_filename": ev.source_filename, "created_at": iso(ev.created_at),
        })
    return out


def event_summary(core: Core, ev: Event) -> dict:
    return event_summaries(core, [ev])[0]


def guest_row(g: Guest) -> dict:
    return {"id": g.id, "guest_code": g.guest_code, "name": g.name, "email": g.email, "vip": g.is_vip, "status": g.status,
            "status_reason": g.status_reason, "plus_ones": g.plus_ones, "party_size": g.party_size,
            "dietary": [{"label": d.label, "persons": d.persons, "raw": d.raw_text} for d in g.dietary],
            "last_reply": g.last_reply_excerpt, "last_reply_at": iso(g.last_reply_at), "last_email_at": iso(g.last_email_at),
            "last_email_kind": g.last_email_kind, "reminders_sent": g.reminders_sent,
            "clarification_sent": g.clarification_sent_at is not None, "do_not_contact": g.do_not_contact,
            "waitlist_reason": g.waitlist_reason}


# ---------------------------------------------------------------- public
@app.get("/api/health")
def health():
    s = get_settings()
    try:
        with get_factory()() as sess:
            sess.execute(select(1))
        db = "ok"
    except Exception as exc:    # noqa: BLE001
        db = f"error: {type(exc).__name__}"
    return {"status": "ok" if db == "ok" else "degraded", "database": db, "time": iso(utcnow()),
            "email_provider": s.email_provider, "live_email": s.live_available}


@app.get("/api/config")
def config():
    s = get_settings()
    ephemeral = s.database_url.startswith("sqlite") and bool(os.environ.get("VERCEL"))
    return {"email_provider": s.email_provider, "live_provider": s.live_provider, "live_available": s.live_available,
            "live_email_enabled": s.live_available, "live_default": s.default_live, "live_requires_code": bool(s.live_access_code),
            "live_max_guests": s.live_max_guests, "simulation_mode": not s.live_available,
            "interpreter": "anthropic" if s.llm_provider == "anthropic" else "rules", "auth_mode": s.auth_mode,
            "smtp_configured": s.smtp_configured, "gmail_configured": s.gmail_configured,
            "imap_configured": bool(s.imap_host and s.imap_username and s.imap_password),
            "webhook_configured": bool(s.inbound_webhook_secret), "email_test_available": bool(s.email_test_recipient),
            "max_upload_bytes": s.max_upload_bytes, "ephemeral_storage": ephemeral,
            "notice": ("Real email via " + s.live_provider.upper() + " is available per event; events are simulated unless you opt in."
                       if s.live_available and not s.default_live else
                       "LIVE email is on for new events." if s.live_available else
                       "Simulation mode: no real email is sent; messages are recorded as SIMULATED.")}


@app.post("/api/email/test", dependencies=[Depends(require_auth)])
def email_test(core: Core = Depends(get_core)):
    """Send ONE test message through the configured provider to EMAIL_TEST_RECIPIENT (never to anyone else).
    In mock mode nothing leaves the system and the response says so."""
    import uuid
    from .mail.base import OutboundEmail, TransientEmailError, PermanentEmailError
    to = core.settings.email_test_recipient
    if not to:
        raise BusinessError("Set EMAIL_TEST_RECIPIENT to the address that should receive the test message.", "NOT_CONFIGURED", 400)
    frm = core.settings.gmail_sender or core.settings.smtp_from
    domain = (frm.rsplit("@", 1)[-1].strip(" >") if frm else "") or "basilbrass.local"
    msg = OutboundEmail(to=to, subject="[TEST] Basil & Brass email check",
                        body="This is a test message from the Basil & Brass RSVP Desk.\n\nIf you can read this, outbound email is working. "
                             "No guest was contacted.\n", message_id=f"<test-{uuid.uuid4().hex}@{domain}>", from_addr=frm)
    try:
        adapter = core.adapter_for(None, core.settings.live_available)
        res = adapter.send(msg)
    except RuntimeError as exc:
        return JSONResponse({"sent": False, "provider": "none", "error": str(exc)[:300]}, status_code=409)
    except (TransientEmailError, PermanentEmailError) as exc:
        return JSONResponse({"sent": False, "provider": adapter.name, "error": str(exc)[:300]}, status_code=502)
    return {"sent": not res.simulated, "simulated": res.simulated, "provider": res.provider, "to": to,
            "note": "SIMULATED: mock mode, nothing was delivered." if res.simulated else f"Delivered to the SMTP server for {to}."}


@app.post("/api/simulate", dependencies=[Depends(require_auth)])
async def simulate(request: Request):
    """One call, whole workflow, zero side effects. See docs/API_SPECIFICATION.md."""
    s = get_settings()
    if not s.allow_simulation:
        raise BusinessError("Simulation is disabled on this deployment.", "DISABLED", 403)
    inp = await read_input(request)
    data, name = need_upload(inp, s.max_upload_bytes)
    try:
        rep = json.loads(inp.field("replies", "[]") or "[]")
        if not isinstance(rep, list) or not all(isinstance(x, dict) for x in rep):
            raise ValueError
    except ValueError:
        raise BusinessError("'replies' must be a JSON array of objects: [{\"guest_id\":\"G001\",\"body\":\"...\",\"at_minute\":3}]", "BAD_REPLIES", 400)
    global _interp
    if _interp is None:
        _interp = build_interpreter(s)
    return run_simulation(data, name, rep, s, _interp)


@app.post("/api/uploads/validate", dependencies=[Depends(require_auth)])
async def validate_only(request: Request, core: Core = Depends(get_core)):
    data, name = need_upload(await read_input(request), core.settings.max_upload_bytes)
    res = runner.validate_upload(core, data, name)
    out = res.to_dict()
    if res.ok and res.event:
        old = get_event_by_code(core, res.event.event_code)
        if old is not None:
            out["warnings"].append({"code": "WILL_REPLACE_EVENT", "sheet": "Event", "row": 2, "column": "event_id",
                                    "message": f"An event with ID '{res.event.event_code}' already exists ({old.status}). "
                                               "Confirming will replace it with this upload."})
    out["host_email_hint"] = res.host_email_hint
    return out


def _flag(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")


@app.post("/api/events", dependencies=[Depends(require_auth)])
async def create_event(request: Request, core: Core = Depends(get_core)):
    """Upload -> validate -> create. Events are SIMULATED unless `live=true` (real email via the configured provider).
    `launch` defaults to true for simulated events; live events must be launched explicitly (`launch=true`)."""
    s = core.settings
    inp = await read_input(request)
    data, name = need_upload(inp, s.max_upload_bytes)
    launch, live, live_code = inp.field("launch"), inp.field("live"), inp.field("live_code")
    want_live = _flag(live) or s.default_live
    if want_live:
        if not s.live_available:
            raise BusinessError("Real email is not available on this deployment (provider credentials or LIVE_EMAIL_ENABLED missing).",
                                "LIVE_UNAVAILABLE", 409)
        if s.live_access_code and not hmac.compare_digest(live_code.encode(), s.live_access_code.encode()):
            raise BusinessError("The access code for real emails is missing or wrong.", "LIVE_CODE_INVALID", 403)
    do_launch = _flag(launch) if launch.strip() else (not want_live)
    out = runner.submit_upload(core, data, name, do_launch, live=want_live)
    if not out["created"]:
        return JSONResponse({"created": False, "validation": out["validation"], "host_notified": out["host_notified"],
                             "message": "File rejected. No invitations were sent.",
                             "error": {"code": "VALIDATION_FAILED", "message": "The workbook has errors; nothing was sent to anyone."}},
                            status_code=422)
    out["live"] = want_live
    return JSONResponse(out, status_code=201)


@app.get("/api/dashboard", dependencies=[Depends(require_auth)])
def dashboard(core: Core = Depends(get_core)):
    lazy_tick(core)
    evs = core.session.execute(select(Event).order_by(Event.id.desc())).scalars().all()
    sums = event_summaries(core, evs)
    return {
        "total_events": len(evs), "active_events": sum(1 for e in evs if e.status == "ACTIVE"),
        "completed_events": sum(1 for e in evs if e.status == "COMPLETED"),
        "draft_events": sum(1 for e in evs if e.status == "DRAFT"),
        "total_guests": sum(x["counts"]["invited"] for x in sums),
        "confirmed_attendance": sum(x["counts"]["headcount"] for x in sums),
        "pending_responses": sum(x["counts"]["pending"] for x in sums if x["status"] == "ACTIVE"),
        "waitlisted_guests": sum(x["counts"]["waitlisted"] for x in sums),
        "attention": [{"event_code": x["event_code"], "name": x["name"], "reasons": x["attention"]} for x in sums if x["attention"]],
        "events": sums,
    }


@app.get("/api/events", dependencies=[Depends(require_auth)])
def list_events(core: Core = Depends(get_core)):
    lazy_tick(core)
    return event_summaries(core, core.session.execute(select(Event).order_by(Event.id.desc())).scalars().all())


@app.get("/api/events/{code}", dependencies=[Depends(require_auth)])
def get_event(code: str, core: Core = Depends(get_core)):
    lazy_tick(core)
    return event_summary(core, _event_or_404(core, code))


@app.post("/api/events/{code}/launch", dependencies=[Depends(require_auth)])
def launch(code: str, core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    launch_event(core, ev.id)
    core.session.commit()
    from .services.scheduler import tick
    tick(core)
    return event_summary(core, _event_or_404(core, code))


@app.get("/api/events/{code}/guests", dependencies=[Depends(require_auth)])
def guests(code: str, q: str = Query(default="", max_length=100), status: str = Query(default="", max_length=30),
           core: Core = Depends(get_core)):
    lazy_tick(core)
    ev = _event_or_404(core, code)
    rows = core.session.execute(select(Guest).where(Guest.event_id == ev.id).order_by(Guest.row_order)).scalars().all()
    ql = q.strip().lower()
    out = [guest_row(g) for g in rows if (not ql or ql in g.name.lower() or ql in g.email or ql in g.guest_code.lower())
           and (not status or g.status == status.upper())]
    return {"event_code": ev.event_code, "total": len(rows), "guests": out}


@app.get("/api/events/{code}/guests/{guest_code}", dependencies=[Depends(require_auth)])
def guest_detail(code: str, guest_code: str, core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    g = core.session.execute(select(Guest).where(Guest.event_id == ev.id, func.lower(Guest.guest_code) == guest_code.lower())).scalar_one_or_none()
    if g is None:
        raise BusinessError("Guest not found", "NOT_FOUND", 404)
    msgs = core.session.execute(select(EmailMessage).where(EmailMessage.guest_id == g.id).order_by(EmailMessage.id)).scalars().all()
    from .models import RsvpResponse
    resp = core.session.execute(select(RsvpResponse).where(RsvpResponse.guest_id == g.id).order_by(RsvpResponse.id)).scalars().all()
    audit = core.session.execute(select(AuditLog).where(AuditLog.event_id == ev.id, AuditLog.guest_id == g.id).order_by(AuditLog.id)).scalars().all()
    return {"guest": guest_row(g),
            "emails": [email_row(m, g.guest_code) for m in msgs],
            "responses": [{"id": r.id, "received_at": iso(r.received_at), "interpreter": r.interpreter, "confidence": r.confidence,
                           "decision": r.decision, "extraction": r.extraction, "outcome": r.outcome} for r in resp],
            "audit": [audit_row(a) for a in audit]}


def email_row(m: EmailMessage, guest_code: str | None = None) -> dict:
    return {"id": m.id, "direction": m.direction, "kind": m.kind, "status": m.status, "provider": m.provider,
            "subject": m.subject, "body": m.body, "to": m.to_addr, "from": m.from_addr, "at": iso(m.created_at),
            "guest_code": guest_code, "note": m.note, "error": m.error, "match_method": m.match_method,
            "simulated": m.status == "SIMULATED"}


def audit_row(a: AuditLog) -> dict:
    return {"id": a.id, "at": iso(a.created_at), "actor": a.actor, "action": a.action, "guest_id": a.guest_id, "detail": a.detail}


@app.get("/api/events/{code}/emails", dependencies=[Depends(require_auth)])
def emails(code: str, kind: str = Query(default="", max_length=30), core: Core = Depends(get_core)):
    lazy_tick(core)
    ev = _event_or_404(core, code)
    q = select(EmailMessage, Guest.guest_code).join(Guest, Guest.id == EmailMessage.guest_id, isouter=True).where(EmailMessage.event_id == ev.id)
    if kind:
        q = q.where(EmailMessage.kind == kind.upper())
    rows = core.session.execute(q.order_by(EmailMessage.id.desc()).limit(1000)).all()
    jobs = core.session.execute(select(EmailJob.status, func.count()).where(EmailJob.event_id == ev.id).group_by(EmailJob.status)).all()
    return {"event_code": ev.event_code, "queue": {s: n for s, n in jobs},
            "emails": [email_row(m, gc) for m, gc in rows]}


@app.get("/api/events/{code}/audit", dependencies=[Depends(require_auth)])
def audit(code: str, limit: int = Query(default=300, ge=1, le=2000), core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    rows = core.session.execute(select(AuditLog).where(AuditLog.event_id == ev.id).order_by(AuditLog.id.desc()).limit(limit)).scalars().all()
    return {"entries": [audit_row(a) for a in rows]}


@app.get("/api/events/{code}/report", dependencies=[Depends(require_auth)])
def report(code: str, core: Core = Depends(get_core)):
    lazy_tick(core)
    ev = _event_or_404(core, code)
    if ev.status == "COMPLETED":
        stored = core.session.execute(select(EventReport).where(EventReport.event_id == ev.id)).scalar_one_or_none()
        # Always rebuilt from persisted rows; the stored copy is exactly what was emailed to the host.
        rep = build_report(core, ev)
        return {"final": True, "report": rep, "emailed_text": stored.text if stored else render_text(rep)}
    rep = build_report(core, ev)
    return {"final": False, "report": rep, "emailed_text": None,
            "note": "Provisional preview: the RSVP window is still open, so this is not the final headcount."}


@app.get("/api/events/{code}/report.csv", dependencies=[Depends(require_auth)])
def report_csv(code: str, core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    return Response(render_csv(build_report(core, ev)), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{ev.event_code}-final-report.csv"'})


@app.get("/api/events/{code}/report.txt", dependencies=[Depends(require_auth)])
def report_txt(code: str, core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    return PlainTextResponse(render_text(build_report(core, ev)),
                             headers={"Content-Disposition": f'attachment; filename="{ev.event_code}-final-headcount.txt"'})


class SimReply(BaseModel):
    guest_code: str = Field(min_length=1, max_length=40)
    body: str = Field(min_length=1, max_length=5000)


@app.post("/api/events/{code}/simulate-reply", dependencies=[Depends(require_auth)])
def simulate_reply(code: str, payload: SimReply, core: Core = Depends(get_core)):
    """Mock mode only: injects a guest reply through the exact same pipeline as a real inbound email."""
    ev = _event_or_404(core, code)
    if ev.email_mode != "mock":
        raise BusinessError("Simulated replies are only available for simulated (non-live) events.", "NOT_SIMULATION", 403)
    g = core.session.execute(select(Guest).where(Guest.event_id == ev.id, func.lower(Guest.guest_code) == payload.guest_code.lower())).scalar_one_or_none()
    if g is None:
        raise BusinessError("Guest not found", "NOT_FOUND", 404)
    m = runner.inbound_from_guest(core, ev.id, g.id, payload.body)
    return process_inbound(core, m)


class Advance(BaseModel):
    minutes: int = Field(ge=1, le=240)


@app.post("/api/events/{code}/advance-clock", dependencies=[Depends(require_auth)])
def advance(code: str, payload: Advance, core: Core = Depends(get_core)):
    ev = _event_or_404(core, code)
    res = runner.advance_clock(core, ev.id, payload.minutes)
    return {"tick": res, "event": event_summary(core, _event_or_404(core, code))}


# ---------------------------------------------------------------- integrations
class InboundPayload(BaseModel):
    message_id: str = Field(default="", max_length=400)
    from_addr: str = Field(alias="from", max_length=320)
    to: str = Field(default="", max_length=320)
    subject: str = Field(default="", max_length=1000)
    body: str = Field(default="", max_length=50000)
    in_reply_to: str = Field(default="", max_length=400)
    references: str = Field(default="", max_length=4000)
    date: datetime | None = None
    headers: dict = Field(default_factory=dict)


@app.post("/api/webhooks/inbound-email")
def inbound_webhook(payload: InboundPayload, x_webhook_secret: str = Header(default=""), core: Core = Depends(get_core)):
    """Provider webhook (SendGrid/Mailgun/Postmark/Graph relay ...). Requires INBOUND_WEBHOOK_SECRET."""
    secret = core.settings.inbound_webhook_secret
    if not secret:
        raise HTTPException(503, "Inbound webhook is disabled: INBOUND_WEBHOOK_SECRET is not configured")
    if not hmac.compare_digest(x_webhook_secret.encode(), secret.encode()):
        raise HTTPException(401, "Invalid webhook secret")
    d = payload.date
    if d is not None and d.tzinfo is not None:
        from datetime import timezone
        d = d.astimezone(timezone.utc).replace(tzinfo=None)
    m = InboundEmail(message_id=payload.message_id, from_addr=payload.from_addr.strip().lower(), to_addr=payload.to,
                     subject=payload.subject, body=payload.body, in_reply_to=payload.in_reply_to,
                     references=payload.references, date=d, headers=payload.headers)
    return process_inbound(core, m)


@app.post("/api/admin/purge-unrelated-mail")
def purge_unrelated_mail(authorization: str = Header(default=""), core: Core = Depends(get_core)):
    """Deletes stored inbound messages that matched no event (e.g. from an over-broad earlier poll). CRON_SECRET only."""
    secret = core.settings.cron_secret
    if not secret or not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Invalid or missing secret")
    from sqlalchemy import delete
    res = core.session.execute(delete(EmailMessage).where(EmailMessage.direction == "IN", EmailMessage.event_id.is_(None)))
    core.session.commit()
    return {"deleted": res.rowcount}


@app.get("/api/admin/inbox-check")
def inbox_check(authorization: str = Header(default=""), core: Core = Depends(get_core)):
    """Read-only diagnostic: which mails tied to live events does the poller see, and what would it do with them?"""
    secret = core.settings.cron_secret
    if not secret or not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Invalid or missing secret")
    if not core.settings.live_available:
        return {"live_available": False}
    evs = core.session.execute(select(Event).where(Event.email_mode == "live")).scalars().all()
    codes = [e.event_code for e in evs]
    known = {r[0] for r in core.session.execute(select(EmailMessage.message_id).where(EmailMessage.direction == "IN"))}
    adapter = core.adapter_for(None, True)
    if not hasattr(adapter, "inspect"):
        return {"codes": codes, "note": "provider has no inspect()"}
    try:
        seen = adapter.inspect(codes, known)
    except Exception as exc:       # noqa: BLE001
        return {"codes": codes, "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"codes": codes, "known_inbound": len(known), "messages": [
        {"labels": m["labels"], "subject": m["subject"][:80], "from": m["from"][:60], "verdict": m["verdict"]} for m in seen]}


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
def cron_tick(authorization: str = Header(default=""), core: Core = Depends(get_core)):
    """Called by Vercel Cron (sends 'Authorization: Bearer $CRON_SECRET') or any external scheduler."""
    secret = core.settings.cron_secret
    if secret:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
            raise HTTPException(401, "Invalid cron secret")
    elif core.settings.live_available:
        raise HTTPException(503, "CRON_SECRET must be configured when live email is enabled")
    return runner.run_cycle(core)


# ---------------------------------------------------------------- static UI (local / docker)
_public = Path(__file__).resolve().parent.parent / "public"
if _public.is_dir():
    app.mount("/", StaticFiles(directory=str(_public), html=True), name="ui")
