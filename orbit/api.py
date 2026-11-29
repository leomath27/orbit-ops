from __future__ import annotations

from datetime import timedelta

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models, schemas
from .db import Base, make_engine, make_session_factory
from .propagate import find_passes, parse_tle, tle_age_days
from .scheduler import Candidate, plan_contacts
from .telemetry import check
from .timeutil import as_utc, utcnow

MAX_FUTURE_SKEW = timedelta(minutes=5)


def create_app(database_url: str | None = None) -> FastAPI:
    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    SessionLocal = make_session_factory(engine)
    app = FastAPI(title="orbit-ops", version="0.1.0")

    def get_db():
        with SessionLocal() as db:
            yield db

    def sat_or_404(db: Session, sat_id: int) -> models.Satellite:
        sat = db.get(models.Satellite, sat_id)
        if sat is None:
            raise HTTPException(404, f"satellite {sat_id} not found")
        return sat

    def station_or_404(db: Session, st_id: int) -> models.GroundStation:
        st = db.get(models.GroundStation, st_id)
        if st is None:
            raise HTTPException(404, f"ground station {st_id} not found")
        return st

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # ---- catalogue -------------------------------------------------------
    @app.post("/satellites", response_model=schemas.SatelliteOut, status_code=201)
    def add_satellite(body: schemas.SatelliteIn, db: Session = Depends(get_db)):
        try:
            parse_tle(body.tle_line1, body.tle_line2)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        sat = models.Satellite(**body.model_dump())
        db.add(sat)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, f"satellite '{body.name}' already exists")
        return sat

    @app.get("/satellites", response_model=list[schemas.SatelliteOut])
    def list_satellites(db: Session = Depends(get_db)):
        return db.scalars(select(models.Satellite).order_by(models.Satellite.id)).all()

    @app.post("/ground-stations", response_model=schemas.StationOut, status_code=201)
    def add_station(body: schemas.StationIn, db: Session = Depends(get_db)):
        st = models.GroundStation(**body.model_dump())
        db.add(st)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, f"ground station '{body.name}' already exists")
        return st

    @app.get("/ground-stations", response_model=list[schemas.StationOut])
    def list_stations(db: Session = Depends(get_db)):
        return db.scalars(select(models.GroundStation).order_by(models.GroundStation.id)).all()

    # ---- pass prediction & planning ---------------------------------------
    @app.get("/passes", response_model=list[schemas.PassOut])
    def passes(satellite_id: int, station_id: int, start: str | None = None,
               hours: float = Query(24, gt=0, le=168), db: Session = Depends(get_db)):
        from datetime import datetime
        sat, st = sat_or_404(db, satellite_id), station_or_404(db, station_id)
        t0 = as_utc(datetime.fromisoformat(start.replace("Z", "+00:00"))) if start else utcnow()
        satrec = parse_tle(sat.tle_line1, sat.tle_line2)
        age = round(tle_age_days(satrec, t0), 2)
        found = find_passes(satrec, st.latitude_deg, st.longitude_deg, st.altitude_m, t0, hours,
                            st.min_elevation_deg)
        return [schemas.PassOut(satellite_id=sat.id, station_id=st.id, aos=p.aos, los=p.los,
                                duration_s=p.duration_s, max_elevation_deg=p.max_elevation_deg,
                                tle_age_days=age)
                for p in found]

    @app.post("/schedule", response_model=schemas.PlanOut)
    def schedule(req: schemas.PlanRequest, db: Session = Depends(get_db)):
        cands: list[Candidate] = []
        stale: list[int] = []
        for sid in req.satellite_ids:
            sat = sat_or_404(db, sid)
            satrec = parse_tle(sat.tle_line1, sat.tle_line2)
            if abs(tle_age_days(satrec, req.start)) > req.max_tle_age_days:
                stale.append(sat.id)  # a stale element set would give confidently wrong pass times
                continue
            for tid in req.station_ids:
                st = station_or_404(db, tid)
                for p in find_passes(satrec, st.latitude_deg, st.longitude_deg, st.altitude_m,
                                     req.start, req.hours, st.min_elevation_deg):
                    cands.append(Candidate(sat.id, st.id, p.aos, p.los, p.max_elevation_deg, sat.priority))
        accepted, rejected = plan_contacts(cands, req.guard_s)
        rows = [models.Contact(satellite_id=c.satellite_id, station_id=c.station_id, aos=c.aos,
                               los=c.los, max_elevation_deg=c.max_elevation_deg) for c in accepted]
        db.add_all(rows)
        db.commit()
        reasons: dict[str, int] = {}
        for _, why in rejected:
            reasons[why] = reasons.get(why, 0) + 1
        return schemas.PlanOut(scheduled=rows, rejected=len(rejected), reasons=reasons,
                               stale_satellites=stale)

    @app.get("/contacts", response_model=list[schemas.ContactOut])
    def contacts(station_id: int | None = None, db: Session = Depends(get_db)):
        q = select(models.Contact).order_by(models.Contact.aos)
        if station_id is not None:
            q = q.where(models.Contact.station_id == station_id)
        return db.scalars(q).all()

    # ---- telemetry --------------------------------------------------------
    @app.post("/telemetry", response_model=schemas.IngestOut)
    def ingest(batch: schemas.TelemetryBatch, db: Session = Depends(get_db)):
        now = utcnow()
        known = {s for s in db.scalars(select(models.Satellite.id))}
        for pt in batch.points:
            if pt.satellite_id not in known:
                raise HTTPException(404, f"satellite {pt.satellite_id} not found")
            if pt.ts > now + MAX_FUTURE_SKEW:
                raise HTTPException(422, f"timestamp {pt.ts.isoformat()} is in the future")
        accepted = duplicates = alerts = 0
        for pt in batch.points:
            row = models.TelemetryPoint(satellite_id=pt.satellite_id, ts=pt.ts, metrics=pt.metrics)
            try:
                with db.begin_nested():  # savepoint: one replayed frame must not fail the batch
                    db.add(row)
                    db.flush()
            except IntegrityError:
                duplicates += 1
                continue
            accepted += 1
            for metric, value in pt.metrics.items():
                breach = check(metric, value)
                if breach:
                    sev, lo, hi = breach
                    db.add(models.Alert(satellite_id=pt.satellite_id, ts=pt.ts, metric=metric,
                                        value=value, limit_low=lo, limit_high=hi, severity=sev))
                    alerts += 1
        db.commit()
        return schemas.IngestOut(accepted=accepted, duplicates=duplicates, alerts_raised=alerts)

    @app.get("/telemetry/{satellite_id}", response_model=list[schemas.TelemetryOut])
    def telemetry(satellite_id: int, limit: int = Query(100, ge=1, le=1000),
                  db: Session = Depends(get_db)):
        sat_or_404(db, satellite_id)
        q = (select(models.TelemetryPoint).where(models.TelemetryPoint.satellite_id == satellite_id)
             .order_by(models.TelemetryPoint.ts.desc()).limit(limit))
        return db.scalars(q).all()

    @app.get("/alerts", response_model=list[schemas.AlertOut])
    def alerts(satellite_id: int | None = None, severity: str | None = None,
               db: Session = Depends(get_db)):
        q = select(models.Alert).order_by(models.Alert.ts.desc())
        if satellite_id is not None:
            q = q.where(models.Alert.satellite_id == satellite_id)
        if severity:
            q = q.where(models.Alert.severity == severity)
        return db.scalars(q).all()

    return app

