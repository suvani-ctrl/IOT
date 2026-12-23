"""E2E-07: Poison pills, quarantine, correlation_id preservation, and batch resilience."""

import pytest

from framework.data.factories import (
    build_mixed_batch,
    build_poison_inf,
    build_poison_missing_fields,
    build_poison_nan,
    build_telemetry,
)


@pytest.mark.e2e
def test_non_json_payload_is_quarantined_with_fallback_trace_id(
    platform_client, telemetry_client, temp_device, admin_token
):
    resp = telemetry_client.send_raw(temp_device["access_token"], b"<<<NOT-JSON>>>")
    assert resp.status_code == 200
    body = resp.json()
    assert body["quarantined"] == 1
    result = body["results"][0]
    assert result["reason"] == "INVALID_JSON"
    assert result["correlation_id"].startswith("trace-")

    q_items = platform_client.get_quarantine(api_key=admin_token).json()["items"]
    assert any(i["correlation_id"] == result["correlation_id"] for i in q_items)


@pytest.mark.e2e
def test_unknown_device_token_is_quarantined_without_crashing(
    platform_client, telemetry_client, admin_token
):
    resp = telemetry_client.send_json(
        "tok-does-not-exist",
        build_telemetry(metric="voltage", value=230.0, unit="V", correlation_id="cid-unknown"),
    )
    assert resp.status_code == 200
    assert resp.json()["quarantined"] == 1
    assert resp.json()["results"][0]["reason"] == "UNKNOWN_DEVICE"

    q_items = platform_client.get_quarantine(api_key=admin_token).json()["items"]
    assert any(i["correlation_id"] == "cid-unknown" for i in q_items)


@pytest.mark.e2e
def test_nan_inf_and_missing_fields_are_quarantined(telemetry_client, temp_device):
    for payload, expected_reason in [
        (build_poison_nan(correlation_id="cid-nan"), "NAN_OR_INF_JSON"),
        (build_poison_inf(correlation_id="cid-inf"), "NAN_OR_INF_JSON"),
        (build_poison_missing_fields(correlation_id="cid-missing"), "MISSING_FIELDS"),
    ]:
        resp = telemetry_client.send_json(temp_device["access_token"], payload)
        assert resp.status_code == 200
        assert resp.json()["quarantined"] == 1
        assert resp.json()["results"][0]["reason"] == expected_reason


@pytest.mark.e2e
def test_mixed_batch_quarantines_poison_pills_while_valid_items_keep_flowing(
    platform_client, telemetry_client, tenant_a_key, temp_device
):
    batch = build_mixed_batch(
        good_cid="cid-batch-good",
        bad_cid="cid-batch-bool",
        neg_v_cid="cid-batch-negv",
    )
    resp = telemetry_client.send_json(temp_device["access_token"], batch)
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] == 2
    assert body["quarantined"] == 2

    reasons = {r["correlation_id"]: r["reason"] for r in body["results"] if r["status"] == "quarantined"}
    assert reasons == {
        "cid-batch-bool": "BOOLEAN_VALUE",
        "cid-batch-negv": "NEGATIVE_VOLTAGE",
    }

    # Valid readings (including 68 F normalized to 20 C!) reached latest telemetry.
    latest = platform_client.get_latest(temp_device["device_id"], tenant_a_key).json()["latest"]
    assert latest["voltage"]["value"] == 240.0
    assert latest["temperature"]["value"] == 20.0
    assert latest["temperature"]["unit"] == "C"


@pytest.mark.e2e
def test_bidirectional_device_allows_negative_voltage(
    platform_client, telemetry_client, tenant_a_key, bidirectional_device
):
    resp = telemetry_client.send_json(
        bidirectional_device["access_token"],
        build_telemetry(metric="voltage", value=-48.0, unit="V"),
    )
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 1

    latest = platform_client.get_latest(bidirectional_device["device_id"], tenant_a_key).json()
    assert latest["latest"]["voltage"]["value"] == -48.0
