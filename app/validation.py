"""Procedural validation guards for poison pills, domain rules, and idempotency.

Every failure path raises `ValidationError(reason=..., detail=...)` with a
machine-readable `reason` code that gets saved directly into the quarantine
table. This lets learners write crystal-clear assertions on failure reasons.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any

# Metric names treated as voltage or temperature for domain range checks.
_VOLTAGE_METRICS = {"voltage", "voltage_v", "bus_voltage", "line_voltage", "v"}
_TEMP_METRICS = {"temperature", "temperature_c", "temp", "ambient_temp"}


class ValidationError(Exception):
    """Raised when a telemetry payload fails structural or domain validation."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def generate_trace_id() -> str:
    """Create a fallback trace ID when the sender omits correlation_id."""
    return f"trace-{uuid.uuid4().hex[:12]}"


def ensure_correlation_id(
    payload_value: Any = None,
    header_value: str | None = None,
) -> str:
    """Preserve caller's correlation_id (payload > header) or attach a fallback."""
    if isinstance(payload_value, str) and payload_value.strip():
        return payload_value.strip()
    if isinstance(header_value, str) and header_value.strip():
        return header_value.strip()
    return generate_trace_id()


def validate_required_fields(payload: Any) -> dict[str, Any]:
    """Ensure the decoded item is a JSON object containing required fields."""
    if not isinstance(payload, dict):
        raise ValidationError(
            reason="INVALID_PAYLOAD_TYPE",
            detail=f"Expected a JSON object for each reading, got {type(payload).__name__}.",
        )

    required = ("metric", "value", "unit", "event_time")
    missing = [field for field in required if field not in payload or payload[field] is None]
    if missing:
        raise ValidationError(
            reason="MISSING_FIELDS",
            detail=f"Missing required field(s): {', '.join(missing)}.",
        )

    metric = payload["metric"]
    if not isinstance(metric, str) or not metric.strip():
        raise ValidationError(
            reason="INVALID_METRIC",
            detail="Field 'metric' must be a non-empty string.",
        )

    return payload


def validate_numeric_value(value: Any) -> float:
    """Validate that `value` is a real, finite number — NOT bool, str, NaN, or Inf.

    Common Python gotcha (E2E-07):
      In Python, `bool` is a subclass of `int`, so `isinstance(True, (int, float))`
      returns True! We MUST reject booleans explicitly before numeric checks.
    """
    if isinstance(value, bool):
        raise ValidationError(
            reason="BOOLEAN_VALUE",
            detail=f"Boolean value {value!r} is not allowed for numeric telemetry.",
        )

    if not isinstance(value, (int, float)):
        raise ValidationError(
            reason="NON_NUMERIC_VALUE",
            detail=f"Expected int or float, got {type(value).__name__} ({value!r}).",
        )

    number = float(value)

    if math.isnan(number):
        raise ValidationError(
            reason="NAN_VALUE",
            detail="NaN is not allowed for telemetry values.",
        )

    if math.isinf(number):
        raise ValidationError(
            reason="INF_VALUE",
            detail=f"Infinite value {value!r} is not allowed for telemetry values.",
        )

    return number


def validate_event_time(raw_event_time: Any) -> str:
    """Parse an ISO-8601 timestamp and return a canonical UTC string ending in 'Z'."""
    if not isinstance(raw_event_time, str) or not raw_event_time.strip():
        raise ValidationError(
            reason="INVALID_TIMESTAMP",
            detail="Field 'event_time' must be an ISO-8601 timestamp string.",
        )
    text = raw_event_time.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(
            reason="INVALID_TIMESTAMP",
            detail=f"Could not parse ISO-8601 event_time {text!r}: {exc}",
        ) from exc

    if parsed.tzinfo is None:
        # Assume naive timestamps are UTC, but document that callers should send 'Z'.
        parsed = parsed.replace(tzinfo=timezone.utc)
    else:
        parsed = parsed.astimezone(timezone.utc)

    return parsed.isoformat().replace("+00:00", "Z")


def check_domain_rules(
    metric: str,
    normalized_value: float,
    normalized_unit: str,
    device: dict[str, Any],
) -> None:
    """Apply physical & device-capability rules AFTER unit normalization."""
    metric_key = metric.strip().lower()

    # Negative voltage check (E2E-07):
    # Only bidirectional meters (e.g., solar inverters) may report negative voltage.
    is_voltage = metric_key in _VOLTAGE_METRICS or normalized_unit == "V"
    if is_voltage and normalized_value < 0 and not device.get("bidirectional_allowed", False):
        raise ValidationError(
            reason="NEGATIVE_VOLTAGE",
            detail=(
                f"Negative voltage ({normalized_value} {normalized_unit}) is rejected "
                f"for non-bidirectional device {device.get('device_id')}."
            ),
        )

    # Physical floor for temperature: absolute zero (-273.15 C).
    is_temp = metric_key in _TEMP_METRICS or normalized_unit == "C"
    if is_temp and normalized_value < -273.15:
        raise ValidationError(
            reason="BELOW_ABSOLUTE_ZERO",
            detail=f"Temperature {normalized_value} C is below absolute zero (-273.15 C).",
        )


def compute_idempotency_hash(
    device_id: str,
    metric: str,
    normalized_value: float,
    normalized_unit: str,
    canonical_event_time: str,
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a normalized reading.

    Because this runs AFTER unit normalization and UTC timestamp formatting:
      - `1.0 kV` at `10:00:00+00:00` and `1000 V` at `10:00:00Z` produce the
        EXACT same hash -> idempotent duplicate (E2E-03).
      - `1.0 kV` and `1.1 kV` with the same `event_id` produce DIFFERENT hashes
        -> quarantined as `IDEMPOTENCY_CONFLICT` (E2E-03).
    """
    canonical = {
        "device_id": device_id,
        "metric": metric.strip().lower(),
        "value": normalized_value,
        "unit": normalized_unit,
        "event_time": canonical_event_time,
    }
    serialized = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def parse_raw_json_bytes(raw_bytes: bytes) -> Any:
    """Decode raw HTTP body bytes as strict JSON.

    Uses `parse_constant`? Actually, wait:
    If someone sends `{"value": NaN}`, rejecting `NaN` inside `json.loads`
    keeps the error crystal clear: we distinguish invalid JSON syntax from
    explicitly flagged `NON_STANDARD_JSON_CONSTANT` (NaN/Infinity).
    """
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            reason="INVALID_JSON",
            detail=f"Body is not valid UTF-8: {exc}",
        ) from exc

    if not text.strip():
        raise ValidationError(
            reason="INVALID_JSON",
            detail="Request body is empty.",
        )

    def _reject_constant(token: str) -> None:
        raise ValidationError(
            reason="NAN_OR_INF_JSON",
            detail=f"Non-standard JSON numeric constant {token!r} is not allowed.",
        )

    try:
        return json.loads(text, parse_constant=_reject_constant)
    except ValidationError:
        raise
    except json.JSONDecodeError as exc:
        raise ValidationError(
            reason="INVALID_JSON",
            detail=f"Malformed JSON payload: {exc.msg} (pos {exc.pos}).",
        ) from exc
