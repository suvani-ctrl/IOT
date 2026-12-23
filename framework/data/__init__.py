"""Payload factories and Pydantic contract schemas for test data generation."""

from framework.data.factories import (
    build_mixed_batch,
    build_poison_boolean,
    build_poison_inf,
    build_poison_missing_fields,
    build_poison_nan,
    build_telemetry,
)
from framework.data.schemas import (
    DeviceSchema,
    IngestionResponseSchema,
    LagStatusSchema,
    LatestTelemetryResponseSchema,
    QuarantineItemSchema,
    QuarantineListSchema,
    TelemetryReadingSchema,
)

__all__ = [
    "build_telemetry",
    "build_mixed_batch",
    "build_poison_boolean",
    "build_poison_nan",
    "build_poison_inf",
    "build_poison_missing_fields",
    "DeviceSchema",
    "TelemetryReadingSchema",
    "LatestTelemetryResponseSchema",
    "IngestionResponseSchema",
    "QuarantineItemSchema",
    "QuarantineListSchema",
    "LagStatusSchema",
]
