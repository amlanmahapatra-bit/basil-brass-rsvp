"""Email copy. Every subject starts with the event ID, e.g. '[EV-01] ...'."""
from __future__ import annotations
from ..clock import to_ist_str


def _s(text: str) -> str:
    return " ".join(str(text).split())      # strips CR/LF so names can never inject headers


def invitation(ev, g) -> tuple[str, str]:
    subject = f"[{ev.event_code}] Invitation to {_s(ev.name)}"
    body = f"""Dear {_s(g.name)},

You are invited to {_s(ev.name)}.

Please reply to this email, in your own words, and let us know:

  1. Are you attending?
  2. Are you bringing anyone? If so, how many people?
  3. Do you have any dietary requirements?

For example: "Yes, I'll be there with my wife - we are both vegetarian."

Please reply by {to_ist_str(ev.closes_at)}. If you cannot attend, a short reply saying so is just as helpful.

Warm regards,
Basil & Brass Events
"""
    return subject, body


def reminder(ev, g, n: int) -> tuple[str, str]:
    subject = f"[{ev.event_code}] Reminder: please RSVP to {_s(ev.name)}"
    body = f"""Dear {_s(g.name)},

This is a gentle reminder (reminder {n} of 2): we have not yet received your reply about {_s(ev.name)}.

Please reply to this email and tell us:

  1. Are you attending?
  2. Are you bringing anyone? If so, how many people?
  3. Do you have any dietary requirements?

The RSVP window closes at {to_ist_str(ev.closes_at)}.

Warm regards,
Basil & Brass Events
"""
    return subject, body


def clarification(ev, g) -> tuple[str, str]:
    subject = f"[{ev.event_code}] Please confirm your attendance"
    body = f"""Thank you for your response.

Could you please confirm whether you will be attending the event?

Please also confirm whether you will be bringing anyone and whether you have any dietary requirements.

Warm regards,
Basil & Brass Events
"""
    return subject, body


def waitlist(ev, g) -> tuple[str, str]:
    subject = f"[{ev.event_code}] You are on the waitlist for {_s(ev.name)}"
    size = g.party_size
    who = "your party of %d" % size if size > 1 else "you"
    body = f"""Dear {_s(g.name)},

Thank you for your reply. Unfortunately {_s(ev.name)} has reached its venue capacity, so we are not able to confirm a seat for {who}.

You have been placed on the waitlist. This means you are NOT currently confirmed. If a seat becomes available, the host will contact you directly.

We are sorry we cannot offer you a seat at this time.

Warm regards,
Basil & Brass Events
"""
    return subject, body


def escalation(ev, g, reason: str) -> tuple[str, str]:
    subject = f"[{ev.event_code}] ESCALATION [{g.guest_code}]"
    body = f"""VIP escalation for {_s(ev.name)} ({ev.event_code})

Guest ID : {g.guest_code}
Name     : {_s(g.name)}
Email    : {g.email}

{reason}

The RSVP window closed at {to_ist_str(ev.closes_at)}. This VIP is NOT counted in the final headcount.
Whether to hold a seat for them is your decision as host.
"""
    return subject, body


def validation_failure(event_code: str, filename: str, errors: list[dict]) -> tuple[str, str]:
    code = event_code or "NO-EVENT-ID"
    subject = f"[{code}] Guest list could not be processed"
    lines = "\n".join(f"  - {_loc(e)}{e['message']}" for e in errors)
    body = f"""Your uploaded file "{_s(filename)}" could not be processed, so NO invitations have been sent to any guest.

Please correct the following problems and upload the file again:

{lines}

Warm regards,
Basil & Brass Events
"""
    return subject, body


def _loc(e: dict) -> str:
    parts = []
    if e.get("sheet"):
        parts.append(e["sheet"])
    if e.get("row"):
        parts.append(f"row {e['row']}")
    return f"[{', '.join(parts)}] " if parts else ""
