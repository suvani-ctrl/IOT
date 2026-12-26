from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from framework.clients import PlatformClient, TelemetryClient
from framework.data.factories import (
    build_mixed_batch,
    build_poison_boolean,
    build_poison_inf,
    build_poison_missing_fields,
    build_poison_nan,
)


pytestmark = pytest.mark.e2e


@pytest.fixture
def client() -> TestClient:
    app = create_app(
        settings=Settings(storage_mode="memory"),
        seed_demo_data=False,
    )
    return TestClient(app)


@pytest.mark.parametrize(
    ("payload", "expected_reason", "correlation_id"),
    [
        pytest.param(
            build_poison_boolean(correlation_id="cid-bool"),
            "BOOLEAN_VALUE",
            "cid-bool",
            id="boolean-value",
        ),
        pytest.param(
            build_poison_nan(correlation_id="cid-nan"),
            "NAN_OR_INF_JSON",
            "cid-nan",
            id="nan-value",
        ),
        pytest.param(
            build_poison_inf(correlation_id="cid-inf"),
            "NAN_OR_INF_JSON",
            "cid-inf",
            id="infinite-value",
        ),
        pytest.param(
            build_poison_missing_fields(correlation_id="cid-missing"),
            "MISSING_FIELDS",
            "cid-missing",
            id="missing-fields",
        ),
        pytest.param(
            b'{"metric":',
            "INVALID_JSON",
            "cid-malformed",
            id="malformed-json",
        ),
    ],
)
def test_poison_pills_are_quarantined_end_to_end(
    client: TestClient,
    payload: dict[str, Any] | bytes,
    expected_reason: str,
    correlation_id: str,
) -> None:
    settings = client.app.state.settings
    telemetry = TelemetryClient(client)
    platform = PlatformClient(client)

    if isinstance(payload, bytes):
        response = telemetry.send_raw(
            settings.seed_pwr_1_token,
            payload,
            correlation_id=correlation_id,
        )
    else:
        response = telemetry.send_json(
            settings.seed_pwr_1_token,
            payload,
            correlation_id=correlation_id,
        )

    assert response.status_code == 200
    result = response.json()
    assert result["accepted"] == 0
    assert result["quarantined"] == 1
    assert result["results"][0]["status"] == "quarantined"
    assert result["results"][0]["reason"] == expected_reason

    history = platform.get_history(
        "PWR-1",
        settings.seed_tenant_a_api_key,
    )
    quarantine = platform.get_quarantine(api_key=settings.seed_tenant_a_api_key)

    assert history.status_code == 200
    assert history.json()["readings"] == []
    assert quarantine.status_code == 200
    assert quarantine.json()["count"] == 1
    assert quarantine.json()["items"][0]["reason"] == expected_reason
    assert quarantine.json()["items"][0]["correlation_id"] == correlation_id


def test_mixed_batch_processes_valid_readings_around_poison_pills(
    client: TestClient,
) -> None:
    settings = client.app.state.settings
    telemetry = TelemetryClient(client)
    platform = PlatformClient(client)

    response = telemetry.send_json(
        settings.seed_pwr_1_token,
        build_mixed_batch(),
    )

    assert response.status_code == 200
    result = response.json()
    assert result["accepted"] == 2
    assert result["quarantined"] == 2
    assert [item["status"] for item in result["results"]] == [
        "accepted",
        "quarantined",
        "quarantined",
        "accepted",
    ]
    assert [item["reason"] for item in result["results"][1:3]] == [
        "BOOLEAN_VALUE",
        "NEGATIVE_VOLTAGE",
    ]

    history = platform.get_history(
        "PWR-1",
        settings.seed_tenant_a_api_key,
    )
    quarantine = platform.get_quarantine(api_key=settings.seed_tenant_a_api_key)

    assert history.status_code == 200
    readings = history.json()["readings"]
    assert len(readings) == 2
    assert {reading["metric"] for reading in readings} == {"voltage", "temperature"}
    assert quarantine.status_code == 200
    assert quarantine.json()["count"] == 2
    assert {item["correlation_id"] for item in quarantine.json()["items"]} == {
        "cid-bad-1",
        "cid-negv-1",
    }