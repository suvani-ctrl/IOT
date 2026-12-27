from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from framework.clients import PlatformClient, TelemetryClient
from framework.data.factories import build_telemetry, utc_iso
from framework.fixtures import make_unique_id


pytestmark = pytest.mark.e2e


def _reading(value: float, event_time: str) -> dict[str, Any]:
    return build_telemetry(
        value=value,
        event_time=event_time,
        event_id=make_unique_id("evt"),
    )


def test_latest_stays_after_older_reading_and_advances_for_newer_reading(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
) -> None:
    settings = client.app.state.settings
    latest_time = utc_iso(offset_seconds=180)
    older_time = utc_iso(offset_seconds=60)
    newer_time = utc_iso(offset_seconds=300)
    latest_payload = _reading(230.0, latest_time)
    older_payload = _reading(220.0, older_time)
    newer_payload = _reading(240.0, newer_time)

    first_response = telemetry.send_json(settings.seed_pwr_1_token, latest_payload)
    older_response = telemetry.send_json(settings.seed_pwr_1_token, older_payload)

    assert first_response.status_code == older_response.status_code == 200
    assert first_response.json()["accepted"] == older_response.json()["accepted"] == 1
    assert first_response.json()["results"][0]["latest_updated"] is True
    assert older_response.json()["results"][0]["latest_updated"] is False
    assert older_response.json()["quarantined"] == 0

    latest_after_older = platform.get_latest("PWR-1", settings.seed_tenant_a_api_key)
    assert latest_after_older.status_code == 200
    assert latest_after_older.json()["latest"]["voltage"]["value"] == 230.0
    assert latest_after_older.json()["latest"]["voltage"]["event_time"] == latest_time

    newer_response = telemetry.send_json(settings.seed_pwr_1_token, newer_payload)
    assert newer_response.status_code == 200
    assert newer_response.json()["accepted"] == 1
    assert newer_response.json()["results"][0]["latest_updated"] is True

    latest = platform.get_latest("PWR-1", settings.seed_tenant_a_api_key)
    history = platform.get_history(
        "PWR-1",
        settings.seed_tenant_a_api_key,
        metric="voltage",
    )
    quarantine = platform.get_quarantine(api_key=settings.seed_tenant_a_api_key)

    assert latest.status_code == history.status_code == quarantine.status_code == 200
    latest_reading = latest.json()["latest"]["voltage"]
    assert latest_reading["value"] == 240.0
    assert latest_reading["event_time"] == newer_time
    history_readings = history.json()["readings"]
    assert len(history_readings) == 3
    assert [reading["event_time"] for reading in history_readings] == [
        newer_time,
        latest_time,
        older_time,
    ]
    assert {reading["event_id"] for reading in history_readings} == {
        latest_payload["event_id"],
        older_payload["event_id"],
        newer_payload["event_id"],
    }
    assert quarantine.json()["count"] == 0


@pytest.mark.parametrize(
    "timestamp_form",
    [
        pytest.param("same-string", id="identical-timestamp"),
        pytest.param("equivalent-offset", id="equivalent-timezone-offset"),
    ],
)
def test_equal_instants_allow_later_arrival_to_update_latest(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    timestamp_form: str,
) -> None:
    settings = client.app.state.settings
    timestamp = utc_iso(offset_seconds=120)
    if timestamp_form == "equivalent-offset":
        later_representation = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        ).astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat()
    else:
        later_representation = timestamp

    first = _reading(230.0, timestamp)
    second = _reading(231.0, later_representation)
    first_response = telemetry.send_json(settings.seed_pwr_1_token, first)
    second_response = telemetry.send_json(settings.seed_pwr_1_token, second)

    assert first_response.status_code == second_response.status_code == 200
    assert first_response.json()["results"][0]["latest_updated"] is True
    assert second_response.json()["results"][0]["latest_updated"] is True
    assert second_response.json()["quarantined"] == 0

    latest = platform.get_latest("PWR-1", settings.seed_tenant_a_api_key)
    history = platform.get_history(
        "PWR-1",
        settings.seed_tenant_a_api_key,
        metric="voltage",
    )

    assert latest.status_code == history.status_code == 200
    latest_reading = latest.json()["latest"]["voltage"]
    assert latest_reading["value"] == 231.0
    assert latest_reading["event_id"] == second["event_id"]
    history_readings = history.json()["readings"]
    assert len(history_readings) == 2
    assert {reading["event_id"] for reading in history_readings} == {
        first["event_id"],
        second["event_id"],
    }
    assert {reading["event_time"] for reading in history_readings} == {timestamp}


def test_ordering_is_independent_per_device_and_tenant(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    register_device: Callable[[str, bool], dict[str, Any]],
) -> None:
    settings = client.app.state.settings
    tenant_a_device_one = register_device(settings.seed_tenant_a_api_key, False)
    tenant_a_device_two = register_device(settings.seed_tenant_a_api_key, False)
    tenant_b_device = register_device(settings.seed_tenant_b_api_key, False)

    scenarios = [
        (
            tenant_a_device_one,
            settings.seed_tenant_a_api_key,
            [
                _reading(230.0, utc_iso(offset_seconds=300)),
                _reading(220.0, utc_iso(offset_seconds=100)),
            ],
            [True, False],
        ),
        (
            tenant_a_device_two,
            settings.seed_tenant_a_api_key,
            [
                _reading(115.0, utc_iso(offset_seconds=75)),
                _reading(120.0, utc_iso(offset_seconds=150)),
            ],
            [True, True],
        ),
        (
            tenant_b_device,
            settings.seed_tenant_b_api_key,
            [
                _reading(460.0, utc_iso(offset_seconds=200)),
                _reading(450.0, utc_iso(offset_seconds=50)),
            ],
            [True, False],
        ),
    ]

    for device, _, readings, expected_latest_updated in scenarios:
        responses = [
            telemetry.send_json(device["access_token"], reading)
            for reading in readings
        ]
        assert all(response.status_code == 200 for response in responses)
        assert all(
            (
                response.json()["accepted"],
                response.json()["duplicate"],
                response.json()["quarantined"],
            )
            == (1, 0, 0)
            for response in responses
        )
        assert [
            response.json()["results"][0]["latest_updated"]
            for response in responses
        ] == expected_latest_updated

    for device, api_key, readings, _ in scenarios:
        latest = platform.get_latest(device["device_id"], api_key)
        history = platform.get_history(device["device_id"], api_key, metric="voltage")
        assert latest.status_code == history.status_code == 200
        latest_payload = max(readings, key=lambda reading: reading["event_time"])
        assert latest.json()["latest"]["voltage"]["value"] == latest_payload["value"]
        assert latest.json()["latest"]["voltage"]["event_time"] == latest_payload["event_time"]
        history_readings = history.json()["readings"]
        assert len(history_readings) == len(readings)
        assert [reading["event_time"] for reading in history_readings] == sorted(
            (reading["event_time"] for reading in readings),
            reverse=True,
        )
        assert {reading["event_id"] for reading in history_readings} == {
            reading["event_id"] for reading in readings
        }

    assert platform.get_latest(
        tenant_a_device_one["device_id"],
        settings.seed_tenant_b_api_key,
    ).status_code == 404
    assert platform.get_latest(
        tenant_b_device["device_id"],
        settings.seed_tenant_a_api_key,
    ).status_code == 404


def test_out_of_order_readings_in_a_batch_are_all_stored_but_latest_is_max_timestamp(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
) -> None:
    settings = client.app.state.settings
    oldest_time = utc_iso(offset_seconds=60)
    newest_time = utc_iso(offset_seconds=300)
    middle_time = utc_iso(offset_seconds=180)
    readings = [
        _reading(220.0, oldest_time),
        _reading(240.0, newest_time),
        _reading(230.0, middle_time),
    ]

    response = telemetry.send_json(settings.seed_pwr_1_token, readings)

    assert response.status_code == 200
    result = response.json()
    assert (result["accepted"], result["duplicate"], result["quarantined"]) == (3, 0, 0)
    assert [item["latest_updated"] for item in result["results"]] == [True, True, False]

    latest = platform.get_latest("PWR-1", settings.seed_tenant_a_api_key)
    history = platform.get_history(
        "PWR-1",
        settings.seed_tenant_a_api_key,
        metric="voltage",
    )
    quarantine = platform.get_quarantine(api_key=settings.seed_tenant_a_api_key)

    assert latest.status_code == history.status_code == quarantine.status_code == 200
    latest_reading = latest.json()["latest"]["voltage"]
    assert latest_reading["value"] == 240.0
    assert latest_reading["event_time"] == newest_time
    history_readings = history.json()["readings"]
    assert len(history_readings) == 3
    assert [reading["event_time"] for reading in history_readings] == [
        newest_time,
        middle_time,
        oldest_time,
    ]
    assert {reading["event_id"] for reading in history_readings} == {
        reading["event_id"] for reading in readings
    }
    assert quarantine.json()["count"] == 0
