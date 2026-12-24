"""Pure unit tests for normalized idempotency keys and memory adapter rules."""
"file for idempotency tests "
import pytest

from adapters.memory import InMemoryTelemetryStore
from app.units import normalize_unit
from app.validation import compute_idempotency_hash, validate_event_time


@pytest.mark.unit
def test_idempotency_hash_matches_after_unit_and_tz_normalization():
    # Event arrives first as 1.0 kV at +02:00, retry arrives as 1000 V at Z.
    val_a, unit_a = normalize_unit(1.0, "kV")
    ts_a = validate_event_time("2026-06-01T12:00:00+02:00")

    val_b, unit_b = normalize_unit(1000.0, "V")
    ts_b = validate_event_time("2026-06-01T10:00:00Z")

    hash_a = compute_idempotency_hash("PWR-1", "voltage", val_a, unit_a, ts_a)
    hash_b = compute_idempotency_hash("PWR-1", "voltage", val_b, unit_b, ts_b)
    assert hash_a == hash_b


@pytest.mark.unit
def test_idempotency_hash_differs_on_conflicting_value():
    val_a, unit_a = normalize_unit(1.0, "kV")
    val_b, unit_b = normalize_unit(1.1, "kV")
    ts = "2026-06-01T10:00:00Z"

    hash_a = compute_idempotency_hash("PWR-1", "voltage", val_a, unit_a, ts)
    hash_b = compute_idempotency_hash("PWR-1", "voltage", val_b, unit_b, ts)
    assert hash_a != hash_b


@pytest.mark.unit
def test_in_memory_store_guards_latest_against_out_of_order_writes():
    store = InMemoryTelemetryStore()
    newer = {
        "tenant_id": "tenant-a",
        "device_id": "TEMP-001",
        "metric": "temperature",
        "value": 25.0,
        "unit": "C",
        "event_time": "2026-06-01T10:05:00Z",
        "correlation_id": "cid-new",
        "ingested_at": "2026-06-01T10:05:01Z",
        "event_id": "e-new",
    }
    older = {
        **newer,
        "value": 19.0,
        "event_time": "2026-06-01T10:00:00Z",
        "correlation_id": "cid-old",
        "event_id": "e-old",
    }

    res1 = store.write_reading(newer)
    res2 = store.write_reading(older)

    assert res1["latest_updated"] is True
    assert res2["latest_updated"] is False
    assert store.get_latest("tenant-a", "TEMP-001")["temperature"]["value"] == 25.0
    assert len(store.get_history("tenant-a", "TEMP-001")) == 2
