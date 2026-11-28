import random
from datetime import datetime, timedelta, timezone

from orbit.scheduler import Candidate, find_conflicts, plan_contacts

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


def cand(sat, st, start_min, dur_min=8, el=30.0, prio=1):
    a = T + timedelta(minutes=start_min)
    return Candidate(sat, st, a, a + timedelta(minutes=dur_min), el, prio)


def test_station_cannot_serve_two_satellites_at_once():
    acc, rej = plan_contacts([cand(1, 1, 0, el=40), cand(2, 1, 4, el=20)])
    assert [c.satellite_id for c in acc] == [1]
    assert rej[0][1] == "station busy"


def test_satellite_cannot_use_two_stations_at_once():
    acc, rej = plan_contacts([cand(1, 1, 0, el=40), cand(1, 2, 3, el=20)])
    assert len(acc) == 1 and rej[0][1] == "satellite already in contact"


def test_guard_time_separates_back_to_back_contacts():
    a, b = cand(1, 1, 0, 8), cand(2, 1, 8.5, 8)  # 30 s gap < 60 s guard
    assert len(plan_contacts([a, b], guard_s=60)[0]) == 1
    assert len(plan_contacts([a, b], guard_s=10)[0]) == 2


def test_priority_beats_elevation():
    acc, _ = plan_contacts([cand(1, 1, 0, el=80, prio=1), cand(2, 1, 2, el=15, prio=5)])
    assert acc[0].satellite_id == 2


def test_random_plans_are_conflict_free_and_maximal():
    rng = random.Random(7)
    for _ in range(300):
        cands = [cand(rng.randint(1, 4), rng.randint(1, 3), rng.uniform(0, 240), rng.uniform(2, 12),
                      rng.uniform(5, 90), rng.randint(1, 3)) for _ in range(rng.randint(1, 40))]
        acc, rej = plan_contacts(cands)
        assert find_conflicts(acc) == []
        assert len(acc) + len(rej) == len(cands)
        for r, _ in rej:  # maximal: each rejected pass really does clash with an accepted one
            assert find_conflicts(acc + [r]) != []
