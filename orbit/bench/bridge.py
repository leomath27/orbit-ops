"""Sample a source on a fixed period and post batches to orbit-ops, with store-and-forward.

If the API is unreachable or returns 5xx, samples stay in a bounded backlog and are resent on
the next flush. Resending is safe because ingest is idempotent on (satellite, timestamp).
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import httpx

from .sources import Source


@dataclass
class BridgeStats:
    samples: int = 0
    sent: int = 0
    duplicates: int = 0
    alerts: int = 0
    failed_posts: int = 0
    dropped: int = 0


class Bridge:
    def __init__(self, source: Source, client: httpx.Client, satellite_id: int, batch_size: int = 10,
                 max_backlog: int = 10_000, now: Callable[[], datetime] | None = None, log=print):
        self.source, self.client, self.satellite_id = source, client, satellite_id
        self.batch_size = batch_size
        self.backlog: deque[dict] = deque()
        self.max_backlog = max_backlog
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.stats = BridgeStats()
        self.log = log

    def sample(self) -> None:
        point = {"satellite_id": self.satellite_id, "ts": self.now().isoformat(), "metrics": self.source.read()}
        if len(self.backlog) >= self.max_backlog:
            self.backlog.popleft()
            self.stats.dropped += 1
        self.backlog.append(point)
        self.stats.samples += 1

    def flush(self) -> bool:
        """Send the backlog in batches; stop at the first failure and keep what is unsent."""
        while self.backlog:
            batch = [self.backlog[i] for i in range(min(500, len(self.backlog)))]
            try:
                r = self.client.post("/telemetry", json={"points": batch})
            except httpx.HTTPError as exc:
                self.stats.failed_posts += 1
                self.log(f"[bench] API unreachable ({exc.__class__.__name__}); {len(self.backlog)} samples buffered")
                return False
            if r.status_code >= 500:
                self.stats.failed_posts += 1
                self.log(f"[bench] API error {r.status_code}; {len(self.backlog)} samples buffered")
                return False
            if r.status_code != 200:                     # 4xx: the batch itself is bad, do not retry forever
                self.stats.dropped += len(batch)
                self.log(f"[bench] rejected {r.status_code}: {r.text[:200]}")
            else:
                body = r.json()
                self.stats.sent += body["accepted"]
                self.stats.duplicates += body["duplicates"]
                self.stats.alerts += body["alerts_raised"]
                if body["alerts_raised"]:
                    self.log(f"[bench] {body['alerts_raised']} limit alert(s) raised")
            for _ in batch:
                self.backlog.popleft()
        return True

    def run(self, period_s: float, duration_s: float = 0.0, clock=time.monotonic, sleep=time.sleep) -> BridgeStats:
        start = next_t = clock()
        while not duration_s or clock() - start < duration_s:
            self.sample()
            if len(self.backlog) >= self.batch_size:
                self.flush()
            next_t += period_s
            sleep(max(0.0, next_t - clock()))
        self.flush()
        return self.stats
