import json
from typing import Any

import pytest

from adapters.memory import InMemoryMetadataStore, InMemoryTelemetryStore
from app.ingestion import IngestionService


pytestmark = pytest.mark.unit


@pytest.fixture
def device_token() -> str:
    return "test-device-token"


@pytest.fixture
def ingestion_service(device_token: str) -> IngestionService:
    metadata = InMemoryMetadataStore()
    metadata.upsert_device(
        {
            "device_id": "METER-1",
            "tenant_id": "tenant-a",
            "access_token": device_token,
            "bidirectional_allowed": False,
        }
    )
    return IngestionService(metadata, InMemoryTelemetryStore())


@pytest.fixture
def telemetry_payload() -> dict[str, Any]:
    return {
        "metric": "voltage",
        "value": 230.0,
        "unit": "V",
        "event_time": "2026-01-02T03:04:05Z",
        "event_id": "event-idempotency-1",
    }


def _submit(
    ingestion_service: IngestionService,
    device_token: str,
    payload: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    return ingestion_service.submit_raw(
        device_token=device_token,
        raw_body=json.dumps(payload).encode("utf-8"),
    )


def test_identical_retry_returns_duplicate_without_writing_again(
    ingestion_service: IngestionService,
    device_token: str,
    telemetry_payload: dict[str, Any],
) -> None:
    first_status, first = _submit(ingestion_service, device_token, telemetry_payload)
    retry_status, retry = _submit(ingestion_service, device_token, telemetry_payload)

    assert first_status == 200
    assert first["accepted"] == 1
    assert retry_status == 200
    assert retry["duplicate"] == 1
    assert retry["results"][0]["status"] == "duplicate"
    assert len(ingestion_service.telemetry.get_history("tenant-a", "METER-1")) == 1


@pytest.mark.parametrize(
    ("first_value", "first_unit", "retry_value", "retry_unit", "retry_time"),
    [
        (1.0, "kV", 1000.0, "V", "2026-01-02T03:04:05Z"),
        (230.0, "V", 230.0, "V", "2026-01-02T05:04:05+02:00"),
    ],
)
def test_normalized_equivalent_retry_returns_duplicate(
    ingestion_service: IngestionService,
    device_token: str,
    telemetry_payload: dict[str, Any],
    first_value: float,
    first_unit: str,
    retry_value: float,
    retry_unit: str,
    retry_time: str,
) -> None:
    first_payload = {
        **telemetry_payload,
        "value": first_value,
        "unit": first_unit,
    }
    retry_payload = {
        **telemetry_payload,
        "value": retry_value,
        "unit": retry_unit,
        "event_time": retry_time,
    }

    first_status, first = _submit(ingestion_service, device_token, first_payload)
    retry_status, retry = _submit(ingestion_service, device_token, retry_payload)

    assert first_status == 200
    assert first["accepted"] == 1
    assert retry_status == 200
    assert retry["duplicate"] == 1
    assert retry["results"][0]["status"] == "duplicate"


def test_reused_event_id_with_changed_value_is_quarantined(
    ingestion_service: IngestionService,
    device_token: str,
    telemetry_payload: dict[str, Any],
) -> None:
    first_status, first = _submit(ingestion_service, device_token, telemetry_payload)
    conflicting_payload = {**telemetry_payload, "value": 231.0}
    conflict_status, conflict = _submit(
        ingestion_service,
        device_token,
        conflicting_payload,
    )

    assert first_status == 200
    assert first["accepted"] == 1
    assert conflict_status == 200
    assert conflict["quarantined"] == 1
    assert conflict["results"][0]["reason"] == "IDEMPOTENCY_CONFLICT"