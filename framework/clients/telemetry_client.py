

from __future__ import annotations

import json
from typing import Any


class TelemetryClient:
    """Sends single readings, batches, or raw poison-pill bytes as a device."""

    def __init__(self, http_client: Any, base_url: str = "") -> None:
        self._http = http_client
        self._base_url = base_url.rstrip("/")

    def _url(self, device_token: str) -> str:
        return f"{self._base_url}/api/v1/{device_token}/telemetry"

    def send_json(
        self,
        device_token: str,
        payload: dict[str, Any] | list[Any],
        *,
        correlation_id: str | None = None,
    ) -> Any:
        """Send a JSON object or batch array using the device's access token."""
        headers = {"Content-Type": "application/json"}
        if correlation_id:
            headers["X-Correlation-ID"] = correlation_id
        # Serialize explicitly so NaN/Inf testing works consistently across clients.
        raw = json.dumps(payload, allow_nan=True).encode("utf-8")
        return self._http.post(self._url(device_token), content=raw, headers=headers) \
            if hasattr(self._http, "base_url") \
            else self._http.post(self._url(device_token), data=raw, headers=headers)

    def send_raw(
        self,
        device_token: str,
        raw_bytes: bytes | str,
        *,
        content_type: str = "application/json",
        correlation_id: str | None = None,
    ) -> Any:
        """Send arbitrary raw bytes (used for non-JSON poison pills in E2E-07)."""
        data = raw_bytes.encode("utf-8") if isinstance(raw_bytes, str) else raw_bytes
        headers = {"Content-Type": content_type}
        if correlation_id:
            headers["X-Correlation-ID"] = correlation_id
        return self._http.post(self._url(device_token), content=data, headers=headers) \
            if hasattr(self._http, "base_url") \
            else self._http.post(self._url(device_token), data=data, headers=headers)
