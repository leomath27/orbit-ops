import pytest
from fastapi.testclient import TestClient

from orbit.api import create_app

# Public ISS element set used throughout the sgp4 documentation.
ISS_L1 = "1 25544U 98067A   19343.69339541  .00001764  00000-0  38792-4 0  9991"
ISS_L2 = "2 25544  51.6439 211.2001 0007417  17.6667  85.6398 15.50103472202482"
OTTAWA = dict(name="Ottawa", latitude_deg=45.4215, longitude_deg=-75.6972, altitude_m=70)
START = "2019-12-10T00:00:00Z"


@pytest.fixture()
def client():
    return TestClient(create_app("sqlite:///:memory:"))


@pytest.fixture()
def seeded(client):
    sat = client.post("/satellites", json=dict(name="ISS", tle_line1=ISS_L1, tle_line2=ISS_L2, priority=2)).json()
    sat2 = client.post("/satellites", json=dict(name="ISS-copy", tle_line1=ISS_L1, tle_line2=ISS_L2, priority=1)).json()
    st = client.post("/ground-stations", json=OTTAWA).json()
    st2 = client.post("/ground-stations", json=dict(name="Iqaluit", latitude_deg=63.7467, longitude_deg=-68.5170,
                                                   altitude_m=20, min_elevation_deg=5)).json()
    return client, sat, sat2, st, st2
