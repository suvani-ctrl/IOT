"""In-memory fake adapters for fast unit tests and zero-Docker local runs.

Every dictionary operation uses shallow/deep copies on read and write so a test
mutating a returned dict can never accidentally corrupt stored state.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from adapters.base import MetadataStore, TelemetryStore


def _parse_utc(ts: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp string or datetime into UTC-aware datetime."""
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc)
    # Python 3.11+ handles trailing 'Z' directly in fromisoformat().
    parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class InMemoryMetadataStore(MetadataStore):
    """Thread-safe-enough single-process fake for MongoDB."""

    def __init__(self) -> None:
        self._tenants: dict[str, dict[str, Any]] = {}
        self._users: dict[str, dict[str, Any]] = {}
        self._sessions: dict[str, dict[str, Any]] = {}
        self._credentials: dict[str, dict[str, Any]] = {}
        self._devices: dict[str, dict[str, Any]] = {}
        # Map: (tenant_id, device_id) -> {"shared": {...}, "client": {...}}
        self._attributes: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}

    def reset(self) -> None:
        """Clear all stored metadata (handy between unit/integration tests)."""
        self._tenants.clear()
        self._users.clear()
        self._sessions.clear()
        self._credentials.clear()
        self._devices.clear()
        self._attributes.clear()

    def upsert_tenant(self, tenant: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(tenant)
        self._tenants[doc["tenant_id"]] = doc
        return copy.deepcopy(doc)

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        doc = self._tenants.get(tenant_id)
        return copy.deepcopy(doc) if doc else None

    def list_tenants(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(doc) for doc in self._tenants.values()]

    def upsert_user(self, user: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(user)
        self._users[doc["username"]] = doc
        return copy.deepcopy(doc)

    def get_user(self, username: str) -> dict[str, Any] | None:
        doc = self._users.get(username)
        return copy.deepcopy(doc) if doc else None

    def create_session(self, session: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(session)
        self._sessions[doc["session_token"]] = doc
        return copy.deepcopy(doc)

    def get_session(self, session_token: str) -> dict[str, Any] | None:
        doc = self._sessions.get(session_token)
        return copy.deepcopy(doc) if doc else None

    def delete_session(self, session_token: str) -> bool:
        return self._sessions.pop(session_token, None) is not None

    def upsert_api_key(self, credential: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(credential)
        self._credentials[doc["token"]] = doc
        return copy.deepcopy(doc)

    def get_tenant_by_credential(self, token: str) -> str | None:
        cred = self._credentials.get(token)
        if not cred or cred.get("active", True) is False:
            return None
        return cred["tenant_id"]

    def upsert_device(self, device: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(device)
        # Keep attributes intact if updating an existing device.
        self._devices[doc["device_id"]] = doc
        self._attributes.setdefault(
            (doc["tenant_id"], doc["device_id"]),
            {"shared": {}, "client": {}},
        )
        return copy.deepcopy(doc)

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        doc = self._devices.get(device_id)
        return copy.deepcopy(doc) if doc else None

    def get_device_by_token(self, access_token: str) -> dict[str, Any] | None:
        for doc in self._devices.values():
            if doc.get("access_token") == access_token:
                return copy.deepcopy(doc)
        return None

    def list_devices(self, tenant_id: str) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(doc)
            for doc in self._devices.values()
            if doc.get("tenant_id") == tenant_id
        ]

    def list_all_devices(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(doc) for doc in self._devices.values()]

    def delete_device(self, tenant_id: str, device_id: str) -> bool:
        doc = self._devices.get(device_id)
        # Strict tenant check: refuse to delete another tenant's device.
        if not doc or doc.get("tenant_id") != tenant_id:
            return False
        del self._devices[device_id]
        self._attributes.pop((tenant_id, device_id), None)
        return True

    def set_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str,
        attributes: dict[str, Any],
    ) -> dict[str, Any]:
        if scope not in ("shared", "client"):
            raise ValueError(f"Unsupported attribute scope: {scope!r}")
        bucket = self._attributes.setdefault(
            (tenant_id, device_id),
            {"shared": {}, "client": {}},
        )
        bucket[scope].update(copy.deepcopy(attributes))
        return copy.deepcopy(bucket[scope])

    def get_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str | None = None,
    ) -> dict[str, Any]:
        bucket = self._attributes.get((tenant_id, device_id), {"shared": {}, "client": {}})
        if scope is not None:
            return copy.deepcopy(bucket.get(scope, {}))
        return copy.deepcopy(bucket)


class InMemoryTelemetryStore(TelemetryStore):
    """In-memory fake for TimescaleDB with identical ordering & quarantine rules."""

    def __init__(self) -> None:
        self._history: list[dict[str, Any]] = []
        # Map: (tenant_id, device_id, metric) -> latest reading dict
        self._latest: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._quarantine: list[dict[str, Any]] = []
        # Map: (device_id, event_id) -> {"payload_hash": ..., "correlation_id": ...}
        self._idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._next_quarantine_id: int = 1

    def reset(self) -> None:
        """Clear all telemetry, latest cache, quarantine log, and idempotency keys."""
        self._history.clear()
        self._latest.clear()
        self._quarantine.clear()
        self._idempotency.clear()
        self._next_quarantine_id = 1

    def write_reading(self, reading: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(reading)
        self._history.append(record)

        key = (record["tenant_id"], record["device_id"], record["metric"])
        current = self._latest.get(key)

        # Out-of-order guard (E2E-04):
        # Only overwrite `latest` if the incoming event_time is >= the stored one.
        # Ties (>=) allow the newer arrival with the exact same timestamp to win.
        latest_updated = False
        if current is None or _parse_utc(record["event_time"]) >= _parse_utc(current["event_time"]):
            self._latest[key] = copy.deepcopy(record)
            latest_updated = True

        result = copy.deepcopy(record)
        result["latest_updated"] = latest_updated
        return result

    def get_latest(
        self,
        tenant_id: str,
        device_id: str,
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for (t_id, d_id, metric), reading in self._latest.items():
            if t_id == tenant_id and d_id == device_id:
                out[metric] = copy.deepcopy(reading)
        return out

    def get_history(
        self,
        tenant_id: str,
        device_id: str,
        metric: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = [
            r
            for r in self._history
            if r["tenant_id"] == tenant_id
            and r["device_id"] == device_id
            and (metric is None or r["metric"] == metric)
        ]
        # Newest event_time first, matching the SQL ORDER BY event_time DESC query.
        rows.sort(key=lambda r: _parse_utc(r["event_time"]), reverse=True)
        return copy.deepcopy(rows[:limit])

    def write_quarantine(self, entry: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(entry)
        record["quarantine_id"] = self._next_quarantine_id
        self._next_quarantine_id += 1
        self._quarantine.append(record)
        return copy.deepcopy(record)

    def get_quarantine(
        self,
        tenant_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self._quarantine
        if tenant_id is not None:
            rows = [r for r in rows if r.get("tenant_id") == tenant_id]
        # Return most recent quarantine entries first so tests see new failures right away.
        return copy.deepcopy(list(reversed(rows))[:limit])

    def get_idempotency_record(
        self,
        device_id: str,
        event_id: str,
    ) -> dict[str, Any] | None:
        rec = self._idempotency.get((device_id, event_id))
        return copy.deepcopy(rec) if rec else None

    def save_idempotency_record(
        self,
        device_id: str,
        event_id: str,
        payload_hash: str,
        correlation_id: str,
    ) -> None:
        self._idempotency[(device_id, event_id)] = {
            "device_id": device_id,
            "event_id": event_id,
            "payload_hash": payload_hash,
            "correlation_id": correlation_id,
        }

    def delete_device_data(self, tenant_id: str, device_id: str) -> None:
        self._history = [
            r
            for r in self._history
            if not (r["tenant_id"] == tenant_id and r["device_id"] == device_id)
        ]
        for key in list(self._latest.keys()):
            if key[0] == tenant_id and key[1] == device_id:
                del self._latest[key]
        for key in list(self._idempotency.keys()):
            if key[0] == device_id:
                del self._idempotency[key]
        self._quarantine = [
            q
            for q in self._quarantine
            if not (q.get("tenant_id") == tenant_id and q.get("device_id") == device_id)
        ]
