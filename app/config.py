"""Simple environment-based configuration.

Loads values from a local `.env` file if present (using python-dotenv) and
falls back to safe local defaults suitable for learning and isolated tests.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Load .env once when this module is imported (does not overwrite existing env vars).
load_dotenv()


def _parse_bool(value: str, default: bool = True) -> bool:
    raw = value.strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


@dataclass(frozen=True)
class Settings:
    storage_mode: str = os.getenv("STORAGE_MODE", "memory").strip().lower()
    app_host: str = os.getenv("APP_HOST", "127.0.0.1")
    app_port: int = int(os.getenv("APP_PORT", "8000"))

    mongo_uri: str = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    mongo_db_name: str = os.getenv("MONGO_DB_NAME", "iot_metadata")
    timescale_dsn: str = os.getenv(
        "TIMESCALE_DSN",
        "postgresql://iot_user:iot_local_pass@localhost:5432/iot_telemetry",
    )

    consumer_drain_delay_ms: int = int(os.getenv("CONSUMER_DRAIN_DELAY_MS", "0"))
    seed_demo_data: bool = _parse_bool(os.getenv("SEED_DEMO_DATA", "true"), default=True)
    session_ttl_hours: int = int(os.getenv("SESSION_TTL_HOURS", "12"))

    # Local operator login (override in .env; never reuse demo defaults in production).
    admin_username: str = os.getenv("ADMIN_USERNAME", "sarlaya")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "sarlaya")
    admin_display_name: str = os.getenv("ADMIN_DISPLAY_NAME", "Sarlaya")
    admin_email: str = os.getenv("ADMIN_EMAIL", "sarlaya@ecotelemetry.local")

    # Local demo API/device credentials seeded by scripts/seed.py (never use in production).
    seed_tenant_a_api_key: str = os.getenv("SEED_TENANT_A_API_KEY", "tb-key-tenant-a-local")
    seed_tenant_b_api_key: str = os.getenv("SEED_TENANT_B_API_KEY", "tb-key-tenant-b-local")
    seed_temp_001_token: str = os.getenv("SEED_TEMP_001_TOKEN", "tok-temp-001-local")
    seed_pwr_1_token: str = os.getenv("SEED_PWR_1_TOKEN", "tok-pwr-1-local")


def get_settings() -> Settings:
    """Return a fresh Settings snapshot from current environment variables."""
    return Settings(
        storage_mode=os.getenv("STORAGE_MODE", "memory").strip().lower(),
        app_host=os.getenv("APP_HOST", "127.0.0.1"),
        app_port=int(os.getenv("APP_PORT", "8000")),
        mongo_uri=os.getenv("MONGO_URI", "mongodb://localhost:27017"),
        mongo_db_name=os.getenv("MONGO_DB_NAME", "iot_metadata"),
        timescale_dsn=os.getenv(
            "TIMESCALE_DSN",
            "postgresql://iot_user:iot_local_pass@localhost:5432/iot_telemetry",
        ),
        consumer_drain_delay_ms=int(os.getenv("CONSUMER_DRAIN_DELAY_MS", "0")),
        seed_demo_data=_parse_bool(os.getenv("SEED_DEMO_DATA", "true"), default=True),
        session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "12")),
        admin_username=os.getenv("ADMIN_USERNAME", "sarlaya"),
        admin_password=os.getenv("ADMIN_PASSWORD", "sarlaya"),
        admin_display_name=os.getenv("ADMIN_DISPLAY_NAME", "Sarlaya"),
        admin_email=os.getenv("ADMIN_EMAIL", "sarlaya@ecotelemetry.local"),
        seed_tenant_a_api_key=os.getenv("SEED_TENANT_A_API_KEY", "tb-key-tenant-a-local"),
        seed_tenant_b_api_key=os.getenv("SEED_TENANT_B_API_KEY", "tb-key-tenant-b-local"),
        seed_temp_001_token=os.getenv("SEED_TEMP_001_TOKEN", "tok-temp-001-local"),
        seed_pwr_1_token=os.getenv("SEED_PWR_1_TOKEN", "tok-pwr-1-local"),
    )
