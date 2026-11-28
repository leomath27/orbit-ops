from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from orbit.propagate import (STEP_S, WGS84_A_KM, elevations_deg, find_passes, parse_tle,
                             station_ecef_km)
from tests.conftest import ISS_L1, ISS_L2

T0 = datetime(2019, 12, 10, tzinfo=timezone.utc)
OTTAWA = (45.4215, -75.6972, 70)


@pytest.fixture(scope="module")
def sat():
    return parse_tle(ISS_L1, ISS_L2)


def test_station_ecef_known_points():
    assert station_ecef_km(0, 0, 0) == pytest.approx([WGS84_A_KM, 0, 0], abs=1e-6)
    assert station_ecef_km(90, 0, 0)[2] == pytest.approx(6356.752, abs=1e-2)  # polar radius


def test_bad_tle_rejected():
    with pytest.raises(ValueError):
        parse_tle("not a tle", ISS_L2)


def test_elevation_is_bounded(sat):
    el = elevations_deg(sat, *OTTAWA, T0, 8640)
    assert el.min() >= -90 and el.max() <= 90


def test_iss_passes_over_ottawa_are_plausible(sat):
    passes = find_passes(sat, *OTTAWA, T0, 24, min_elevation_deg=10)
    assert 4 <= len(passes) <= 8  # a 51.6 deg orbit gives a handful of usable passes per day
    for p in passes:
        assert p.max_elevation_deg >= 10
        assert 60 <= p.duration_s <= 900  # LEO passes last minutes, never hours
    for a, b in zip(passes, passes[1:]):
        assert a.los < b.aos  # sorted and non-overlapping


def test_pass_edges_sit_on_the_elevation_mask(sat):
    mask = 10.0
    p = find_passes(sat, *OTTAWA, T0, 24, min_elevation_deg=mask)[1]
    e = elevations_deg(sat, *OTTAWA, p.aos - timedelta(seconds=1), 3, step_s=1.0)  # 1 s steps around AOS
    assert e[0] < mask <= e[-1] + 0.5


def test_raising_the_mask_never_adds_time(sat):
    low = find_passes(sat, *OTTAWA, T0, 24, min_elevation_deg=5)
    high = find_passes(sat, *OTTAWA, T0, 24, min_elevation_deg=30)
    assert len(high) <= len(low)
    assert sum(p.duration_s for p in high) < sum(p.duration_s for p in low)


def test_pass_in_progress_at_window_start_is_clipped(sat):
    p = find_passes(sat, *OTTAWA, T0, 24, min_elevation_deg=10)[1]
    mid = p.aos + (p.los - p.aos) / 2
    clipped = find_passes(sat, *OTTAWA, mid, 1, min_elevation_deg=10)[0]
    assert clipped.aos == mid


def test_step_constant_is_fine_enough_for_leo():
    assert STEP_S <= 10  # a ~7 km/s satellite moves < 80 km between samples
