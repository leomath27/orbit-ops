"""Bench configuration: which physical channel feeds which telemetry metric, and how to scale it."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ChannelMap:
    metric: str
    daqmx: str | None = None          # physical channel, e.g. "cDAQ1Mod1/ai0"
    kind: str = "voltage"             # "voltage" or "thermocouple"
    tc_type: str = "K"
    min_val: float = -10.0
    max_val: float = 10.0
    flexlogger: str | None = None     # FlexLogger channel name
    gain: float = 1.0                 # metric = gain * raw + offset (voltage divider, shunt, ...)
    offset: float = 0.0

    def scale(self, raw: float) -> float:
        return self.gain * raw + self.offset


@dataclass(frozen=True)
class BenchConfig:
    satellite_id: int
    channels: tuple[ChannelMap, ...]
    period_s: float = 1.0
    batch_size: int = 10
    faults: tuple[dict, ...] = field(default_factory=tuple)   # simulator only

    @classmethod
    def load(cls, path: str | Path) -> "BenchConfig":
        d = json.loads(Path(path).read_text())
        chans = tuple(ChannelMap(metric=m, **spec) for m, spec in d["channels"].items())
        if not chans:
            raise ValueError("config has no channels")
        if d.get("period_s", 1.0) <= 0 or d.get("batch_size", 10) < 1:
            raise ValueError("period_s must be > 0 and batch_size >= 1")
        return cls(d["satellite_id"], chans, d.get("period_s", 1.0), d.get("batch_size", 10),
                   tuple(d.get("faults", ())))
