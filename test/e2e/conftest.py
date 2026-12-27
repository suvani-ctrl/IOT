from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from framework.clients import PlatformClient, TelemetryClient
from framework.fixtures import register_temp_device


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(
        settings=Settings(storage_mode="memory"),
        seed_demo_data=False,
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def telemetry(client: TestClient) -> TelemetryClient:
    return TelemetryClient(client)


@pytest.fixture
def platform(client: TestClient) -> PlatformClient:
    return PlatformClient(client)


@pytest.fixture
def register_device(
    client: TestClient,
    platform: PlatformClient,
) -> Iterator[Callable[[str, bool], dict[str, Any]]]:
    created_devices: list[tuple[str, str]] = []

    def register(api_key: str, bidirectional_allowed: bool) -> dict[str, Any]:
        device = register_temp_device(
            platform,
            api_key,
            prefix="E2E",
            bidirectional_allowed=bidirectional_allowed,
        )
        created_devices.append((device["device_id"], api_key))
        return device

    yield register

    for device_id, api_key in created_devices:
        response = platform.delete_device(device_id, api_key)
        assert response.status_code == 200
