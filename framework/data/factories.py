"""Payload builders / factories for readable, DRY telemetry tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any


def utc_iso(offset_seconds: int = 0) -> str:
    """Return a UTC ISO-8601 timestamp string ending in 'Z'."""
    ts = datetime.now(timezone.utc).timestamp() + offset_seconds
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def build_telemetry(
    *,
    metric: str = "voltage",
    value: Any = 230.0,
    unit: str = "V",
    event_time: str | None = None,
    event_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Build a valid telemetry payload with sensible defaults."""
    payload: dict[str, Any] = {
        "metric": metric,
        "value": value,
        "unit": unit,
        "event_time": event_time or utc_iso(),
    }
    if event_id is not None:
        payload["event_id"] = event_id
    else:
        payload["event_id"] = f"evt-{uuid.uuid4().hex[:8]}"
    if correlation_id is not None:
        payload["correlation_id"] = correlation_id
    return payload


def build_poison_boolean(metric: str = "voltage", correlation_id: str | None = None) -> dict[str, Any]:
    """Poison pill: Python/JSON boolean passed where a float is expected."""
    return build_telemetry(metric=metric, value=True, unit="V", correlation_id=correlation_id)


def build_poison_nan(metric: str = "voltage", correlation_id: str | None = None) -> dict[str, Any]:
    """Poison pill: NaN float value."""
    return build_telemetry(metric=metric, value=float("nan"), unit="V", correlation_id=correlation_id)


def build_poison_inf(metric: str = "voltage", correlation_id: str | None = None) -> dict[str, Any]:
    """Poison pill: +Infinity float value."""
    return build_telemetry(metric=metric, value=float("inf"), unit="V", correlation_id=correlation_id)


def build_poison_missing_fields(correlation_id: str | None = None) -> dict[str, Any]:
    """Poison pill: missing required `value` and `unit` fields."""
    payload: dict[str, Any] = {"metric": "voltage", "event_time": utc_iso()}
    if correlation_id:
        payload["correlation_id"] = correlation_id
    return payload


def build_mixed_batch(
    *,
    good_cid: str = "cid-good-1",
    bad_cid: str = "cid-bad-1",
    neg_v_cid: str = "cid-negv-1",
) -> list[dict[str, Any]]:
    """Mixed batch containing valid items AND poison pills to test worker resilience (E2E-07)."""
    return [
        build_telemetry(metric="voltage", value=240.0, unit="V", correlation_id=good_cid),
        build_poison_boolean(correlation_id=bad_cid),
        build_telemetry(metric="voltage", value=-15.0, unit="V", correlation_id=neg_v_cid),
        build_telemetry(metric="temperature", value=68.0, unit="F", correlation_id="cid-good-2"),
    ]
