"""Contact planning: pick a conflict-free set of passes across stations and satellites."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Candidate:
    satellite_id: int
    station_id: int
    aos: datetime
    los: datetime
    max_elevation_deg: float
    priority: int = 1


def _overlaps(a: Candidate, b: Candidate, guard: timedelta) -> bool:
    return a.aos < b.los + guard and b.aos < a.los + guard


def plan_contacts(candidates: list[Candidate], guard_s: float = 60.0):
    """Greedy plan: highest priority, then highest elevation, then earliest.

    Constraints: a station serves one satellite at a time, a satellite talks to one
    station at a time, and `guard_s` of turnaround separates consecutive contacts on
    the same station. Returns (accepted, rejected-with-reason).
    """
    guard = timedelta(seconds=guard_s)
    accepted: list[Candidate] = []
    rejected: list[tuple[Candidate, str]] = []
    ordered = sorted(candidates, key=lambda c: (-c.priority, -c.max_elevation_deg, c.aos))
    for cand in ordered:
        reason = None
        for kept in accepted:
            if kept.station_id == cand.station_id and _overlaps(cand, kept, guard):
                reason = "station busy"
                break
            if kept.satellite_id == cand.satellite_id and _overlaps(cand, kept, timedelta(0)):
                reason = "satellite already in contact"
                break
        if reason:
            rejected.append((cand, reason))
        else:
            accepted.append(cand)
    accepted.sort(key=lambda c: (c.aos, c.station_id))
    return accepted, rejected


def find_conflicts(contacts: list[Candidate], guard_s: float = 60.0) -> list[tuple[Candidate, Candidate]]:
    """Independent checker used by tests: every pair that violates a constraint."""
    guard = timedelta(seconds=guard_s)
    bad = []
    for i, a in enumerate(contacts):
        for b in contacts[i + 1:]:
            if (a.station_id == b.station_id and _overlaps(a, b, guard)) or (
                a.satellite_id == b.satellite_id and _overlaps(a, b, timedelta(0))
            ):
                bad.append((a, b))
    return bad
