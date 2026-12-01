"""Reports are always built from persisted database rows - never from frontend state."""
from __future__ import annotations
import csv
import io
from sqlalchemy import select
from ..clock import to_ist_str
from ..models import Event, Guest, VipEscalation, EmailMessage, WaitlistRecord, EventReport
from .core import Core

FINAL_STATES = {"CONFIRMED": "ATTENDING", "ATTENDING": "ATTENDING", "DECLINED": "DECLINED", "WAITLISTED": "WAITLISTED"}


def report_status(raw: str) -> str:
    return FINAL_STATES.get(raw, "NO_REPLY")


def build_report(core: Core, ev: Event) -> dict:
    s = core.session
    guests = s.execute(select(Guest).where(Guest.event_id == ev.id).order_by(Guest.row_order)).scalars().all()
    provisional = ev.status != "COMPLETED"
    lines, diet_counts, diet_detail = [], {}, []
    tot = {"headcount": 0, "attending_guests": 0, "additional_attendees": 0, "declined": 0, "waitlisted": 0, "no_reply": 0}
    for g in guests:
        rs = report_status(g.status)
        size = g.party_size if rs == "ATTENDING" else 0
        lines.append({"guest_code": g.guest_code, "name": g.name, "email": g.email, "vip": g.is_vip, "status": rs,
                      "raw_status": g.status, "party_size": size, "plus_ones": g.plus_ones if rs == "ATTENDING" else 0,
                      "do_not_contact": g.do_not_contact, "reason": g.status_reason or g.waitlist_reason})
        if rs == "ATTENDING":
            tot["headcount"] += size
            tot["attending_guests"] += 1
            tot["additional_attendees"] += g.plus_ones
            reqs = []
            for d in g.dietary:
                n = g.party_size if d.persons is None else min(d.persons, g.party_size)
                diet_counts[d.label] = diet_counts.get(d.label, 0) + n
                reqs.append({"label": d.label, "persons": n, "raw": d.raw_text})
            if reqs:
                diet_detail.append({"guest_code": g.guest_code, "name": g.name, "party_size": size, "requirements": reqs})
        elif rs == "DECLINED":
            tot["declined"] += 1
        elif rs == "WAITLISTED":
            tot["waitlisted"] += 1
        else:
            tot["no_reply"] += 1
    esc = s.execute(select(VipEscalation, Guest).join(Guest, Guest.id == VipEscalation.guest_id)
                    .where(VipEscalation.event_id == ev.id).order_by(Guest.row_order)).all()
    wl = [l for l in lines if l["status"] == "WAITLISTED"]
    late = s.execute(select(EmailMessage, Guest).join(Guest, Guest.id == EmailMessage.guest_id, isouter=True)
                     .where(EmailMessage.event_id == ev.id, EmailMessage.status == "LATE").order_by(EmailMessage.id)).all()
    cap = ev.venue_capacity
    out = {
        "event": {"id": ev.id, "event_code": ev.event_code, "name": ev.name, "venue_capacity": cap,
                  "host_email": ev.host_email, "status": ev.status, "closes_at": ev.closes_at.isoformat() if ev.closes_at else None,
                  "closes_at_ist": to_ist_str(ev.closes_at)},
        "provisional": provisional, "lines": lines, "totals": tot,
        "capacity": {"capacity": cap, "used": tot["headcount"], "utilisation_pct": round(100 * tot["headcount"] / cap, 1) if cap else 0,
                     "seats_left": cap - tot["headcount"]},
        "dietary_counts": dict(sorted(diet_counts.items())), "dietary_detail": diet_detail,
        "vip_escalations": [{"guest_code": g.guest_code, "name": g.name, "reason": e.reason} for e, g in esc],
        "vip_waitlisted": [{"guest_code": l["guest_code"], "name": l["name"], "reason": l["reason"]} for l in wl if l["vip"]],
        "waitlist": [{"guest_code": l["guest_code"], "name": l["name"], "vip": l["vip"], "reason": l["reason"]} for l in wl],
        "late_replies": [{"guest_code": g.guest_code if g else "?", "from": m.from_addr, "received_at": m.created_at.isoformat(),
                          "note": m.note} for m, g in late],
    }
    assert tot["headcount"] <= cap, "capacity invariant violated in report"
    return out


def render_text(rep: dict) -> str:
    ev, t = rep["event"], rep["totals"]
    L = [f"Final headcount for {ev['name']} ({ev['event_code']}). The RSVP window closed at {ev['closes_at_ist']}.", ""]
    for l in rep["lines"]:
        L.append(f"{l['guest_code']} | {l['status']} | {l['party_size']}")
    L += ["", f"Total confirmed headcount (including plus-ones): {t['headcount']}",
          f"Total attending guests: {t['attending_guests']}",
          f"Total additional attendees (plus-ones): {t['additional_attendees']}",
          f"Total declined: {t['declined']}", f"Total waitlisted: {t['waitlisted']}", f"Total no-reply: {t['no_reply']}",
          f"Venue capacity: {rep['capacity']['capacity']} (utilisation {rep['capacity']['utilisation_pct']}%)", "",
          "Dietary requirements (confirmed attendees only):"]
    L += [f"  {k}: {v}" for k, v in rep["dietary_counts"].items()] or ["  None reported"]
    L += ["", "VIP escalations:"]
    L += [f"  {e['guest_code']} | {e['name']} | {e['reason']}" for e in rep["vip_escalations"]] or ["  None"]
    if rep["vip_waitlisted"]:
        L += ["", "VIPs on the waitlist (party did not fit; your decision):"]
        L += [f"  {w['guest_code']} | {w['name']} | {w['reason']}" for w in rep["vip_waitlisted"]]
    L += ["", "Detail by guest:"]
    for l in rep["lines"]:
        extra = f" - {l['reason']}" if l["reason"] and l["status"] != "ATTENDING" else ""
        vip = " [VIP]" if l["vip"] else ""
        L.append(f"  {l['guest_code']} - {l['name']}{vip} - {l['raw_status']}{extra}")
    if rep["dietary_detail"]:
        L += ["", "Dietary detail by guest:"]
        for d in rep["dietary_detail"]:
            L.append(f"  {d['guest_code']} - {d['name']} (party of {d['party_size']}): " +
                     "; ".join(f"{r['label']} x{r['persons']}" for r in d["requirements"]))
    if rep["late_replies"]:
        L += ["", "Replies received after the window closed (NOT counted):"]
        L += [f"  {r['guest_code']} - {r['from']} - {r['received_at']}" for r in rep["late_replies"]]
    L += ["", "Note: this email was sent to the host only. Basil & Brass systems never contact the caterer."]
    return "\n".join(L) + "\n"


def _safe(v) -> str:
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v      # CSV/Excel formula-injection guard


def render_csv(rep: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["guest_id", "name", "email", "vip", "final_status", "party_size", "plus_ones", "detail_status", "dietary"])
    diet = {d["guest_code"]: "; ".join(f"{r['label']} x{r['persons']}" for r in d["requirements"]) for d in rep["dietary_detail"]}
    for l in rep["lines"]:
        w.writerow([_safe(l["guest_code"]), _safe(l["name"]), _safe(l["email"]), "Yes" if l["vip"] else "No", l["status"],
                    l["party_size"], l["plus_ones"], l["raw_status"], _safe(diet.get(l["guest_code"], ""))])
    return buf.getvalue()
