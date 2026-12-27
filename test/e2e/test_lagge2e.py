from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from framework.clients import PlatformClient, TelemetryClient
from framework.data.factories import build_mixed_batch, build_telemetry, utc_iso
from framework.fixtures import make_unique_id, wait_for


pytestmark = pytest.mark.e2e


def _lag_state(platform: PlatformClient, api_key: str) -> dict[str, Any]:
    response = platform.get_lag(api_key=api_key)
    assert response.status_code == 200
    return response.json()


def _wait_until_idle(platform: PlatformClient, api_key: str) -> dict[str, Any]:
    def is_idle() -> dict[str, Any] | bool:
        state = _lag_state(platform, api_key)
        if (
            not state["paused"]
            and not state["draining"]
            and state["lag"] == 0
            and state["committed_offset"] == state["latest_offset"]
        ):
            return state
        return False

    return wait_for(
        is_idle,
        timeout=5.0,
        interval=0.02,
        description="consumer queue to drain",
    )


@pytest.fixture
def consumer_is_resumed_after_test(
    client: TestClient,
    platform: PlatformClient,
) -> Iterator[None]:
    try:
        yield
    finally:
        api_key = client.app.state.settings.seed_tenant_a_api_key
        state = _lag_state(platform, api_key)
        if state["draining"]:
            def worker_stopped() -> dict[str, Any] | bool:
                snapshot = _lag_state(platform, api_key)
                return snapshot if not snapshot["draining"] else False

            state = wait_for(
                worker_stopped,
                timeout=5.0,
                interval=0.02,
                description="consumer worker to stop",
            )
        if state["paused"] or state["lag"] > 0:
            response = platform.resume_consumer(api_key=api_key, drain_delay_ms=0)
            assert response.status_code == 200
        _wait_until_idle(platform, api_key)


def _assert_queued(response: Any, *, queued: int, lag: int) -> list[int]:
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["queued"] == queued
    assert body["lag"] == lag
    assert len(body["offsets"]) == queued
    return body["offsets"]


def _make_reading(value: float, event_time: str) -> dict[str, Any]:
    return build_telemetry(
        value=value,
        event_time=event_time,
        event_id=make_unique_id("evt"),
    )


def test_queue_lag_recovers_all_readings_and_accepts_new_work(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    consumer_is_resumed_after_test: None,
) -> None:
    settings = client.app.state.settings
    api_key = settings.seed_tenant_a_api_key

    initial_lag = _lag_state(platform, api_key)
    initial_history = platform.get_history("PWR-1", api_key, metric="voltage")
    initial_latest = platform.get_latest("PWR-1", api_key)
    assert initial_lag["lag"] == 0
    assert initial_lag["paused"] is False
    assert initial_lag["draining"] is False
    assert initial_lag["committed_offset"] == initial_lag["latest_offset"]
    assert initial_history.status_code == initial_latest.status_code == 200
    assert initial_history.json()["readings"] == []
    assert initial_latest.json()["latest"] == {}

    pause_response = platform.pause_consumer(api_key=api_key)
    assert pause_response.status_code == 200
    assert pause_response.json()["paused"] is True

    submitted = [
        _make_reading(230.0, utc_iso(offset_seconds=180)),
        _make_reading(220.0, utc_iso(offset_seconds=60)),
        _make_reading(240.0, utc_iso(offset_seconds=300)),
    ]
    queued_offsets: list[int] = []
    for index, payload in enumerate(submitted, start=1):
        response = telemetry.send_json(settings.seed_pwr_1_token, payload)
        offsets = _assert_queued(response, queued=1, lag=index)
        queued_offsets.extend(offsets)
        state = _lag_state(platform, api_key)
        assert state["lag"] == index
        assert state["latest_offset"] == initial_lag["latest_offset"] + index
        assert state["committed_offset"] == initial_lag["committed_offset"]

    history_while_paused = platform.get_history("PWR-1", api_key, metric="voltage")
    latest_while_paused = platform.get_latest("PWR-1", api_key)
    assert history_while_paused.status_code == latest_while_paused.status_code == 200
    assert history_while_paused.json()["readings"] == []
    assert latest_while_paused.json()["latest"] == {}
    assert _lag_state(platform, api_key)["lag"] == len(submitted)

    resume_response = platform.resume_consumer(api_key=api_key, drain_delay_ms=20)
    assert resume_response.status_code == 200
    drained = _wait_until_idle(platform, api_key)
    assert drained["latest_offset"] == initial_lag["latest_offset"] + len(submitted)
    assert drained["committed_offset"] == drained["latest_offset"]
    assert queued_offsets == list(
        range(initial_lag["latest_offset"] + 1, drained["latest_offset"] + 1)
    )

    history = platform.get_history("PWR-1", api_key, metric="voltage")
    latest = platform.get_latest("PWR-1", api_key)
    quarantine = platform.get_quarantine(api_key=api_key)
    assert history.status_code == latest.status_code == quarantine.status_code == 200
    persisted = {
        item["event_id"]: (item["value"], item["event_time"])
        for item in history.json()["readings"]
    }
    expected = {
        item["event_id"]: (item["value"], item["event_time"])
        for item in submitted
    }
    assert persisted == expected
    newest = max(submitted, key=lambda item: item["event_time"])
    assert latest.json()["latest"]["voltage"]["event_id"] == newest["event_id"]
    assert latest.json()["latest"]["voltage"]["value"] == newest["value"]
    assert latest.json()["latest"]["voltage"]["event_time"] == newest["event_time"]
    assert quarantine.json()["count"] == 0

    post_recovery = _make_reading(250.0, utc_iso(offset_seconds=420))
    accepted = telemetry.send_json(settings.seed_pwr_1_token, post_recovery)
    assert accepted.status_code == 200
    assert (accepted.json()["accepted"], accepted.json()["duplicate"]) == (1, 0)
    assert accepted.json()["quarantined"] == 0
    latest_after_recovery = platform.get_latest("PWR-1", api_key)
    assert latest_after_recovery.status_code == 200
    assert latest_after_recovery.json()["latest"]["voltage"]["event_id"] == post_recovery["event_id"]


def test_multiple_pause_resume_cycles_do_not_duplicate_queued_event_ids(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    consumer_is_resumed_after_test: None,
) -> None:
    settings = client.app.state.settings
    api_key = settings.seed_tenant_a_api_key
    expected: dict[str, tuple[float, str]] = {}

    for cycle, offset in enumerate((120, 240), start=1):
        baseline = _lag_state(platform, api_key)
        assert baseline["lag"] == 0
        assert baseline["paused"] is False

        paused = platform.pause_consumer(api_key=api_key)
        assert paused.status_code == 200
        payload = _make_reading(
            float(250 + cycle),
            utc_iso(offset_seconds=offset),
        )
        expected[payload["event_id"]] = (payload["value"], payload["event_time"])

        first = telemetry.send_json(settings.seed_pwr_1_token, payload)
        duplicate = telemetry.send_json(settings.seed_pwr_1_token, payload)
        first_offsets = _assert_queued(first, queued=1, lag=1)
        duplicate_offsets = _assert_queued(duplicate, queued=1, lag=2)
        assert first_offsets[0] != duplicate_offsets[0]

        before_resume = platform.get_history("PWR-1", api_key, metric="voltage")
        assert before_resume.status_code == 200
        assert {
            item["event_id"]: (item["value"], item["event_time"])
            for item in before_resume.json()["readings"]
        } == {
            event_id: reading
            for event_id, reading in expected.items()
            if event_id != payload["event_id"]
        }

        resumed = platform.resume_consumer(api_key=api_key, drain_delay_ms=20)
        assert resumed.status_code == 200
        drained = _wait_until_idle(platform, api_key)
        assert drained["committed_offset"] == drained["latest_offset"]

        history = platform.get_history("PWR-1", api_key, metric="voltage")
        quarantine = platform.get_quarantine(api_key=api_key)
        assert history.status_code == quarantine.status_code == 200
        persisted = {
            item["event_id"]: (item["value"], item["event_time"])
            for item in history.json()["readings"]
        }
        assert persisted == expected
        assert quarantine.json()["count"] == 0


def test_poison_pills_do_not_block_valid_queued_messages(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    consumer_is_resumed_after_test: None,
) -> None:
    settings = client.app.state.settings
    api_key = settings.seed_tenant_a_api_key
    batch = build_mixed_batch()

    paused = platform.pause_consumer(api_key=api_key)
    assert paused.status_code == 200
    queued = telemetry.send_json(settings.seed_pwr_1_token, batch)
    _assert_queued(queued, queued=len(batch), lag=len(batch))

    before_resume = platform.get_history("PWR-1", api_key)
    quarantine_before_resume = platform.get_quarantine(api_key=api_key)
    assert before_resume.status_code == quarantine_before_resume.status_code == 200
    assert before_resume.json()["readings"] == []
    assert quarantine_before_resume.json()["count"] == 0

    resumed = platform.resume_consumer(api_key=api_key, drain_delay_ms=20)
    assert resumed.status_code == 200
    drained = _wait_until_idle(platform, api_key)
    assert drained["lag"] == 0

    history = platform.get_history("PWR-1", api_key)
    latest = platform.get_latest("PWR-1", api_key)
    quarantine = platform.get_quarantine(api_key=api_key)
    assert history.status_code == latest.status_code == quarantine.status_code == 200

    valid_payloads = (batch[0], batch[3])
    persisted = {
        item["event_id"]: (item["value"], item["unit"], item["event_time"])
        for item in history.json()["readings"]
    }
    assert set(persisted) == {item["event_id"] for item in valid_payloads}
    assert persisted[batch[0]["event_id"]] == (
        240.0,
        "V",
        batch[0]["event_time"],
    )
    assert persisted[batch[3]["event_id"]] == (
        20.0,
        "C",
        batch[3]["event_time"],
    )
    assert latest.json()["latest"]["voltage"]["event_id"] == batch[0]["event_id"]
    assert latest.json()["latest"]["temperature"]["event_id"] == batch[3]["event_id"]

    quarantined_by_correlation = {
        item["correlation_id"]: item for item in quarantine.json()["items"]
    }
    assert quarantine.json()["count"] == 2
    assert quarantined_by_correlation["cid-bad-1"]["reason"] == "BOOLEAN_VALUE"
    assert quarantined_by_correlation["cid-bad-1"]["event_id"] == batch[1]["event_id"]
    assert quarantined_by_correlation["cid-negv-1"]["reason"] == "NEGATIVE_VOLTAGE"
    assert quarantined_by_correlation["cid-negv-1"]["event_id"] == batch[2]["event_id"]


def test_queue_recovery_preserves_device_and_tenant_boundaries(
    client: TestClient,
    telemetry: TelemetryClient,
    platform: PlatformClient,
    register_device: Callable[[str, bool], dict[str, Any]],
    consumer_is_resumed_after_test: None,
) -> None:
    settings = client.app.state.settings
    tenant_a_key = settings.seed_tenant_a_api_key
    tenant_b_key = settings.seed_tenant_b_api_key
    tenant_a_one = register_device(tenant_a_key, False)
    tenant_a_two = register_device(tenant_a_key, False)
    tenant_b_device = register_device(tenant_b_key, False)
    scenarios = [
        (
            tenant_a_one,
            tenant_a_key,
            [_make_reading(230.0, utc_iso(offset_seconds=180)),
             _make_reading(220.0, utc_iso(offset_seconds=60))],
        ),
        (
            tenant_a_two,
            tenant_a_key,
            [_make_reading(120.0, utc_iso(offset_seconds=120))],
        ),
        (
            tenant_b_device,
            tenant_b_key,
            [_make_reading(460.0, utc_iso(offset_seconds=240))],
        ),
    ]

    paused = platform.pause_consumer(api_key=tenant_a_key)
    assert paused.status_code == 200
    all_payloads: dict[str, list[dict[str, Any]]] = {}
    queued_count = 0
    for device, _, payloads in scenarios:
        all_payloads[device["device_id"]] = payloads
        for payload in payloads:
            response = telemetry.send_json(device["access_token"], payload)
            queued_count += 1
            _assert_queued(response, queued=1, lag=queued_count)

    for device, api_key, _ in scenarios:
        history = platform.get_history(device["device_id"], api_key, metric="voltage")
        assert history.status_code == 200
        assert history.json()["readings"] == []

    resumed = platform.resume_consumer(api_key=tenant_a_key, drain_delay_ms=20)
    assert resumed.status_code == 200
    drained = _wait_until_idle(platform, tenant_a_key)
    assert drained["lag"] == 0

    for device, api_key, _ in scenarios:
        history = platform.get_history(device["device_id"], api_key, metric="voltage")
        latest = platform.get_latest(device["device_id"], api_key)
        assert history.status_code == latest.status_code == 200
        payloads = all_payloads[device["device_id"]]
        persisted = {
            item["event_id"]: (item["value"], item["event_time"])
            for item in history.json()["readings"]
        }
        expected = {
            item["event_id"]: (item["value"], item["event_time"])
            for item in payloads
        }
        assert persisted == expected
        newest = max(payloads, key=lambda item: item["event_time"])
        assert latest.json()["latest"]["voltage"]["event_id"] == newest["event_id"]
        assert latest.json()["latest"]["voltage"]["value"] == newest["value"]

    assert platform.get_history(tenant_a_one["device_id"], tenant_b_key).status_code == 404
    assert platform.get_history(tenant_b_device["device_id"], tenant_a_key).status_code == 404