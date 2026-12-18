"""Flatsat bench bridge: NI sources (against fake nidaqmx / FlexLogger modules), the simulator,
store-and-forward, and end-to-end ingest + limit alerts through the real API."""
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from orbit.bench import __main__ as cli
from orbit.bench.bridge import Bridge
from orbit.bench.config import BenchConfig, ChannelMap
from orbit.bench.sources import DaqmxSource, FlexLoggerSource, SimSource

from .conftest import ISS_L1, ISS_L2

CONFIG = Path(__file__).parents[1] / "bench" / "flatsat.json"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


def ts_counter(start=datetime(2026, 1, 1, tzinfo=timezone.utc)):
    state = {"t": start}

    def now():
        state["t"] += timedelta(seconds=1)
        return state["t"]
    return now


@pytest.fixture()
def api(client):
    client.post("/satellites", json=dict(name="FLATSAT", tle_line1=ISS_L1, tle_line2=ISS_L2))
    return client


# ---------------------------------------------------------------- config
def test_config_loads_and_scales():
    cfg = BenchConfig.load(CONFIG)
    assert {c.metric for c in cfg.channels} == {"battery_v", "temp_c", "bus_current_a"}
    cur = next(c for c in cfg.channels if c.metric == "bus_current_a")
    assert cur.scale(0.05) == pytest.approx(0.5)


@pytest.mark.parametrize("bad", [{"satellite_id": 1, "channels": {}},
                                 {"satellite_id": 1, "period_s": 0, "channels": {"x": {}}}])
def test_config_rejects_bad_files(tmp_path, bad):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        BenchConfig.load(p)


# ---------------------------------------------------------------- simulator
def test_sim_cycles_and_injects_fault():
    cfg = BenchConfig.load(CONFIG)
    clk = Clock()
    sim = SimSource(cfg, clk)
    first = sim.read()
    assert 6.8 <= first["battery_v"] <= 8.0
    clk.t += 35
    assert sim.read()["battery_v"] == 5.6               # fault window 30-40 s
    clk.t += 10
    assert sim.read()["battery_v"] != 5.6
    sim.close()


# ---------------------------------------------------------------- bridge + real API
def test_end_to_end_fault_raises_critical_alert(api):
    cfg = BenchConfig.load(CONFIG)
    clk = Clock()
    bridge = Bridge(SimSource(cfg, clk), api, 1, cfg.batch_size, now=ts_counter(), log=lambda *_: None)
    stats = bridge.run(cfg.period_s, duration_s=60, clock=clk, sleep=clk.sleep)
    assert stats.samples == 60 and stats.sent == 60 and not bridge.backlog
    alerts = api.get("/alerts", params={"satellite_id": 1}).json()
    batt = [a for a in alerts if a["metric"] == "battery_v"]
    assert len(batt) == 10 and all(a["severity"] == "critical" for a in batt)   # 5.6 V vs 6.4 V low limit
    assert len(api.get("/telemetry/1", params={"limit": 1000}).json()) == 60


def test_store_and_forward_survives_outage_without_duplicates(api):
    cfg = BenchConfig.load(CONFIG)
    state = {"down": True}

    def handler(request):
        if state["down"]:
            raise httpx.ConnectError("bench network down")
        r = api.post("/telemetry", content=request.content, headers={"content-type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})

    flaky = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://orbit")
    bridge = Bridge(SimSource(cfg, Clock()), flaky, 1, batch_size=5, now=ts_counter(), log=lambda *_: None)
    for _ in range(12):
        bridge.sample()
    assert bridge.flush() is False and len(bridge.backlog) == 12
    state["down"] = False
    assert bridge.flush() is True and not bridge.backlog
    assert bridge.stats.sent == 12 and bridge.stats.failed_posts == 1


def test_server_errors_are_retried_and_client_errors_dropped():
    codes = iter([503, 422])

    def handler(request):
        return httpx.Response(next(codes), json={"detail": "x"})

    c = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://orbit")
    src = types.SimpleNamespace(read=lambda: {"battery_v": 7.0}, close=lambda: None)
    b = Bridge(src, c, 1, max_backlog=3, now=ts_counter(), log=lambda *_: None)
    for _ in range(5):
        b.sample()
    assert b.stats.dropped == 2 and len(b.backlog) == 3      # bounded backlog
    assert b.flush() is False and len(b.backlog) == 3        # 503 keeps data
    assert b.flush() is True and b.stats.dropped == 5        # 422 drops the bad batch


# ---------------------------------------------------------------- NI-DAQmx source (fake driver)
@pytest.fixture()
def fake_nidaqmx(monkeypatch):
    created = []

    class Chans:
        def __init__(self, task):
            self.task = task

        def add_ai_thrmcpl_chan(self, phys, **k):
            self.task.kind, self.task.phys, self.task.kw = "tc", phys, k

        def add_ai_voltage_chan(self, phys, **k):
            self.task.kind, self.task.phys, self.task.kw = "v", phys, k

    class Task:
        def __init__(self, name=""):
            self.name, self.closed = name, False
            self.ai_channels = Chans(self)
            created.append(self)

        def read(self):
            return {"tc": 23.5, "v": 0.05}[self.kind] if self.phys != "cDAQ1Mod1/ai0" else 7.2

        def close(self):
            self.closed = True

    consts = types.ModuleType("nidaqmx.constants")
    consts.CJCSource = types.SimpleNamespace(BUILT_IN="builtin")
    consts.TemperatureUnits = types.SimpleNamespace(DEG_C="C")
    consts.ThermocoupleType = types.SimpleNamespace(K="K", J="J")
    mod = types.ModuleType("nidaqmx")
    mod.Task, mod.constants = Task, consts
    monkeypatch.setitem(sys.modules, "nidaqmx", mod)
    monkeypatch.setitem(sys.modules, "nidaqmx.constants", consts)
    return created


def test_daqmx_source_reads_and_scales(fake_nidaqmx):
    src = DaqmxSource(BenchConfig.load(CONFIG))
    assert src.read() == {"battery_v": 7.2, "temp_c": 23.5, "bus_current_a": pytest.approx(0.5)}
    tc = next(t for t in fake_nidaqmx if t.kind == "tc")
    assert tc.kw["thermocouple_type"] == "K" and tc.kw["cjc_source"] == "builtin"
    src.close()
    assert all(t.closed for t in fake_nidaqmx)


def test_daqmx_source_rejects_bad_channels(fake_nidaqmx):
    with pytest.raises(ValueError, match="no daqmx"):
        DaqmxSource(BenchConfig(1, (ChannelMap("battery_v"),)))
    with pytest.raises(ValueError, match="unknown channel kind"):
        DaqmxSource(BenchConfig(1, (ChannelMap("battery_v", daqmx="Dev1/ai0", kind="strain"),)))


# ---------------------------------------------------------------- FlexLogger source (fake API)
@pytest.fixture()
def fake_flexlogger(monkeypatch):
    state = {"active": True, "disconnected": False, "opened": None}
    values = {"Battery_V": 7.9, "Panel_Temp_C": 41.0, "Bus_Current_A": 1.1}

    class Doc:
        def get_channel_names(self):
            return list(values)

        def get_channel_value(self, name):
            return types.SimpleNamespace(name=name, value=values[name], timestamp=None)

    class Project:
        def open_channel_specification_document(self):
            return Doc()

    class Application:
        def __init__(self, server_port=None):
            pass

        def get_active_project(self):
            return Project() if state["active"] else None

        def open_project(self, path):
            state["opened"] = path
            return Project()

        def disconnect(self):
            state["disconnected"] = True

    mod = types.ModuleType("flexlogger.automation")
    mod.Application = Application
    monkeypatch.setitem(sys.modules, "flexlogger", types.ModuleType("flexlogger"))
    monkeypatch.setitem(sys.modules, "flexlogger.automation", mod)
    return state, values


def test_flexlogger_source_reads_live_channels(fake_flexlogger):
    state, _ = fake_flexlogger
    src = FlexLoggerSource(BenchConfig.load(CONFIG))
    assert src.read() == {"battery_v": 7.9, "temp_c": 41.0, "bus_current_a": pytest.approx(11.0)}
    src.close()
    assert state["disconnected"]


def test_flexlogger_source_opens_project_and_checks_channels(fake_flexlogger):
    state, values = fake_flexlogger
    state["active"] = False
    with pytest.raises(RuntimeError):
        FlexLoggerSource(BenchConfig.load(CONFIG))
    FlexLoggerSource(BenchConfig.load(CONFIG), project="flatsat.flxproj")
    assert state["opened"] == "flatsat.flxproj"
    del values["Panel_Temp_C"]
    with pytest.raises(ValueError, match="Panel_Temp_C"):
        FlexLoggerSource(BenchConfig.load(CONFIG), project="flatsat.flxproj")


# ---------------------------------------------------------------- CLI
def test_cli_sim_run_against_api(api, monkeypatch, capsys):
    real = httpx.Client

    def client_factory(base_url, timeout):
        return real(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json=api.post("/telemetry", content=req.content,
                                                          headers={"content-type": "application/json"}).json())),
            base_url=base_url)

    monkeypatch.setattr(cli.httpx, "Client", client_factory)
    monkeypatch.setattr(cli.Bridge, "run", lambda self, p, d: ([self.sample() for _ in range(3)], self.flush(), self.stats)[-1])
    assert cli.main(["--config", str(CONFIG), "--source", "sim", "--seconds", "1"]) == 0
    assert "sent 3" in capsys.readouterr().out


def test_cli_builds_each_source(fake_nidaqmx, fake_flexlogger):
    cfg = BenchConfig.load(CONFIG)
    args = types.SimpleNamespace(speedup=60.0, flexlogger_project=None)
    assert isinstance(cli.build_source("daqmx", cfg, args), DaqmxSource)
    assert isinstance(cli.build_source("flexlogger", cfg, args), FlexLoggerSource)
    with pytest.raises(ValueError):
        cli.build_source("labview", cfg, args)
