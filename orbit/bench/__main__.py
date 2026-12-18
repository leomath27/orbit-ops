"""python -m orbit.bench --config bench/flatsat.json --source sim|daqmx|flexlogger [--api URL] [--seconds N]"""
from __future__ import annotations

import argparse
import sys
import time

import httpx

from .bridge import Bridge
from .config import BenchConfig


def build_source(name: str, cfg: BenchConfig, args):
    if name == "sim":
        from .sources import SimSource
        return SimSource(cfg, time.monotonic, args.speedup)
    if name == "daqmx":
        from .sources import DaqmxSource
        return DaqmxSource(cfg)
    if name == "flexlogger":
        from .sources import FlexLoggerSource
        return FlexLoggerSource(cfg, args.flexlogger_project)
    raise ValueError(name)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Stream flatsat bench channels into orbit-ops telemetry")
    ap.add_argument("--config", required=True)
    ap.add_argument("--source", choices=["sim", "daqmx", "flexlogger"], default="sim")
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--seconds", type=float, default=0.0, help="0 = run until Ctrl+C")
    ap.add_argument("--speedup", type=float, default=60.0, help="simulator time compression")
    ap.add_argument("--flexlogger-project", help="open this .flxproj if FlexLogger has none open")
    args = ap.parse_args(argv)

    cfg = BenchConfig.load(args.config)
    source = build_source(args.source, cfg, args)
    with httpx.Client(base_url=args.api, timeout=5.0) as client:
        bridge = Bridge(source, client, cfg.satellite_id, cfg.batch_size)
        try:
            bridge.run(cfg.period_s, args.seconds)
        except KeyboardInterrupt:
            bridge.flush()
        finally:
            source.close()
    s = bridge.stats
    print(f"samples {s.samples}  sent {s.sent}  duplicates {s.duplicates}  alerts {s.alerts}  "
          f"buffered {len(bridge.backlog)}  dropped {s.dropped}")
    return 0 if not bridge.backlog else 1


if __name__ == "__main__":
    sys.exit(main())
