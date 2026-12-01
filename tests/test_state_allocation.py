import random
from datetime import datetime, timedelta
import pytest
from bb import state_machine as sm
from bb.allocation import Party, allocate

T = datetime(2026, 1, 1)


def P(i, vip, size, minute, seq=0):
    return Party(i, f"G{i:03d}", vip, size, T + timedelta(minutes=minute), seq)


def test_valid_and_invalid_transitions():
    sm.check("INVITED", "ATTENDING")
    sm.check("MAYBE", "CLARIFICATION_PENDING")
    sm.check("ATTENDING", "WAITLISTED")
    for old, new in [("CONFIRMED", "DECLINED"), ("INVITED", "CONFIRMED"), ("INVITED", "WAITLISTED"),
                     ("DECLINED", "WAITLISTED"), ("NO_REPLY", "CONFIRMED"), ("CLARIFICATION_PENDING", "MAYBE")]:
        with pytest.raises(sm.InvalidTransition):
            sm.check(old, new)
    with pytest.raises(sm.InvalidTransition):
        sm.check("INVITED", "BOGUS")


def test_vip_first_then_reply_order():
    a = allocate([P(1, False, 1, 1), P(2, True, 1, 9), P(3, False, 1, 2)], capacity=2)
    assert [p.guest_code for p in a.seated] == ["G002", "G001"]
    assert [p.guest_code for p, _ in a.waitlisted] == ["G003"]


def test_party_not_split_and_skip_continue():
    a = allocate([P(1, False, 3, 1), P(2, False, 2, 2), P(3, False, 1, 3)], capacity=4)
    # G1 (3) fits, G2 (2) does not fit in the 1 left -> whole party waitlisted, G3 (1) still gets the last seat
    assert [p.guest_code for p in a.seated] == ["G001", "G003"]
    assert [p.guest_code for p, _ in a.waitlisted] == ["G002"] and a.used == 4


def test_vip_party_too_big_is_waitlisted_whole():
    a = allocate([P(1, False, 2, 1), P(2, True, 3, 2)], capacity=4)
    assert [p.guest_code for p in a.seated] == ["G002"] or [p.guest_code for p in a.seated] == ["G002"]
    a = allocate([P(1, True, 2, 1), P(2, True, 3, 2)], capacity=4)
    assert [p.guest_code for p in a.seated] == ["G001"] and a.waitlisted[0][0].guest_code == "G002"


def test_party_larger_than_venue_can_never_fit():
    a = allocate([P(1, True, 10, 1)], capacity=5)
    assert not a.seated and "exceeds the total venue capacity" in a.waitlisted[0][1]


def test_24_capacity_never_exceeded_property():
    rnd = random.Random(7)
    for _ in range(500):
        cap = rnd.randint(1, 40)
        ps = [P(i, rnd.random() < .2, rnd.randint(1, 6), rnd.randint(0, 50), i) for i in range(rnd.randint(0, 40))]
        a = allocate(ps, cap)
        assert sum(p.party_size for p in a.seated) <= cap
        assert len(a.seated) + len(a.waitlisted) == len(ps)
        # fairness: nobody waitlisted could have fit in the seats left at the end
        left = cap - a.used
        assert all(p.party_size > left for p, _ in a.waitlisted)


def test_ties_are_deterministic():
    ps = [P(2, False, 1, 5, 2), P(1, False, 1, 5, 1)]
    assert [p.guest_code for p in allocate(ps, 1).seated] == ["G001"]
