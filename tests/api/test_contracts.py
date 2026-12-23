"""API contract tests using Pydantic schemas (`framework/data/schemas.py`)."""

import pytest

from framework.data.factories import build_telemetry
from framework.data.schemas import (
    DeviceSchema,
    IngestionResponseSchema,
    LagStatusSchema,
    LatestTelemetryResponseSchema,
    QuarantineListSchema,
)


@pytest.mark.api
def test_device_response_matches_schema(platform_client, tenant_a_key):
    resp = platform_client.get_device("PWR-1", tenant_a_key)
    assert resp.status_code == 200
    device = DeviceSchema.model_validate(resp.json())
    assert device.device_id == "PWR-1"
    assert device.bidirectional_allowed is False


@pytest.mark.api
def test_ingestion_and_latest_responses_match_schemas(
    platform_client, telemetry_client, tenant_a_key, temp_device
):
    payload = build_telemetry(metric="voltage", value=1.2, unit="kV")
    ingest_resp = telemetry_client.send_json(temp_device["access_token"], payload)
    assert ingest_resp.status_code == 200
    ingest_model = IngestionResponseSchema.model_validate(ingest_resp.json())
    assert ingest_model.accepted == 1
    assert ingest_model.results[0].value == 1200.0
    assert ingest_model.results[0].unit == "V"

    latest_resp = platform_client.get_latest(temp_device["device_id"], tenant_a_key)
    assert latest_resp.status_code == 200
    latest_model = LatestTelemetryResponseSchema.model_validate(latest_resp.json())
    assert latest_model.latest["voltage"].value == 1200.0


@pytest.mark.api
def test_quarantine_and_lag_responses_match_schemas(platform_client, admin_token):
    q_resp = platform_client.get_quarantine(api_key=admin_token)
    assert q_resp.status_code == 200
    QuarantineListSchema.model_validate(q_resp.json())

    lag_resp = platform_client.get_lag(api_key=admin_token)
    assert lag_resp.status_code == 200
    LagStatusSchema.model_validate(lag_resp.json())
