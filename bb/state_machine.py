"""RSVP state machine. Every status change in the system goes through `transition`."""
from __future__ import annotations

INVITED, ATTENDING, DECLINED, MAYBE = "INVITED", "ATTENDING", "DECLINED", "MAYBE"
CLARIFICATION_PENDING, NO_REPLY, WAITLISTED, CONFIRMED = "CLARIFICATION_PENDING", "NO_REPLY", "WAITLISTED", "CONFIRMED"

ALL_STATES = {INVITED, ATTENDING, DECLINED, MAYBE, CLARIFICATION_PENDING, NO_REPLY, WAITLISTED, CONFIRMED}

# While the RSVP window is open guests may correct themselves (e.g. DECLINED -> ATTENDING), so only the
# post-close states CONFIRMED / final WAITLISTED / final DECLINED / final NO_REPLY are terminal.
ALLOWED: dict[str, set[str]] = {
    INVITED: {ATTENDING, DECLINED, MAYBE, NO_REPLY},
    MAYBE: {ATTENDING, DECLINED, CLARIFICATION_PENDING, NO_REPLY},
    CLARIFICATION_PENDING: {ATTENDING, DECLINED, NO_REPLY},
    NO_REPLY: {ATTENDING, DECLINED},
    ATTENDING: {WAITLISTED, CONFIRMED, DECLINED},
    WAITLISTED: {ATTENDING, CONFIRMED, DECLINED},
    DECLINED: {ATTENDING},
    CONFIRMED: set(),
}


class InvalidTransition(Exception):
    pass


def can_transition(old: str, new: str) -> bool:
    return old == new or new in ALLOWED.get(old, set())


def check(old: str, new: str) -> None:
    if old not in ALL_STATES or new not in ALL_STATES:
        raise InvalidTransition(f"Unknown state in {old} -> {new}")
    if not can_transition(old, new):
        raise InvalidTransition(f"Invalid RSVP transition {old} -> {new}")
