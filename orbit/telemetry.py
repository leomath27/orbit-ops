"""Telemetry limit checking (red/yellow limits per metric)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Limit:
    low: float | None = None
    high: float | None = None
    critical_margin: float = 0.25  # fraction of the band width beyond which a breach is critical


DEFAULT_LIMITS: dict[str, Limit] = {
    "battery_v": Limit(low=6.4, high=8.4),
    "temp_c": Limit(low=-20.0, high=60.0),
    "sun_angle_deg": Limit(low=0.0, high=90.0),
}


def check(metric: str, value: float, limits: dict[str, Limit] = DEFAULT_LIMITS):
    """Return (severity, low, high) if `value` breaches the limit, else None."""
    lim = limits.get(metric)
    if lim is None:
        return None
    below = lim.low is not None and value < lim.low
    above = lim.high is not None and value > lim.high
    if not (below or above):
        return None
    span = (lim.high - lim.low) if lim.low is not None and lim.high is not None else abs(value) or 1.0
    overshoot = (lim.low - value) if below else (value - lim.high)
    severity = "critical" if overshoot > lim.critical_margin * span else "warning"
    return severity, lim.low, lim.high
