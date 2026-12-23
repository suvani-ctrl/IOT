"""Populate the running app (http://127.0.0.1:8000) with lots of realistic demo data
for BOTH Tenant A and Tenant B so the UI feels like a live production dashboard.

Usage (while the app is running):
  python -m scripts.populate_demo
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import requests

BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TENANT_A_KEY = os.getenv("SEED_TENANT_A_API_KEY", "tb-key-tenant-a-local")
TENANT_B_KEY = os.getenv("SEED_TENANT_B_API_KEY", "tb-key-tenant-b-local")


def _ts(minutes_ago: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return dt.isoformat().replace("+00:00", "Z")


def _ensure_device(api_key: str, device: dict) -> None:
    resp = requests.post(
        f"{BASE_URL}/api/devices",
        json=device,
        headers={"X-Authorization": api_key},
        timeout=5,
    )
    if resp.status_code not in (200, 201, 409):
        raise RuntimeError(f"Failed creating {device['device_id']}: {resp.status_code} {resp.text}")


def _send(token: str, payload: dict) -> None:
    resp = requests.post(f"{BASE_URL}/api/v1/{token}/telemetry", json=payload, timeout=5)
    resp.raise_for_status()


def main() -> None:
    print(f"Populating demo data at {BASE_URL} ...")

    # 1. Add extra devices for Tenant B so Tenant B is rich too
    _ensure_device(
        TENANT_B_KEY,
        {
            "device_id": "TB-TEMP-01",
            "profile": "cold-storage-sensor",
            "bidirectional_allowed": False,
            "default_unit": "C",
            "access_token": "tok-tb-temp-01",
        },
    )
    _ensure_device(
        TENANT_B_KEY,
        {
            "device_id": "TB-INV-01",
            "profile": "solar-inverter",
            "bidirectional_allowed": True,
            "default_unit": "V",
            "access_token": "tok-tb-inv-01",
        },
    )

    # 2. Send 10 readings to Tenant A's TEMP-001
    for i in range(10):
        _send(
            "tok-temp-001-local",
            {
                "metric": "temperature",
                "value": round(21.0 + i * 0.4, 2),
                "unit": "C",
                "event_time": _ts(50 - i * 5),
                "event_id": f"demo-temp-a-{i}",
            },
        )

    # 3. Send 10 readings (voltage + power) to Tenant A's PWR-1
    for i in range(10):
        _send(
            "tok-pwr-1-local",
            [
                {
                    "metric": "voltage",
                    "value": round(228.0 + (i % 5) * 1.5, 2),
                    "unit": "V",
                    "event_time": _ts(50 - i * 5),
                    "event_id": f"demo-pwr-v-{i}",
                },
                {
                    "metric": "power",
                    "value": round(1.2 + i * 0.15, 2),
                    "unit": "kW",
                    "event_time": _ts(50 - i * 5),
                    "event_id": f"demo-pwr-w-{i}",
                },
            ],
        )

    # 4. Send 8 readings to Tenant B's TB-TEMP-01 (in Fahrenheit -> auto-converts to C)
    for i in range(8):
        _send(
            "tok-tb-temp-01",
            {
                "metric": "temperature",
                "value": round(35.0 + i * 1.2, 2),
                "unit": "F",
                "event_time": _ts(40 - i * 5),
                "event_id": f"demo-tb-temp-{i}",
            },
        )

    # 5. Send 8 readings to Tenant B's bidirectional solar inverter TB-INV-01
    for i in range(8):
        _send(
            "tok-tb-inv-01",
            [
                {
                    "metric": "voltage",
                    "value": round(-48.0 + i * 12.0, 2),
                    "unit": "V",
                    "event_time": _ts(40 - i * 5),
                    "event_id": f"demo-tb-inv-v-{i}",
                },
                {
                    "metric": "current",
                    "value": round(8.5 + i * 0.5, 2),
                    "unit": "A",
                    "event_time": _ts(40 - i * 5),
                    "event_id": f"demo-tb-inv-a-{i}",
                },
            ],
        )

    # 6. Send a few sample poison pills so the Quarantine table has examples too
    _send(
        "tok-pwr-1-local",
        {
            "metric": "voltage",
            "value": -42.0,
            "unit": "V",
            "event_time": _ts(2),
            "correlation_id": "demo-neg-voltage",
        },
    )
    _send(
        "tok-temp-001-local",
        {
            "metric": "temperature",
            "value": True,
            "unit": "C",
            "event_time": _ts(1),
            "correlation_id": "demo-bool-pill",
        },
    )
    _send(
        "tok-unknown-device",
        {
            "metric": "voltage",
            "value": 230.0,
            "unit": "V",
            "event_time": _ts(0),
            "correlation_id": "demo-unknown-dev",
        },
    )

    print("Done! Refresh http://127.0.0.1:8000 and try both Tenant A and Tenant B.")


if __name__ == "__main__":
    main()
