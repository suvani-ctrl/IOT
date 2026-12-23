"""E2E-03: Idempotency & conflict detection AFTER unit normalization."""

import pytest

from framework.data.factories import build_telemetry, utc_iso


@pytest.mark.e2e
def test_duplicate_event_with_equivalent_unit_is_ignored(
    platform_client, telemetry_client, tenant_a_key, temp_device
):
    event_id = "evt-idem-same-001"
    ts = utc_iso()

    # First delivery in kV
    first = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="voltage", value=1.0, unit="kV", event_time=ts, event_id=event_id),
    )
    assert first.json()["accepted"] == 1

    # Retry delivery with identical meaning in V (1000 V == 1.0 kV)
    retry = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="voltage", value=1000.0, unit="V", event_time=ts, event_id=event_id),
    )
    assert retry.status_code == 200
    assert retry.json()["duplicate"] == 1
    assert retry.json()["accepted"] == 0
    assert retry.json()["quarantined"] == 0

    # History must contain only ONE reading (no double write).
    history = platform_client.get_history(temp_device["device_id"], tenant_a_key).json()
    assert len(history["readings"]) == 1


@pytest.mark.e2e
def test_same_event_id_with_conflicting_payload_is_quarantined(
    platform_client, telemetry_client, tenant_a_key, temp_device
):
    event_id = "evt-idem-conflict-001"
    ts = utc_iso()

    first = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="voltage", value=1.0, unit="kV", event_time=ts, event_id=event_id),
    )
    assert first.json()["accepted"] == 1

    # Same event_id, DIFFERENT normalized value (1.1 kV != 1.0 kV)
    conflict = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(
            metric="voltage",
            value=1.1,
            unit="kV",
            event_time=ts,
            event_id=event_id,
            correlation_id="cid-conflict-check",
        ),
    )
    assert conflict.status_code == 200
    assert conflict.json()["quarantined"] == 1
    assert conflict.json()["results"][0]["reason"] == "IDEMPOTENCY_CONFLICT"

    # Latest reading must remain the original 1000.0 V.
    latest = platform_client.get_latest(temp_device["device_id"], tenant_a_key).json()
    assert latest["latest"]["voltage"]["value"] == 1000.0

    # Quarantine entry preserves our correlation_id.
    q_items = platform_client.get_quarantine(api_key=tenant_a_key).json()["items"]
    matching = [i for i in q_items if i["correlation_id"] == "cid-conflict-check"]
    assert len(matching) == 1
    assert matching[0]["reason"] == "IDEMPOTENCY_CONFLICT"
