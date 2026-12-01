"""Deterministic seat allocation (pure function; no I/O, no LLM).

Policy (see docs/DECISIONS.md, items 1-2; PROPOSED defaults awaiting owner approval):
  * Priority order: all VIPs first, then non-VIPs. Within each tier, ascending original reply
    timestamp (ties: earlier message id, then guest code).
  * A party (guest + plus-ones) is never split. If the whole party does not fit in the seats that
    remain, the whole party is waitlisted - this applies to VIPs too.
  * Allocation continues down the list ("skip and continue"): a later, smaller party that does fit
    still receives seats. Seats are never knowingly left empty while a fitting party is waiting.
  * Total seated can never exceed capacity (invariant asserted on every call).
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Party:
    guest_id: int
    guest_code: str
    is_vip: bool
    party_size: int
    order_ts: datetime
    order_seq: int = 0


@dataclass
class Allocation:
    seated: list[Party]
    waitlisted: list[tuple[Party, str]]
    used: int
    capacity: int


def sort_key(p: Party):
    return (0 if p.is_vip else 1, p.order_ts, p.order_seq, p.guest_code)


def allocate(parties: list[Party], capacity: int) -> Allocation:
    remaining = capacity
    seated: list[Party] = []
    waitlisted: list[tuple[Party, str]] = []
    for p in sorted(parties, key=sort_key):
        if p.party_size < 1:
            continue
        if p.party_size > capacity:
            waitlisted.append((p, f"Party of {p.party_size} exceeds the total venue capacity of {capacity}."))
        elif p.party_size <= remaining:
            seated.append(p)
            remaining -= p.party_size
        else:
            who = "VIP" if p.is_vip else "guest"
            waitlisted.append((p, f"Party of {p.party_size} does not fit in the {remaining} seat(s) left when this {who}'s "
                                  f"turn came (parties are not split)."))
    used = capacity - remaining
    assert used <= capacity, "capacity invariant violated"
    return Allocation(seated, waitlisted, used, capacity)
