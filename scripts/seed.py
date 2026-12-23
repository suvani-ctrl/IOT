
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from adapters.base import MetadataStore
from app.config import Settings, get_settings


def seed_metadata(metadata: MetadataStore, settings: Settings | None = None) -> dict[str, object]:
    """Insert or update the starter tenants, API keys, devices, and attributes."""
    cfg = settings or get_settings()

    # 1. Tenants
    metadata.upsert_tenant({"tenant_id": "tenant-a", "name": "Tenant A (Demo Factory)"})
    metadata.upsert_tenant({"tenant_id": "tenant-b", "name": "Tenant B (Isolated Neighbor)"})

    # 2. Platform API keys (and a JWT-style alias demonstration)
    metadata.upsert_api_key(
        {
            "token": cfg.seed_tenant_a_api_key,
            "tenant_id": "tenant-a",
            "kind": "api_key",
            "active": True,
        }
    )
    metadata.upsert_api_key(
        {
            "token": cfg.seed_tenant_b_api_key,
            "tenant_id": "tenant-b",
            "kind": "api_key",
            "active": True,
        }
    )

    # 3. Devices
    temp_device = metadata.upsert_device(
        {
            "device_id": "TEMP-001",
            "tenant_id": "tenant-a",
            "profile": "temperature-sensor",
            "bidirectional_allowed": False,
            "default_unit": "C",
            "access_token": cfg.seed_temp_001_token,
        }
    )
    pwr_device = metadata.upsert_device(
        {
            "device_id": "PWR-1",
            "tenant_id": "tenant-a",
            "profile": "power-meter",
            "bidirectional_allowed": False,
            "default_unit": "V",
            "access_token": cfg.seed_pwr_1_token,
        }
    )

    # 4. Shared & client attributes
    metadata.set_attributes(
        "tenant-a",
        "TEMP-001",
        "shared",
        {"location": "warehouse-1", "sampling_interval_sec": 30},
    )
    metadata.set_attributes(
        "tenant-a",
        "TEMP-001",
        "client",
        {"firmware_version": "1.4.2", "calibrated_at": "2026-01-15"},
    )
    metadata.set_attributes(
        "tenant-a",
        "PWR-1",
        "shared",
        {"panel_id": "MAIN-SWG-01", "max_voltage_v": 480.0},
    )
    metadata.set_attributes(
        "tenant-a",
        "PWR-1",
        "client",
        {"firmware_version": "2.1.0", "meter_class": "unidirectional"},
    )

    return {
        "tenants": ["tenant-a", "tenant-b"],
        "devices": [temp_device["device_id"], pwr_device["device_id"]],
    }


def _demo_timestamp(minutes_ago: int) -> str:
    timestamp = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return timestamp.isoformat().replace("+00:00", "Z")


def seed_rich_demo_data(
    metadata: MetadataStore,
    ingestion: Any,
    settings: Settings | None = None,
    *,
    include_quarantine: bool = True,
) -> dict[str, object]:
    """Seed metadata and realistic telemetry for the memory and Docker demo UIs."""
    cfg = settings or get_settings()
    seeded = seed_metadata(metadata, cfg)

    tb_temp = metadata.upsert_device(
        {
            "device_id": "TB-TEMP-01",
            "tenant_id": "tenant-b",
            "profile": "cold-storage-sensor",
            "bidirectional_allowed": False,
            "default_unit": "C",
            "access_token": "tok-tb-temp-01",
        }
    )
    tb_inv = metadata.upsert_device(
        {
            "device_id": "TB-INV-01",
            "tenant_id": "tenant-b",
            "profile": "solar-inverter",
            "bidirectional_allowed": True,
            "default_unit": "V",
            "access_token": "tok-tb-inv-01",
        }
    )

    def send(device_token: str, payload: dict[str, Any] | list[dict[str, Any]]) -> None:
        ingestion.submit_raw(
            device_token=device_token,
            raw_body=json.dumps(payload).encode("utf-8"),
        )

    for i in range(10):
        send(
            cfg.seed_temp_001_token,
            {
                "metric": "temperature",
                "value": round(21.0 + i * 0.4, 2),
                "unit": "C",
                "event_time": _demo_timestamp(50 - i * 5),
                "event_id": f"demo-temp-a-{i}",
            },
        )

    for i in range(10):
        send(
            cfg.seed_pwr_1_token,
            [
                {
                    "metric": "voltage",
                    "value": round(228.0 + (i % 5) * 1.5, 2),
                    "unit": "V",
                    "event_time": _demo_timestamp(50 - i * 5),
                    "event_id": f"demo-pwr-v-{i}",
                },
                {
                    "metric": "power",
                    "value": round(1.2 + i * 0.15, 2),
                    "unit": "kW",
                    "event_time": _demo_timestamp(50 - i * 5),
                    "event_id": f"demo-pwr-w-{i}",
                },
            ],
        )

    for i in range(8):
        send(
            "tok-tb-temp-01",
            {
                "metric": "temperature",
                "value": round(35.0 + i * 1.2, 2),
                "unit": "F",
                "event_time": _demo_timestamp(40 - i * 5),
                "event_id": f"demo-tb-temp-{i}",
            },
        )

    for i in range(8):
        send(
            "tok-tb-inv-01",
            [
                {
                    "metric": "voltage",
                    "value": round(-48.0 + i * 12.0, 2),
                    "unit": "V",
                    "event_time": _demo_timestamp(40 - i * 5),
                    "event_id": f"demo-tb-inv-v-{i}",
                },
                {
                    "metric": "current",
                    "value": round(8.5 + i * 0.5, 2),
                    "unit": "A",
                    "event_time": _demo_timestamp(40 - i * 5),
                    "event_id": f"demo-tb-inv-a-{i}",
                },
            ],
        )

    if include_quarantine:
        send(
            cfg.seed_pwr_1_token,
            {
                "metric": "voltage",
                "value": -42.0,
                "unit": "V",
                "event_time": _demo_timestamp(2),
                "correlation_id": "demo-neg-voltage",
            },
        )
        send(
            cfg.seed_temp_001_token,
            {
                "metric": "temperature",
                "value": True,
                "unit": "C",
                "event_time": _demo_timestamp(1),
                "correlation_id": "demo-bool-pill",
            },
        )
        send(
            "tok-unknown-device",
            {
                "metric": "voltage",
                "value": 230.0,
                "unit": "V",
                "event_time": _demo_timestamp(0),
                "correlation_id": "demo-unknown-dev",
            },
        )

    devices = list(seeded["devices"])
    devices.extend([tb_temp["device_id"], tb_inv["device_id"]])
    return {"tenants": seeded["tenants"], "devices": devices}


def main() -> None:
    cfg = get_settings()
    if cfg.storage_mode == "real":
        from adapters.mongo import MongoMetadataStore
        from adapters.timescale import TimescaleTelemetryStore

        metadata = MongoMetadataStore(cfg.mongo_uri, cfg.mongo_db_name)
        # Ensure TimescaleDB tables exist on seed as well.
        TimescaleTelemetryStore(cfg.timescale_dsn)
    else:
        from adapters.memory import InMemoryMetadataStore

        metadata = InMemoryMetadataStore()
        print("Note: STORAGE_MODE=memory; seeding ephemeral in-memory store for verification only.")

    result = seed_metadata(metadata, cfg)
    print(f"Seed complete ({cfg.storage_mode} mode): {result}")


if __name__ == "__main__":
    main()
