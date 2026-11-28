from datetime import datetime

from sqlalchemy import JSON, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .timeutil import UTCDateTime, utcnow


class Satellite(Base):
    __tablename__ = "satellites"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    tle_line1: Mapped[str] = mapped_column(String(80))
    tle_line2: Mapped[str] = mapped_column(String(80))
    priority: Mapped[int] = mapped_column(Integer, default=1)


class GroundStation(Base):
    __tablename__ = "ground_stations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    latitude_deg: Mapped[float] = mapped_column(Float)
    longitude_deg: Mapped[float] = mapped_column(Float)
    altitude_m: Mapped[float] = mapped_column(Float, default=0.0)
    min_elevation_deg: Mapped[float] = mapped_column(Float, default=5.0)


class Contact(Base):
    """A scheduled downlink/uplink window between one satellite and one station."""
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    satellite_id: Mapped[int] = mapped_column(ForeignKey("satellites.id"))
    station_id: Mapped[int] = mapped_column(ForeignKey("ground_stations.id"))
    aos: Mapped[datetime] = mapped_column(UTCDateTime)
    los: Mapped[datetime] = mapped_column(UTCDateTime)
    max_elevation_deg: Mapped[float] = mapped_column(Float)
    __table_args__ = (Index("ix_contacts_station_aos", "station_id", "aos"),)


class TelemetryPoint(Base):
    __tablename__ = "telemetry"
    id: Mapped[int] = mapped_column(primary_key=True)
    satellite_id: Mapped[int] = mapped_column(ForeignKey("satellites.id"))
    ts: Mapped[datetime] = mapped_column(UTCDateTime)
    metrics: Mapped[dict] = mapped_column(JSON)
    # (satellite, timestamp) is the idempotency key: replayed frames are ignored, not duplicated.
    __table_args__ = (UniqueConstraint("satellite_id", "ts", name="uq_telemetry_sat_ts"),)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    satellite_id: Mapped[int] = mapped_column(ForeignKey("satellites.id"), index=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime)
    metric: Mapped[str] = mapped_column(String(64))
    value: Mapped[float] = mapped_column(Float)
    limit_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    severity: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
