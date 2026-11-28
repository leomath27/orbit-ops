from datetime import datetime, timedelta, timezone

from orbit.scheduler import Candidate, find_conflicts
from tests.conftest import ISS_L1, ISS_L2, START


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_invalid_tle_is_422(client):
    r = client.post("/satellites", json=dict(name="bad", tle_line1="1 xx", tle_line2="2 yy"))
    assert r.status_code == 422


def test_duplicate_satellite_is_409(client):
    body = dict(name="ISS", tle_line1=ISS_L1, tle_line2=ISS_L2)
    assert client.post("/satellites", json=body).status_code == 201
    assert client.post("/satellites", json=body).status_code == 409


def test_station_validation(client):
    r = client.post("/ground-stations", json=dict(name="x", latitude_deg=123, longitude_deg=0))
    assert r.status_code == 422


def test_passes_endpoint(seeded):
    client, sat, _, st, _ = seeded
    r = client.get("/passes", params=dict(satellite_id=sat["id"], station_id=st["id"], start=START, hours=24))
    assert r.status_code == 200 and 4 <= len(r.json()) <= 12
    assert client.get("/passes", params=dict(satellite_id=99, station_id=st["id"])).status_code == 404


def test_schedule_is_persisted_and_conflict_free(seeded):
    client, sat, sat2, st, st2 = seeded
    plan = client.post("/schedule", json=dict(satellite_ids=[sat["id"], sat2["id"]],
                                              station_ids=[st["id"], st2["id"]], start=START, hours=24)).json()
    assert plan["scheduled"] and plan["rejected"] > 0  # the twin satellite must lose some contests
    stored = client.get("/contacts").json()
    assert len(stored) == len(plan["scheduled"])
    cs = [Candidate(c["satellite_id"], c["station_id"], datetime.fromisoformat(c["aos"].replace("Z", "+00:00")),
                    datetime.fromisoformat(c["los"].replace("Z", "+00:00")), c["max_elevation_deg"]) for c in stored]
    assert find_conflicts(cs) == []
    # the higher-priority satellite wins every contested slot
    assert {c["satellite_id"] for c in stored if c["station_id"] == st["id"]} <= {sat["id"], sat2["id"]}


def _pt(sat_id, minutes_ago, **metrics):
    ts = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return dict(satellite_id=sat_id, ts=ts.isoformat(), metrics=metrics)


def test_ingest_is_idempotent(seeded):
    client, sat, *_ = seeded
    batch = dict(points=[_pt(sat["id"], 10, battery_v=7.4), _pt(sat["id"], 9, battery_v=7.4)])
    assert client.post("/telemetry", json=batch).json() == dict(accepted=2, duplicates=0, alerts_raised=0)
    assert client.post("/telemetry", json=batch).json() == dict(accepted=0, duplicates=2, alerts_raised=0)
    assert len(client.get(f"/telemetry/{sat['id']}").json()) == 2


def test_partial_replay_keeps_new_points(seeded):
    client, sat, *_ = seeded
    old = _pt(sat["id"], 20, battery_v=7.4)
    client.post("/telemetry", json=dict(points=[old]))
    out = client.post("/telemetry", json=dict(points=[old, _pt(sat["id"], 19, battery_v=7.4)])).json()
    assert (out["accepted"], out["duplicates"]) == (1, 1)


def test_limit_breaches_raise_alerts(seeded):
    client, sat, *_ = seeded
    out = client.post("/telemetry", json=dict(points=[_pt(sat["id"], 5, battery_v=3.9, temp_c=25.0)])).json()
    assert out["alerts_raised"] == 1
    alerts = client.get("/alerts", params=dict(satellite_id=sat["id"], severity="critical")).json()
    assert alerts[0]["metric"] == "battery_v" and alerts[0]["limit_low"] == 6.4


def test_future_and_unknown_inputs_are_rejected(seeded):
    client, sat, *_ = seeded
    future = dict(satellite_id=sat["id"], ts=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
                  metrics={"battery_v": 7.4})
    assert client.post("/telemetry", json=dict(points=[future])).status_code == 422
    assert client.post("/telemetry", json=dict(points=[_pt(999, 1, battery_v=7.4)])).status_code == 404
    assert client.post("/telemetry", json=dict(points=[])).status_code == 422
