"""E2E-04: Out-of-order timestamps preserve history without overwriting latest."""

import pytest

from framework.data.factories import build_telemetry


@pytest.mark.e2e
def test_older_event_time_is_stored_in_history_but_never_overwrites_latest(
    platform_client, telemetry_client, tenant_a_key, temp_device
):
    newer_ts = "2026-06-01T12:05:00Z"
    older_ts = "2026-06-01T12:00:00Z"

    r1 = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="temperature", value=25.0, unit="C", event_time=newer_ts),
    )
    assert r1.json()["results"][0]["latest_updated"] is True

    # Arrives late!
    r2 = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="temperature", value=18.0, unit="C", event_time=older_ts),
    )
    assert r2.json()["accepted"] == 1
    assert r2.json()["results"][0]["latest_updated"] is False

    # Latest MUST still be 25.0 C at 12:05:00Z.
    latest = platform_client.get_latest(temp_device["device_id"], tenant_a_key).json()
    assert latest["latest"]["temperature"]["value"] == 25.0
    assert latest["latest"]["temperature"]["event_time"] == newer_ts

    # History MUST contain BOTH readings sorted newest-first.
    history = platform_client.get_history(
        temp_device["device_id"], tenant_a_key, metric="temperature"
    ).json()["readings"]
    assert len(history) == 2
    assert [row["value"] for row in history] == [25.0, 18.0]
