"""Pure unit tests for poison-pill guards and domain validation (`app/validation.py`)."""

import pytest

from app.validation import (
    ValidationError,
    check_domain_rules,
    ensure_correlation_id,
    parse_raw_json_bytes,
    validate_event_time,
    validate_numeric_value,
    validate_required_fields,
)


@pytest.mark.unit
@pytest.mark.parametrize("bad_bool", [True, False])
def test_rejects_booleans_even_though_bool_is_int_subclass(bad_bool):
    with pytest.raises(ValidationError) as exc_info:
        validate_numeric_value(bad_bool)
    assert exc_info.value.reason == "BOOLEAN_VALUE"


@pytest.mark.unit
def test_rejects_nan_and_infinity():
    with pytest.raises(ValidationError) as nan_exc:
        validate_numeric_value(float("nan"))
    assert nan_exc.value.reason == "NAN_VALUE"

    with pytest.raises(ValidationError) as inf_exc:
        validate_numeric_value(float("inf"))
    assert inf_exc.value.reason == "INF_VALUE"

    with pytest.raises(ValidationError) as ninf_exc:
        validate_numeric_value(float("-inf"))
    assert ninf_exc.value.reason == "INF_VALUE"


@pytest.mark.unit
@pytest.mark.parametrize("bad_type", ["230", None, [1], {"v": 1}])
def test_rejects_non_numeric_types(bad_type):
    with pytest.raises(ValidationError) as exc_info:
        validate_numeric_value(bad_type)
    assert exc_info.value.reason == "NON_NUMERIC_VALUE"


@pytest.mark.unit
def test_accepts_valid_int_and_float():
    assert validate_numeric_value(230) == 230.0
    assert validate_numeric_value(-12.5) == -12.5
    assert validate_numeric_value(0) == 0.0


@pytest.mark.unit
def test_parse_raw_json_rejects_malformed_and_nan_tokens():
    with pytest.raises(ValidationError) as malformed:
        parse_raw_json_bytes(b"{not-json")
    assert malformed.value.reason == "INVALID_JSON"

    with pytest.raises(ValidationError) as nan_tok:
        parse_raw_json_bytes(b'{"metric":"voltage","value":NaN}')
    assert nan_tok.value.reason == "NAN_OR_INF_JSON"


@pytest.mark.unit
def test_missing_required_fields_reported_clearly():
    with pytest.raises(ValidationError) as exc_info:
        validate_required_fields({"metric": "voltage"})
    assert exc_info.value.reason == "MISSING_FIELDS"
    assert "value" in exc_info.value.detail
    assert "unit" in exc_info.value.detail


@pytest.mark.unit
def test_negative_voltage_rule_respects_bidirectional_flag():
    uni_meter = {"device_id": "PWR-1", "bidirectional_allowed": False}
    bi_meter = {"device_id": "INV-1", "bidirectional_allowed": True}

    with pytest.raises(ValidationError) as exc_info:
        check_domain_rules("voltage", -10.0, "V", uni_meter)
    assert exc_info.value.reason == "NEGATIVE_VOLTAGE"

    # Allowed on bidirectional inverter — should not raise.
    check_domain_rules("voltage", -10.0, "V", bi_meter)


@pytest.mark.unit
def test_correlation_id_preserves_existing_or_generates_fallback():
    assert ensure_correlation_id("cid-123", "hdr-999") == "cid-123"
    assert ensure_correlation_id(None, "hdr-999") == "hdr-999"
    fallback = ensure_correlation_id(None, None)
    assert fallback.startswith("trace-")


@pytest.mark.unit
def test_validate_event_time_normalizes_timezone_to_utc_z():
    # 12:00+02:00 is identical to 10:00Z.
    assert validate_event_time("2026-06-01T12:00:00+02:00") == "2026-06-01T10:00:00Z"
    assert validate_event_time("2026-06-01T10:00:00Z") == "2026-06-01T10:00:00Z"
