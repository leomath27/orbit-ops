"""Pass prediction: SGP4 propagation -> ground-station elevation -> contact windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sgp4.api import WGS72, Satrec, jday

from .timeutil import as_utc

WGS84_A_KM = 6378.137
WGS84_F = 1 / 298.257223563
WGS84_E2 = WGS84_F * (2 - WGS84_F)
STEP_S = 10.0


@dataclass(frozen=True)
class Pass:
    aos: datetime  # acquisition of signal (rises above the elevation mask)
    los: datetime  # loss of signal
    max_elevation_deg: float

    @property
    def duration_s(self) -> float:
        return (self.los - self.aos).total_seconds()


def parse_tle(line1: str, line2: str) -> Satrec:
    if not (line1.startswith("1 ") and line2.startswith("2 ")):
        raise ValueError("TLE lines must start with '1 ' and '2 '")
    sat = Satrec.twoline2rv(line1, line2, WGS72)
    if sat.error != 0:
        raise ValueError(f"invalid TLE (sgp4 error {sat.error})")
    return sat


def tle_age_days(sat: Satrec, at: datetime) -> float:
    """Days between the TLE epoch and `at` (positive when the TLE is older than `at`)."""
    at = as_utc(at)
    jd_at, fr_at = jday(at.year, at.month, at.day, at.hour, at.minute, at.second + at.microsecond / 1e6)
    return (jd_at - sat.jdsatepoch) + (fr_at - sat.jdsatepochF)


def station_ecef_km(lat_deg: float, lon_deg: float, alt_m: float) -> np.ndarray:
    lat, lon, h = np.radians(lat_deg), np.radians(lon_deg), alt_m / 1000.0
    n = WGS84_A_KM / np.sqrt(1 - WGS84_E2 * np.sin(lat) ** 2)
    return np.array(
        [
            (n + h) * np.cos(lat) * np.cos(lon),
            (n + h) * np.cos(lat) * np.sin(lon),
            (n * (1 - WGS84_E2) + h) * np.sin(lat),
        ]
    )


def gmst_rad(jd_ut1: np.ndarray) -> np.ndarray:
    t = (jd_ut1 - 2451545.0) / 36525.0
    sec = 67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t**2 - 6.2e-6 * t**3
    return np.mod(sec, 86400.0) * (2 * np.pi / 86400.0)


def elevations_deg(sat: Satrec, lat_deg: float, lon_deg: float, alt_m: float,
                   start: datetime, n_steps: int, step_s: float = STEP_S) -> np.ndarray:
    """Elevation of `sat` above the station horizon at start + k*step_s."""
    start = as_utc(start)
    jd0, fr0 = jday(start.year, start.month, start.day, start.hour, start.minute,
                    start.second + start.microsecond / 1e6)
    offs = np.arange(n_steps) * step_s / 86400.0
    jd = np.full(n_steps, jd0)
    fr = fr0 + offs
    err, r_teme, _ = sat.sgp4_array(jd, fr)
    if np.any(err != 0):
        raise ValueError("SGP4 propagation failed (TLE too old for this window?)")
    g = gmst_rad(jd + fr)
    c, s = np.cos(g), np.sin(g)
    x = r_teme[:, 0] * c + r_teme[:, 1] * s
    y = -r_teme[:, 0] * s + r_teme[:, 1] * c
    rho = np.column_stack([x, y, r_teme[:, 2]]) - station_ecef_km(lat_deg, lon_deg, alt_m)
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    up = (np.cos(lat) * np.cos(lon) * rho[:, 0] + np.cos(lat) * np.sin(lon) * rho[:, 1]
          + np.sin(lat) * rho[:, 2])
    return np.degrees(np.arcsin(np.clip(up / np.linalg.norm(rho, axis=1), -1, 1)))


def _crossing(t0: float, e0: float, t1: float, e1: float, mask: float) -> float:
    """Linear interpolation of the time at which elevation equals the mask."""
    return t0 if e1 == e0 else t0 + (mask - e0) * (t1 - t0) / (e1 - e0)


def find_passes(sat: Satrec, lat_deg: float, lon_deg: float, alt_m: float,
                start: datetime, hours: float, min_elevation_deg: float = 5.0) -> list[Pass]:
    start = as_utc(start)
    n = int(hours * 3600 / STEP_S) + 1
    el = elevations_deg(sat, lat_deg, lon_deg, alt_m, start, n)
    above = el >= min_elevation_deg
    passes: list[Pass] = []
    i = 0
    while i < n:
        if not above[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and above[j + 1]:
            j += 1
        t_aos = 0.0 if i == 0 else _crossing((i - 1) * STEP_S, el[i - 1], i * STEP_S, el[i], min_elevation_deg)
        t_los = j * STEP_S if j == n - 1 else _crossing(j * STEP_S, el[j], (j + 1) * STEP_S, el[j + 1], min_elevation_deg)
        passes.append(Pass(start + timedelta(seconds=t_aos), start + timedelta(seconds=t_los),
                           float(el[i:j + 1].max())))
        i = j + 1
    return passes
