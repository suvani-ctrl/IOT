"""Minimal, swappable storage interfaces for the dual-database platform.
a
Why two separate interfaces?
- MetadataStore  -> MongoDB (slow-changing documents: tenants, API keys, devices, attributes)
- TelemetryStore -> TimescaleDB/Postgres (high-volume time-series readings + quarantine log)

Using simple ABCs (no metaprogramming magic) lets learners see the exact
contract that both `memory.py` and the real database adapters implement.
"""

from abc import ABC, abstractmethod
from typing import Any


class MetadataStore(ABC):
    """Interface for tenants, auth credentials, devices, and attributes."""

    @abstractmethod
    def upsert_tenant(self, tenant: dict[str, Any]) -> dict[str, Any]:
        """Insert or update a tenant document: {tenant_id, name, ...}."""

    @abstractmethod
    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        """Fetch a tenant by tenant_id, or None if not found."""

    @abstractmethod
    def list_tenants(self) -> list[dict[str, Any]]:
        """List all registered tenants (admin views only)."""

    @abstractmethod
    def upsert_user(self, user: dict[str, Any]) -> dict[str, Any]:
        """Insert or update a user account document."""

    @abstractmethod
    def get_user(self, username: str) -> dict[str, Any] | None:
        """Fetch a user account by username."""

    @abstractmethod
    def create_session(self, session: dict[str, Any]) -> dict[str, Any]:
        """Persist an authenticated server-side session token."""

    @abstractmethod
    def get_session(self, session_token: str) -> dict[str, Any] | None:
        """Look up a server-side session by its opaque session token."""

    @abstractmethod
    def delete_session(self, session_token: str) -> bool:
        """Revoke/delete a server-side session token."""

    @abstractmethod
    def upsert_api_key(self, credential: dict[str, Any]) -> dict[str, Any]:
        """Store an API key or JWT credential mapped to a tenant_id."""

    @abstractmethod
    def get_tenant_by_credential(self, token: str) -> str | None:
        """Look up tenant_id for an X-Authorization API key or JWT token."""

    @abstractmethod
    def upsert_device(self, device: dict[str, Any]) -> dict[str, Any]:
        """Insert or update a device record.

        Required fields:
          device_id, tenant_id, profile, bidirectional_allowed,
          default_unit, access_token
        """

    @abstractmethod
    def get_device(self, device_id: str) -> dict[str, Any] | None:
        """Fetch a device by its globally unique device_id."""

    @abstractmethod
    def get_device_by_token(self, access_token: str) -> dict[str, Any] | None:
        """Fetch a device by its ingestion access_token (used by POST /api/v1/{token}/telemetry)."""

    @abstractmethod
    def list_devices(self, tenant_id: str) -> list[dict[str, Any]]:
        """List all devices belonging strictly to tenant_id."""

    @abstractmethod
    def list_all_devices(self) -> list[dict[str, Any]]:
        """List all devices across all tenants (admin views only)."""

    @abstractmethod
    def delete_device(self, tenant_id: str, device_id: str) -> bool:
        """Delete a device if and only if it belongs to tenant_id."""

    @abstractmethod
    def set_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str,
        attributes: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge shared or client attributes for a device (scope: 'shared' or 'client')."""

    @abstractmethod
    def get_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Return device attributes filtered by scope, or both scopes if scope is None."""


class TelemetryStore(ABC):
    """Interface for normalized telemetry readings, idempotency state, and quarantine."""

    @abstractmethod
    def write_reading(self, reading: dict[str, Any]) -> dict[str, Any]:
        """Persist a normalized reading.

        Expected keys:
          tenant_id, device_id, metric, value, unit, event_time,
          correlation_id, ingested_at, event_id (optional)

        Reliability rule (E2E-04):
          Always store in history, but NEVER let an older `event_time`
          overwrite the current `latest` reading for the same (device_id, metric).

        Returns a dict including `latest_updated: bool`.
        """

    @abstractmethod
    def get_latest(
        self,
        tenant_id: str,
        device_id: str,
    ) -> dict[str, dict[str, Any]]:
        """Return the latest reading per metric for (tenant_id, device_id)."""

    @abstractmethod
    def get_history(
        self,
        tenant_id: str,
        device_id: str,
        metric: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return historical readings ordered newest event_time first."""

    @abstractmethod
    def write_quarantine(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Record a rejected or conflicting payload in the quarantine table."""

    @abstractmethod
    def get_quarantine(
        self,
        tenant_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return quarantined entries (optionally filtered by tenant_id)."""

    @abstractmethod
    def get_idempotency_record(
        self,
        device_id: str,
        event_id: str,
    ) -> dict[str, Any] | None:
        """Fetch previously seen idempotency fingerprint for (device_id, event_id)."""

    @abstractmethod
    def save_idempotency_record(
        self,
        device_id: str,
        event_id: str,
        payload_hash: str,
        correlation_id: str,
    ) -> None:
        """Store the normalized payload fingerprint for (device_id, event_id)."""

    @abstractmethod
    def delete_device_data(self, tenant_id: str, device_id: str) -> None:
        """Remove readings, latest cache, and idempotency records for a test device."""
