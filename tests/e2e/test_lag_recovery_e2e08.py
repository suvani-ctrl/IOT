"""E2E-08: Consumer pause, lag buildup, resume, offset drain, and recovery."""

import pytest

from framework.data.factories import build_telemetry, utc_iso
from framework.fixtures.polling import wait_for


@pytest.mark.e2e
def test_pause_accumulates_lag_and_resume_drains_offsets_in_order(
    platform_client, telemetry_client, tenant_a_key, temp_device, admin_token
):
    # 1. Pause consumer
    pause_resp = platform_client.pause_consumer(api_key=admin_token)
    assert pause_resp.status_code == 200
    assert pause_resp.json()["paused"] is True

    # 2. Send 3 readings while paused -> queued (202), lag grows to 3
    for i in range(3):
        resp = telemetry_client.send_json(
            temp_device["access_token"],
            build_telemetry(
                metric="voltage",
                value=220.0 + i,
                unit="V",
                event_time=utc_iso(offset_seconds=i),
            ),
        )
        assert resp.status_code == 202
        assert resp.json()["status"] == "queued"

    lag_during_pause = platform_client.get_lag(api_key=admin_token).json()
    assert lag_during_pause["paused"] is True
    assert lag_during_pause["lag"] == 3

    # Not yet visible in latest telemetry while paused.
    latest_paused = platform_client.get_latest(temp_device["device_id"], tenant_a_key).json()
    assert latest_paused["latest"] == {}

    # 3. Resume consumer (tiny drain_delay_ms=10 simulates async catch-up)
    resume_resp = platform_client.resume_consumer(api_key=admin_token, drain_delay_ms=10)
    assert resume_resp.status_code == 200

    # 4. Poll with wait_for() instead of hardcoded sleep!
    wait_for(
        lambda: platform_client.get_lag(api_key=admin_token).json()["lag"] == 0,
        timeout=5.0,
        interval=0.02,
        description="consumer lag to drain back to 0",
    )

    final_lag = platform_client.get_lag(api_key=admin_token).json()
    assert final_lag["paused"] is False
    assert final_lag["committed_offset"] == final_lag["latest_offset"]

    # 5. All 3 readings persisted and newest (222.0 V) is latest.
    latest_after = platform_client.get_latest(temp_device["device_id"], tenant_a_key).json()
    assert latest_after["latest"]["voltage"]["value"] == 222.0
    history = platform_client.get_history(temp_device["device_id"], tenant_a_key).json()
    assert len(history["readings"]) == 3
