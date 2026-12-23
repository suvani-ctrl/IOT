from __future__ import annotations

from typing import Any

from framework.clients.auth import auth_headers


class PlatformClient:
    """Wraps `/api/devices`, `/api/quarantine`, and `/admin/*` endpoints."""

    def __init__(self, http_client: Any, base_url: str = "") -> None:
        self._http = http_client
        self._base_url = base_url.rstrip("/")

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    def health(self) -> Any:
        return self._http.get(self._url("/health"))

    def login(self, username: str, password: str) -> Any:
        return self._http.post(
            self._url("/api/auth/login"),
            json={"username": username, "password": password},
        )

    def logout(self, api_key: str | None = None) -> Any:
        return self._http.post(
            self._url("/api/auth/logout"),
            headers=auth_headers(api_key),
        )

    def me(self, api_key: str | None = None) -> Any:
        return self._http.get(
            self._url("/api/auth/me"),
            headers=auth_headers(api_key),
        )

    def admin_overview(self, api_key: str | None, *, tenant_id: str | None = None) -> Any:
        params = {"tenant_id": tenant_id} if tenant_id else None
        return self._http.get(
            self._url("/api/admin/overview"),
            params=params,
            headers=auth_headers(api_key),
        )

    def admin_sites(self, api_key: str | None) -> Any:
        return self._http.get(
            self._url("/api/admin/sites"),
            headers=auth_headers(api_key),
        )

    def list_devices(self, api_key: str | None, *, use_bearer: bool = False) -> Any:
        return self._http.get(
            self._url("/api/devices"),
            headers=auth_headers(api_key, use_bearer=use_bearer),
        )

    def create_device(self, api_key: str, device: dict[str, Any]) -> Any:
        return self._http.post(
            self._url("/api/devices"),
            json=device,
            headers=auth_headers(api_key),
        )

    def get_device(
        self,
        device_id: str,
        api_key: str | None,
        *,
        use_bearer: bool = False,
    ) -> Any:
        return self._http.get(
            self._url(f"/api/devices/{device_id}"),
            headers=auth_headers(api_key, use_bearer=use_bearer),
        )

    def delete_device(self, device_id: str, api_key: str) -> Any:
        return self._http.delete(
            self._url(f"/api/devices/{device_id}"),
            headers=auth_headers(api_key),
        )

    def get_latest(
        self,
        device_id: str,
        api_key: str | None,
        *,
        use_bearer: bool = False,
    ) -> Any:
        return self._http.get(
            self._url(f"/api/devices/{device_id}/telemetry/latest"),
            headers=auth_headers(api_key, use_bearer=use_bearer),
        )

    def get_history(
        self,
        device_id: str,
        api_key: str | None,
        *,
        metric: str | None = None,
        limit: int = 100,
    ) -> Any:
        params: dict[str, Any] = {"limit": limit}
        if metric:
            params["metric"] = metric
        return self._http.get(
            self._url(f"/api/devices/{device_id}/telemetry/history"),
            params=params,
            headers=auth_headers(api_key),
        )

    def get_quarantine(
        self,
        *,
        api_key: str | None = None,
        tenant_id: str | None = None,
        limit: int = 100,
    ) -> Any:
        params: dict[str, Any] = {"limit": limit}
        if tenant_id:
            params["tenant_id"] = tenant_id
        return self._http.get(
            self._url("/api/quarantine"),
            params=params,
            headers=auth_headers(api_key),
        )

    def pause_consumer(self, *, api_key: str | None = None) -> Any:
        return self._http.post(
            self._url("/admin/consumer/pause"),
            headers=auth_headers(api_key),
        )

    def resume_consumer(
        self,
        *,
        api_key: str | None = None,
        drain_delay_ms: int | None = None,
    ) -> Any:
        params = {"drain_delay_ms": drain_delay_ms} if drain_delay_ms is not None else None
        return self._http.post(
            self._url("/admin/consumer/resume"),
            params=params,
            headers=auth_headers(api_key),
        )

    def get_lag(self, *, api_key: str | None = None) -> Any:
        return self._http.get(
            self._url("/admin/lag"),
            headers=auth_headers(api_key),
        )
