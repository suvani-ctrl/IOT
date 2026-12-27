from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from typing import Any

import pytest
import requests
import uvicorn
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from framework.clients import PlatformClient, TelemetryClient
from framework.data.factories import build_poison_boolean, build_telemetry, utc_iso
from framework.fixtures import make_unique_id, wait_for


pytestmark = pytest.mark.e2e


@pytest.fixture
def endpoint_clients() -> Iterator[tuple[Settings, PlatformClient, TelemetryClient]]:
    settings = Settings(storage_mode="memory", consumer_drain_delay_ms=0)
    app: FastAPI = create_app(settings=settings, seed_demo_data=False)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
            access_log=False,
        )
    )
    server_thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [listener]},
        daemon=True,
    )
    server_thread.start()

    try:
        with requests.Session() as session:
            platform = PlatformClient(session, base_url=base_url)
            telemetry = TelemetryClient(session, base_url=base_url)
            wait_for(
                lambda: platform.health().status_code == 200,
                timeout=5.0,
                interval=0.05,
                description="HTTP test server to become healthy",
            )
            yield settings, platform, telemetry
    finally:
        server.should_exit = True
        server_thread.join(timeout=5.0)
        listener.close()
        assert not server_thread.is_alive(), "Uvicorn test server did not shut down."


def _wait_for_idle(platform: PlatformClient, api_key: str) -> dict[str, Any]:
    def is_idle() -> dict[str, Any] | bool:
        response = platform.get_lag(api_key=api_key)
        assert response.status_code == 200
        state = response.json()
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


def test_requests_health_telemetry_history_latest_and_auth_endpoints(
    endpoint_clients: tuple[Settings, PlatformClient, TelemetryClient],
) -> None:
    settings, platform, telemetry = endpoint_clients
    api_key = settings.seed_tenant_a_api_key
    payload = build_telemetry(
        metric="temperature",
        value=21.5,
        unit="C",
        event_time=utc_iso(offset_seconds=30),
        event_id=make_unique_id("evt"),
    )

    health = platform.health()
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "storage_mode": "memory"}

    ingestion = telemetry.send_json(settings.seed_temp_001_token, payload)
    assert ingestion.status_code == 200
    assert (ingestion.json()["accepted"], ingestion.json()["duplicate"]) == (1, 0)
    assert ingestion.json()["quarantined"] == 0
    assert ingestion.json()["results"][0]["event_id"] == payload["event_id"]

    latest = platform.get_latest("TEMP-001", api_key)
    history = platform.get_history("TEMP-001", api_key, metric="temperature")
    assert latest.status_code == history.status_code == 200
    reading = latest.json()["latest"]["temperature"]
    assert reading["event_id"] == payload["event_id"]
    assert reading["value"] == 21.5
    assert reading["event_time"] == payload["event_time"]
    assert history.json()["readings"] == [reading]

    unauthorized_history = platform.get_history("TEMP-001", None)
    assert unauthorized_history.status_code == 401


def test_requests_ingestion_and_quarantine_endpoints(
    endpoint_clients: tuple[Settings, PlatformClient, TelemetryClient],
) -> None:
    settings, platform, telemetry = endpoint_clients
    correlation_id = make_unique_id("cid")
    poison = build_poison_boolean(correlation_id=correlation_id)

    ingestion = telemetry.send_json(settings.seed_pwr_1_token, poison)

    assert ingestion.status_code == 200
    assert (ingestion.json()["accepted"], ingestion.json()["quarantined"]) == (0, 1)
    assert ingestion.json()["results"][0]["reason"] == "BOOLEAN_VALUE"

    quarantine = platform.get_quarantine(api_key=settings.seed_tenant_a_api_key)
    history = platform.get_history("PWR-1", settings.seed_tenant_a_api_key)
    assert quarantine.status_code == history.status_code == 200
    assert quarantine.json()["count"] == 1
    assert quarantine.json()["items"][0]["reason"] == "BOOLEAN_VALUE"
    assert quarantine.json()["items"][0]["correlation_id"] == correlation_id
    assert history.json()["readings"] == []


def test_requests_consumer_pause_lag_and_resume_endpoints(
    endpoint_clients: tuple[Settings, PlatformClient, TelemetryClient],
) -> None:
    settings, platform, telemetry = endpoint_clients
    api_key = settings.seed_tenant_a_api_key
    initial_lag = platform.get_lag(api_key=api_key)
    assert initial_lag.status_code == 200
    assert initial_lag.json()["lag"] == 0

    paused = platform.pause_consumer(api_key=api_key)
    assert paused.status_code == 200
    assert paused.json()["paused"] is True

    payload = build_telemetry(
        value=235.0,
        unit="V",
        event_time=utc_iso(offset_seconds=60),
        event_id=make_unique_id("evt"),
    )
    queued = telemetry.send_json(settings.seed_pwr_1_token, payload)
    assert queued.status_code == 202
    assert queued.json()["status"] == "queued"
    assert queued.json()["queued"] == 1
    assert queued.json()["lag"] == 1

    history_while_paused = platform.get_history("PWR-1", api_key)
    latest_while_paused = platform.get_latest("PWR-1", api_key)
    assert history_while_paused.status_code == latest_while_paused.status_code == 200
    assert history_while_paused.json()["readings"] == []
    assert latest_while_paused.json()["latest"] == {}

    resumed = platform.resume_consumer(api_key=api_key, drain_delay_ms=10)
    assert resumed.status_code == 200
    drained = _wait_for_idle(platform, api_key)
    assert drained["lag"] == 0

    history = platform.get_history("PWR-1", api_key)
    latest = platform.get_latest("PWR-1", api_key)
    assert history.status_code == latest.status_code == 200
    assert len(history.json()["readings"]) == 1
    persisted = history.json()["readings"][0]
    assert persisted["event_id"] == payload["event_id"]
    assert persisted["value"] == payload["value"]
    assert persisted["event_time"] == payload["event_time"]
    assert latest.json()["latest"]["voltage"] == persisted