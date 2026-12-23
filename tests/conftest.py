from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

import pytest
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings
from framework.clients.platform_client import PlatformClient
from framework.clients.telemetry_client import TelemetryClient
from framework.fixtures.conftest_helpers import register_temp_device
from framework.fixtures.polling import wait_for


@pytest.fixture(scope="session")
def settings():
    return get_settings()


@pytest.fixture(scope="session")
def tenant_a_key(settings) -> str:
    return settings.seed_tenant_a_api_key


@pytest.fixture(scope="session")
def tenant_b_key(settings) -> str:
    return settings.seed_tenant_b_api_key


@pytest.fixture()
def api_context(settings) -> Iterator[tuple[PlatformClient, TelemetryClient]]:
    """Yield `(PlatformClient, TelemetryClient)` pointed at BASE_URL or isolated app."""
    base_url = os.getenv("BASE_URL", "").strip()
    if base_url:
        session = requests.Session()
        yield PlatformClient(session, base_url=base_url), TelemetryClient(session, base_url=base_url)
        session.close()
        return

    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    isolated_cfg = Settings(storage_mode="memory", consumer_drain_delay_ms=0)
    app = create_app(settings=isolated_cfg, auto_seed=True)
    with TestClient(app) as client:
        yield PlatformClient(client), TelemetryClient(client)


@pytest.fixture()
def platform_client(api_context) -> PlatformClient:
    return api_context[0]


@pytest.fixture()
def telemetry_client(api_context) -> TelemetryClient:
    return api_context[1]


@pytest.fixture()
def temp_device(platform_client: PlatformClient, tenant_a_key: str) -> Iterator[dict]:
    """Yield a uniquely named non-bidirectional power meter for tenant-a, then clean up."""
    device = register_temp_device(
        platform_client,
        tenant_a_key,
        prefix="PWR",
        profile="power-meter",
        bidirectional_allowed=False,
        default_unit="V",
    )
    yield device
    platform_client.delete_device(device["device_id"], tenant_a_key)


@pytest.fixture()
def bidirectional_device(platform_client: PlatformClient, tenant_a_key: str) -> Iterator[dict]:
    """Yield a uniquely named bidirectional solar inverter for tenant-a, then clean up."""
    device = register_temp_device(
        platform_client,
        tenant_a_key,
        prefix="INV",
        profile="solar-inverter",
        bidirectional_allowed=True,
        default_unit="V",
    )
    yield device
    platform_client.delete_device(device["device_id"], tenant_a_key)


@pytest.fixture()
def tenant_b_device(platform_client: PlatformClient, tenant_b_key: str) -> Iterator[dict]:
    """Yield a uniquely named device owned by tenant-b for isolation tests (E2E-06)."""
    device = register_temp_device(
        platform_client,
        tenant_b_key,
        prefix="TB",
        profile="temperature-sensor",
        bidirectional_allowed=False,
        default_unit="C",
    )
    yield device
    platform_client.delete_device(device["device_id"], tenant_b_key)


@pytest.fixture()
def admin_token(platform_client: PlatformClient, settings) -> str:
    """Return a valid operator session token for admin-only API calls."""
    login_resp = platform_client.login(settings.admin_username, settings.admin_password)
    assert login_resp.status_code == 200
    return login_resp.json()["access_token"]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def live_server_url() -> Iterator[str]:
    """Return BASE_URL if configured, else boot a local uvicorn server for Playwright tests."""
    env_url = os.getenv("BASE_URL", "").strip()
    if env_url:
        yield env_url.rstrip("/")
        return

    import uvicorn

    from app.config import Settings
    from app.main import create_app

    port = _find_free_port()
    url = f"http://127.0.0.1:{port}"
    isolated_cfg = Settings(storage_mode="memory", consumer_drain_delay_ms=0)
    app = create_app(settings=isolated_cfg, auto_seed=True)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    wait_for(
        lambda: requests.get(f"{url}/health", timeout=0.5).status_code == 200,
        timeout=10.0,
        interval=0.1,
        description="local uvicorn server health check",
    )

    try:
        yield url
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
