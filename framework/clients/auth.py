from __future__ import annotations


def auth_headers(
    token: str | None,
    *,
    use_bearer: bool = False,
    correlation_id: str | None = None,
) -> dict[str, str]:
    """Build standard HTTP headers for tenant-scoped REST endpoints."""
    headers: dict[str, str] = {}
    if token:
        headers["X-Authorization"] = f"Bearer {token}" if use_bearer else token
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    return headers
