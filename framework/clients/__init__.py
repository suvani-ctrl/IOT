"""Thin API & authentication client wrappers for the IoT telemetry platform."""

from framework.clients.auth import auth_headers
from framework.clients.platform_client import PlatformClient
from framework.clients.telemetry_client import TelemetryClient

__all__ = ["auth_headers", "PlatformClient", "TelemetryClient"]
