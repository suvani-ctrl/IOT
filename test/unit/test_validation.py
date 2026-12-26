import json
import re
from typing import Any

import pytest

from app.validation import (
    ValidationError,
    check_domain_rules,
    compute_idempotency_hash,
    ensure_correlation_id,
    generate_trace_id,
    parse_raw_json_bytes,
    validate_event_time,
    validate_numeric_value,
    validate_required_fields,
)
from framework.data.factories import build_telemetry


pytestmark = pytest.mark.unit


@pytest.fixture
def telemetry_payload() -> dict[str, Any]:
    return build_telemetry()


@pytest.fixture
def standard_device() -> dict[str, Any]:
    return {"device_id": "meter-1", "bidirectional_allowed": False}


def test_trace_id_is_unique_and_has_expected_format() -> None:
    trace_ids = {generate_trace_id() for _ in range(2)}

    assert len(trace_ids) == 2
    assert all(re.fullmatch(r"trace-[0-9a-f]{12}", trace_id) for trace_id in trace_ids)


def test_correlation_id_prefers_payload_value_and_trims_whitespace() -> None:
    correlation_id = ensure_correlation_id(" payload-id ", "header-id")

    assert correlation_id == "payload-id"


def test_correlation_id_uses_header_when_payload_value_is_missing() -> None:
    correlation_id = ensure_correlation_id("  ", " header-id ")

    assert correlation_id == "header-id"


def test_correlation_id_generates_trace_when_no_value_is_provided() -> None:
    correlation_id = ensure_correlation_id()

    assert re.fullmatch(r"trace-[0-9a-f]{12}", correlation_id)


def test_required_fields_accepts_factory_payload(telemetry_payload: dict[str, Any]) -> None:
    assert validate_required_fields(telemetry_payload) is telemetry_payload


@pytest.mark.parametrize("payload", [None, [], "telemetry"])
def test_required_fields_rejects_non_object_payload(payload: Any) -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_required_fields(payload)

    assert exc_info.value.reason == "INVALID_PAYLOAD_TYPE"


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        (field, invalid_value)
        for field in ("metric", "value", "unit", "event_time")
        for invalid_value in ("missing", None)
    ],
)
def test_required_fields_rejects_missing_or_null_values(
    telemetry_payload: dict[str, Any],
    field: str,
    invalid_value: str | None,
) -> None:
    if invalid_value == "missing":
        telemetry_payload.pop(field)
    else:
        telemetry_payload[field] = invalid_value

    with pytest.raises(ValidationError) as exc_info:
        validate_required_fields(telemetry_payload)

    assert exc_info.value.reason == "MISSING_FIELDS"
    assert field in exc_info.value.detail


@pytest.mark.parametrize("metric", [1, "", "  "])
def test_required_fields_rejects_invalid_metric(
    telemetry_payload: dict[str, Any],
    metric: Any,
) -> None:
    telemetry_payload["metric"] = metric

    with pytest.raises(ValidationError) as exc_info:
        validate_required_fields(telemetry_payload)

    assert exc_info.value.reason == "INVALID_METRIC"


@pytest.mark.parametrize(("value", "expected"), [(12, 12.0), (12.5, 12.5)])
def test_numeric_validation_normalizes_numbers(value: int | float, expected: float) -> None:
    assert validate_numeric_value(value) == expected


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (True, "BOOLEAN_VALUE"),
        (False, "BOOLEAN_VALUE"),
        ("12.5", "NON_NUMERIC_VALUE"),
        (None, "NON_NUMERIC_VALUE"),
    ],
)
def test_numeric_validation_rejects_non_numeric_values(value: Any, reason: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_numeric_value(value)

    assert exc_info.value.reason == reason


@pytest.mark.parametrize(("value", "reason"), [(float("nan"), "NAN_VALUE"), (float("inf"), "INF_VALUE"), (float("-inf"), "INF_VALUE")])
def test_numeric_validation_rejects_non_finite_values(value: float, reason: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_numeric_value(value)

    assert exc_info.value.reason == reason


@pytest.mark.parametrize(
    ("raw_timestamp", "expected"),
    [
        ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05Z"),
        ("2026-01-02T05:04:05+02:00", "2026-01-02T03:04:05Z"),
        ("2026-01-02T03:04:05", "2026-01-02T03:04:05Z"),
        (" 2026-01-02T03:04:05Z ", "2026-01-02T03:04:05Z"),
    ],
)
def test_event_time_is_canonicalized_to_utc(raw_timestamp: str, expected: str) -> None:
    assert validate_event_time(raw_timestamp) == expected


@pytest.mark.parametrize("raw_timestamp", [None, 123, "", "  ", "not-a-timestamp"])
def test_event_time_rejects_invalid_timestamps(raw_timestamp: Any) -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_event_time(raw_timestamp)

    assert exc_info.value.reason == "INVALID_TIMESTAMP"


def test_domain_rules_accept_valid_voltage(standard_device: dict[str, Any]) -> None:
    check_domain_rules("voltage", 230.0, "V", standard_device)


def test_domain_rules_reject_negative_voltage_for_standard_device(
    standard_device: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        check_domain_rules("voltage", -1.0, "V", standard_device)

    assert exc_info.value.reason == "NEGATIVE_VOLTAGE"


def test_domain_rules_allow_negative_voltage_for_bidirectional_device() -> None:
    check_domain_rules(
        "voltage",
        -1.0,
        "V",
        {"device_id": "solar-1", "bidirectional_allowed": True},
    )


def test_domain_rules_reject_temperature_below_absolute_zero(
    standard_device: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        check_domain_rules("temperature", -273.16, "C", standard_device)

    assert exc_info.value.reason == "BELOW_ABSOLUTE_ZERO"


def test_domain_rules_accept_absolute_zero(standard_device: dict[str, Any]) -> None:
    check_domain_rules("temperature", -273.15, "C", standard_device)


def test_idempotency_hash_is_stable_for_normalized_readings() -> None:
    first_hash = compute_idempotency_hash(
        "meter-1", " Voltage ", 230.0, "V", "2026-01-02T03:04:05Z"
    )
    equivalent_hash = compute_idempotency_hash(
        "meter-1", "voltage", 230.0, "V", "2026-01-02T03:04:05Z"
    )
    different_hash = compute_idempotency_hash(
        "meter-1", "voltage", 231.0, "V", "2026-01-02T03:04:05Z"
    )

    assert first_hash == equivalent_hash
    assert first_hash != different_hash
    assert re.fullmatch(r"[0-9a-f]{64}", first_hash)


@pytest.mark.parametrize("decoded", [{"metric": "voltage", "value": 230}, [1, 2]])
def test_raw_json_parser_decodes_json(decoded: Any) -> None:
    raw_bytes = json.dumps(decoded).encode("utf-8")

    assert parse_raw_json_bytes(raw_bytes) == decoded


@pytest.mark.parametrize(
    ("raw_bytes", "reason"),
    [
        (b"", "INVALID_JSON"),
        (b"  ", "INVALID_JSON"),
        (b"\xff", "INVALID_JSON"),
        (b'{"value":', "INVALID_JSON"),
        (b'{"value": NaN}', "NAN_OR_INF_JSON"),
        (b'{"value": Infinity}', "NAN_OR_INF_JSON"),
        (b'{"value": -Infinity}', "NAN_OR_INF_JSON"),
    ],
)
def test_raw_json_parser_rejects_invalid_input(raw_bytes: bytes, reason: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        parse_raw_json_bytes(raw_bytes)

    assert exc_info.value.reason == reason