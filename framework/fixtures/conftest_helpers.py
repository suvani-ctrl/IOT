"""Helpers for unique test IDs and automatic yield-fixture device cleanup."""

from __future__ import annotations

import uuid
from typing import Any

from framework.clients.platform_client import PlatformClient


def make_unique_id(prefix: str = "DEV") -> str:
    """Generate a collision-free identifier for parallel/repeated test runs."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def register_temp_device(
    platform: PlatformClient,
    api_key: str,
    *,
    prefix: str = "DEV",
    profile: str = "power-meter",
    bidirectional_allowed: bool = False,
    default_unit: str = "V",
) -> dict[str, Any]:
    """Create a uniquely named device via REST API and return its full metadata dict."""
    device_id = make_unique_id(prefix)
    access_token = make_unique_id("tok")
    resp = platform.create_device(
        api_key,
        {
            "device_id": device_id,
            "profile": profile,
            "bidirectional_allowed": bidirectional_allowed,
            "default_unit": default_unit,
            "access_token": access_token,
        },
    )
    assert resp.status_code == 201, f"Failed to create temp device: {resp.status_code} {resp.text}"
    return resp.json()
