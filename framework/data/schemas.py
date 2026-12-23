from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class DeviceSchema(BaseModel):
    device_id: str
    tenant_id: str
    profile: str
    bidirectional_allowed: bool
    default_unit: str
    access_token: str


class TelemetryReadingSchema(BaseModel):
    tenant_id: str
    device_id: str
    metric: str
    value: float
    unit: str
    event_time: str
    correlation_id: str
    ingested_at: str
    event_id: str | None = None


class LatestTelemetryResponseSchema(BaseModel):
    device_id: str
    tenant_id: str
    latest: dict[str, TelemetryReadingSchema]


class IngestionItemResultSchema(BaseModel):
    offset: int
    status: Literal["accepted", "duplicate", "quarantined"]
    correlation_id: str
    device_id: str | None = None
    metric: str | None = None
    value: float | None = None
    unit: str | None = None
    reason: str | None = None
    detail: str | None = None
    latest_updated: bool | None = None
    quarantine_id: int | None = None


class IngestionResponseSchema(BaseModel):
    accepted: int = Field(ge=0)
    duplicate: int = Field(ge=0)
    quarantined: int = Field(ge=0)
    results: list[IngestionItemResultSchema]


class QuarantineItemSchema(BaseModel):
    quarantine_id: int
    tenant_id: str | None = None
    device_id: str | None = None
    event_id: str | None = None
    reason: str
    detail: str
    correlation_id: str
    raw_payload: Any = None
    quarantined_at: str


class QuarantineListSchema(BaseModel):
    count: int = Field(ge=0)
    items: list[QuarantineItemSchema]


class LagStatusSchema(BaseModel):
    paused: bool
    draining: bool
    latest_offset: int = Field(ge=0)
    committed_offset: int = Field(ge=0)
    lag: int = Field(ge=0)
