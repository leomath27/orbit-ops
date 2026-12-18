# orbit-ops

A small ground-segment backend in Python: it predicts satellite passes over ground stations, plans
conflict-free contacts, and ingests telemetry with limit checking. It is a portfolio project that models
the kind of software used to operate a satellite network and automate mission control.

**Stack:** Python, FastAPI, SQLAlchemy 2 (SQLite for dev, PostgreSQL in compose/K8s), SGP4, NumPy, pytest, Docker, Kubernetes, GitHub Actions.

## What it does

| Area | Endpoint | Notes |
|---|---|---|
| Catalogue | `POST/GET /satellites`, `/ground-stations` | TLEs are validated by SGP4 on the way in (422 on bad input, 409 on duplicates) |
| Pass prediction | `GET /passes` | SGP4 -> TEME to ECEF (GMST) -> WGS-84 station frame -> elevation; AOS/LOS interpolated to the mask |
| Contact planning | `POST /schedule`, `GET /contacts` | Greedy plan by priority, then elevation. One satellite per station, one station per satellite, configurable turnaround guard time |
| TLE staleness | `/passes`, `/schedule` | Passes carry `tle_age_days`; `/schedule` skips satellites whose element set is older than `max_tle_age_days` (default 30) and lists them in `stale_satellites` |
| Telemetry | `POST /telemetry`, `GET /telemetry/{id}` | Batch ingest, idempotent on (satellite, timestamp), future timestamps rejected |
| Alerts | `GET /alerts` | Per-metric limits produce `warning` / `critical` alerts |

## Run it

```bash
pip install -r requirements-dev.txt
pytest --cov=orbit                     # 47 tests, no network needed
DATABASE_URL=sqlite:///orbit.db uvicorn orbit.main:app --reload     # docs at /docs
docker compose up --build              # API + PostgreSQL
kubectl apply -f k8s/deployment.yaml   # expects a Secret named orbit-ops-db with key `url`
```

```bash
curl -X POST localhost:8000/satellites -H 'Content-Type: application/json' -d '{
  "name":"ISS","priority":2,
  "tle_line1":"1 25544U 98067A   19343.69339541  .00001764  00000-0  38792-4 0  9991",
  "tle_line2":"2 25544  51.6439 211.2001 0007417  17.6667  85.6398 15.50103472202482"}'
curl -X POST localhost:8000/ground-stations -H 'Content-Type: application/json' \
  -d '{"name":"Ottawa","latitude_deg":45.4215,"longitude_deg":-75.6972,"altitude_m":70}'
curl 'localhost:8000/passes?satellite_id=1&station_id=1&start=2019-12-10T00:00:00Z&hours=24'
```

## Flatsat bench (NI-DAQmx / NI FlexLogger)

`orbit/bench/` streams real hardware into the same telemetry pipeline: a flatsat (the avionics laid out on a
bench) is read through **NI-DAQmx** (thermocouples on an NI-9211, voltages on an NI-9201 or USB DAQ) or from a
running **NI FlexLogger** project through its Python Automation API, timestamped in UTC and posted to
`POST /telemetry`, so limit checking and alerts run on bench data exactly as on orbit data.

```
 battery / panel thermocouple / bus shunt ──► cDAQ (NI-9201, NI-9211) ──► NI-DAQmx ─┐
                                                       └──► FlexLogger (TDMS log) ──┴─► orbit.bench ──► POST /telemetry ──► alerts
```

* Channel map, scaling (dividers, shunts) and simulator faults live in `bench/flatsat.json`.
* Store-and-forward: if the API is down, samples are buffered (bounded) and resent; ingest is idempotent, so replays never duplicate.
* `--source sim` runs a simulated flatsat (orbit power/thermal cycle + an injected undervoltage fault) with no hardware.

```bash
uvicorn orbit.main:app &                                              # API
python -m orbit.bench --config bench/flatsat.json --source sim --seconds 45     # injected 5.6 V fault -> 10 critical alerts
python -m orbit.bench --config bench/flatsat.json --source daqmx                # NI hardware (Windows, NI-DAQmx)
python -m orbit.bench --config bench/flatsat.json --source flexlogger           # FlexLogger open with the bench project
```

NI extras: `pip install -r requirements-ni.txt`. The NI sources are tested against fake `nidaqmx` /
`flexlogger` modules in CI; hardware runs are still to be done.

## Testing approach

Tests cover the physics, the planner and the API separately.

- **Propagation:** known ECEF points, bounded elevations, plausible ISS pass counts and durations over Ottawa, pass edges sitting on the elevation mask, monotonic behaviour as the mask rises, and clipping of a pass already in progress.
- **Scheduler:** hand-built conflict cases plus 300 seeded random scenarios. A separate checker (`find_conflicts`) asserts every plan is conflict-free, and that every rejected pass really clashes with an accepted one (the plan is maximal).
- **API:** validation errors, duplicate handling, persistence of plans, idempotent and partially replayed telemetry batches, alert severities, unknown ids.

CI (`.github/workflows/ci.yml`) runs the suite with a 90% coverage gate and builds the image.

## Limits and honest caveats

- The scheduler is greedy, not optimal; it is fast and explainable but can leave value on the table.
- Pass accuracy is limited by TLE age and by ignoring polar motion and the UT1-UTC offset (well under a second of GMST-driven timing error for planning purposes).
- No authentication, no TLE auto-refresh, no antenna slew model. Natural next steps: a Celery/RQ job to refresh TLEs, Terraform for the cluster, and an optimal scheduler (weighted interval scheduling per station).
