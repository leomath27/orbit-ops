from datetime import datetime, timezone

import pytest

from orbit.propagate import parse_tle, tle_age_days
from tests.conftest import ISS_L1, ISS_L2, START

EPOCH_DAY = datetime(2019, 12, 9, 16, 38, 29, tzinfo=timezone.utc)  # TLE epoch: 2019 day 343.69339541


def test_age_is_near_zero_at_epoch():
    assert tle_age_days(parse_tle(ISS_L1, ISS_L2), EPOCH_DAY) == pytest.approx(0.0, abs=0.01)


def test_age_grows_one_day_per_day():
    sat = parse_tle(ISS_L1, ISS_L2)
    later = datetime(2019, 12, 19, 16, 38, 29, tzinfo=timezone.utc)
    assert tle_age_days(sat, later) == pytest.approx(10.0, abs=0.01)


def test_passes_report_the_tle_age(seeded):
    client, sat, _, st, _ = seeded
    passes = client.get("/passes", params=dict(satellite_id=sat["id"], station_id=st["id"],
                                               start=START, hours=24)).json()
    assert passes and all(0.0 < p["tle_age_days"] < 1.0 for p in passes)


def test_schedule_skips_stale_satellites(seeded):
    client, sat, sat2, st, _ = seeded
    plan = client.post("/schedule", json=dict(satellite_ids=[sat["id"], sat2["id"]], station_ids=[st["id"]],
                                              start="2020-03-01T00:00:00Z", hours=24)).json()
    assert plan["scheduled"] == [] and sorted(plan["stale_satellites"]) == sorted([sat["id"], sat2["id"]])


def test_max_age_is_configurable(seeded):
    client, sat, _, st, _ = seeded
    body = dict(satellite_ids=[sat["id"]], station_ids=[st["id"]], start="2019-12-30T00:00:00Z", hours=24)
    assert client.post("/schedule", json=dict(body, max_tle_age_days=10)).json()["stale_satellites"] == [sat["id"]]
    assert client.post("/schedule", json=dict(body, max_tle_age_days=60)).json()["stale_satellites"] == []
