from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .timeutil import as_utc


class SatelliteIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    tle_line1: str
    tle_line2: str
    priority: int = Field(default=1, ge=1, le=10)


class SatelliteOut(SatelliteIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class StationIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    latitude_deg: float = Field(ge=-90, le=90)
    longitude_deg: float = Field(ge=-180, le=180)
    altitude_m: float = Field(default=0.0, ge=-500, le=9000)
    min_elevation_deg: float = Field(default=5.0, ge=0, le=60)


class StationOut(StationIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class PassOut(BaseModel):
    satellite_id: int
    station_id: int
    aos: datetime
    los: datetime
    duration_s: float
    max_elevation_deg: float
    tle_age_days: float | None = None  # prediction quality drops as the element set ages


class PlanRequest(BaseModel):
    satellite_ids: list[int] = Field(min_length=1)
    station_ids: list[int] = Field(min_length=1)
    start: datetime
    hours: float = Field(default=24, gt=0, le=168)
    guard_s: float = Field(default=60, ge=0, le=600)
    max_tle_age_days: float = Field(default=30, gt=0, le=365)  # older element sets are skipped

    @field_validator("start")
    @classmethod
    def _utc(cls, v):
        return as_utc(v)


class ContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    satellite_id: int
    station_id: int
    aos: datetime
    los: datetime
    max_elevation_deg: float


class PlanOut(BaseModel):
    scheduled: list[ContactOut]
    rejected: int
    reasons: dict[str, int]
    stale_satellites: list[int] = []


class TelemetryIn(BaseModel):
    satellite_id: int
    ts: datetime
    metrics: dict[str, float] = Field(min_length=1)

    @field_validator("ts")
    @classmethod
    def _utc(cls, v):
        return as_utc(v)


class TelemetryBatch(BaseModel):
    points: list[TelemetryIn] = Field(min_length=1, max_length=5000)


class IngestOut(BaseModel):
    accepted: int
    duplicates: int
    alerts_raised: int


class TelemetryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    satellite_id: int
    ts: datetime
    metrics: dict[str, float]


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    satellite_id: int
    ts: datetime
    metric: str
    value: float
    limit_low: float | None
    limit_high: float | None
    severity: str
