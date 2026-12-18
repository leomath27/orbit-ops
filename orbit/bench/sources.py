"""Channel sources. Each returns {metric: value} for one sample.

* DaqmxSource       NI-DAQmx on-demand reads (thermocouple and voltage channels)
* FlexLoggerSource  latest values from a running FlexLogger project (FlexLogger keeps logging to TDMS)
* SimSource         a simulated flatsat with an orbit-period power/thermal cycle and fault injection

NI packages are imported only when their source is built, so the API never depends on them.
"""
from __future__ import annotations

import math
from typing import Callable, Protocol

from .config import BenchConfig, ChannelMap


class Source(Protocol):
    def read(self) -> dict[str, float]: ...
    def close(self) -> None: ...


class DaqmxSource:
    def __init__(self, cfg: BenchConfig):
        import nidaqmx
        from nidaqmx.constants import CJCSource, TemperatureUnits, ThermocoupleType
        self.tasks: list[tuple[ChannelMap, object]] = []
        for ch in cfg.channels:
            if not ch.daqmx:
                raise ValueError(f"metric {ch.metric} has no daqmx channel")
            task = nidaqmx.Task(f"flatsat_{ch.metric}")
            if ch.kind == "thermocouple":
                task.ai_channels.add_ai_thrmcpl_chan(
                    ch.daqmx, min_val=ch.min_val, max_val=ch.max_val, units=TemperatureUnits.DEG_C,
                    thermocouple_type=getattr(ThermocoupleType, ch.tc_type), cjc_source=CJCSource.BUILT_IN)
            elif ch.kind == "voltage":
                task.ai_channels.add_ai_voltage_chan(ch.daqmx, min_val=ch.min_val, max_val=ch.max_val)
            else:
                task.close()
                raise ValueError(f"unknown channel kind {ch.kind!r}")
            self.tasks.append((ch, task))

    def read(self) -> dict[str, float]:
        return {ch.metric: ch.scale(float(task.read())) for ch, task in self.tasks}

    def close(self) -> None:
        for _, task in self.tasks:
            task.close()


class FlexLoggerSource:
    def __init__(self, cfg: BenchConfig, project: str | None = None, server_port: int | None = None):
        from flexlogger.automation import Application
        self.app = Application(server_port=server_port)       # attach to the running FlexLogger
        self.project = self.app.get_active_project()
        if self.project is None:
            if not project:
                raise RuntimeError("no project open in FlexLogger; pass --flexlogger-project")
            self.project = self.app.open_project(project)
        self.doc = self.project.open_channel_specification_document()
        names = set(self.doc.get_channel_names())
        self.map = [ch for ch in cfg.channels if ch.flexlogger]
        missing = [ch.flexlogger for ch in self.map if ch.flexlogger not in names]
        if missing or not self.map:
            raise ValueError(f"FlexLogger project is missing channels: {missing or 'none mapped'}")

    def read(self) -> dict[str, float]:
        return {ch.metric: ch.scale(float(self.doc.get_channel_value(ch.flexlogger).value)) for ch in self.map}

    def close(self) -> None:
        self.app.disconnect()


class SimSource:
    """Flatsat in a 92-minute orbit (time compressed by `speedup`): battery charges in sun and
    discharges in eclipse, the panel heats and cools with it. Faults from the config override a
    metric from `at_s` (seconds of bench time) for `duration_s`."""

    ORBIT_S = 92 * 60

    def __init__(self, cfg: BenchConfig, clock: Callable[[], float], speedup: float = 60.0):
        self.metrics = [ch.metric for ch in cfg.channels]
        self.faults = cfg.faults
        self.clock = clock
        self.t0 = clock()
        self.speedup = speedup

    def read(self) -> dict[str, float]:
        t = self.clock() - self.t0
        phase = math.sin(2 * math.pi * t * self.speedup / self.ORBIT_S)
        nominal = {"battery_v": 7.4 + 0.6 * phase, "temp_c": 20.0 + 25.0 * phase,
                   "bus_current_a": 0.8 + 0.3 * phase, "sun_angle_deg": 45.0 + 40.0 * phase}
        out = {m: nominal.get(m, 0.0) for m in self.metrics}
        for f in self.faults:
            if f["metric"] in out and f["at_s"] <= t < f["at_s"] + f.get("duration_s", math.inf):
                out[f["metric"]] = f["value"]
        return out

    def close(self) -> None:
        pass
