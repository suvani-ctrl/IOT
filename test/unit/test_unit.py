import json
from typing import Any

import pytest

from adapters.memory import InMemoryMetadataStore, InMemoryTelemetryStore
from app.ingestion import IngestionService
from app.units import convert_unit, normalize_unit


pytestmark = pytest.mark.unit


@pytest.fixture
def ingestion_service() -> IngestionService:
    metadata = InMemoryMetadataStore()
    metadata.upsert_device(
        {
            "device_id": "METER-1",
            "tenant_id": "tenant-a",
            "access_token": "test-device-token",
            "bidirectional_allowed": False,
        }
    )
    return IngestionService(metadata, InMemoryTelemetryStore())


@pytest.fixture
def telemetry_payload() -> dict[str, Any]:
    return {
        "metric": "voltage",
        "value": 1.0,
        "unit": "kV",
        "event_time": "2026-01-02T03:04:05Z",
        "event_id": "unit-test-event",
    }


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (500, "mV", (0.5, "V")),
        (1.5, "kV", (1500.0, "V")),
        (68, "F", (20.0, "C")),
        (273.15, "K", (0.0, "C")),
        (1000, "mA", (1.0, "A")),
        (2, "kA", (2000.0, "A")),
        (1.5, "kW", (1500.0, "W")),
        (1, "MW", (1_000_000.0, "W")),
    ],
)
def test_normalize_unit_converts_to_canonical_unit(
    value: float,
    unit: str,
    expected: tuple[float, str],
) -> None:
    assert normalize_unit(value, unit) == expected


@pytest.mark.parametrize(
    ("value", "from_unit", "to_unit", "expected"),
    [
        (1000, "V", "kV", 1.0),
        (1, "kV", "V", 1000.0),
        (68, "F", "C", 20.0),
        (20, "C", "F", 68.0),
        (1000, "W", "kW", 1.0),
    ],
)
def test_convert_unit_converts_compatible_units(
    value: float,
    from_unit: str,
    to_unit: str,
    expected: float,
) -> None:
    assert convert_unit(value, from_unit, to_unit) == expected


@pytest.mark.parametrize(
    ("value", "from_unit", "to_unit"),
    [(1, "V", "C"), (1, "unknown", "V"), (1, "V", "unknown")],
)
def test_convert_unit_rejects_unsupported_or_incompatible_units(
    value: float,
    from_unit: str,
    to_unit: str,
) -> None:
    with pytest.raises(ValueError):
        convert_unit(value, from_unit, to_unit)


def test_ingestion_quarantines_unsupported_unit_with_http_success_status(
    ingestion_service: IngestionService,
    telemetry_payload: dict[str, Any],
) -> None:
    invalid_payload = {**telemetry_payload, "unit": "widgets"}
    status_code, response = ingestion_service.submit_raw(
        device_token="test-device-token",
        raw_body=json.dumps(invalid_payload).encode("utf-8"),
    )

    assert status_code == 200
    assert response["quarantined"] == 1
    assert response["results"][0]["reason"] == "UNSUPPORTED_UNIT"