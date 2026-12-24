"""Production-style HTTP endpoint checker using the requests library.

Examples:
    python scripts/check_endpoints.py --base-url http://127.0.0.1:8000
    python scripts/check_endpoints.py --base-url http://127.0.0.1:8000 \
        --method GET --endpoint /api/devices --header "X-Authorization=tb-key"
    python scripts/check_endpoints.py --base-url http://127.0.0.1:8000 \
        --config endpoint-checks.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


@dataclass(frozen=True)
class EndpointSpec:
    name: str
    method: str = "GET"
    path: str = "/"
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    json_body: Any = None
    expected_statuses: tuple[int, ...] = (200,)
    timeout: float = 10.0


@dataclass(frozen=True)
class CheckResult:
    spec: EndpointSpec
    success: bool
    status_code: int | None = None
    elapsed_ms: float | None = None
    error: str | None = None
    response_body: str | None = None


class EndpointChecker:
    """Run endpoint checks with one configured requests Session."""

    def __init__(
        self,
        base_url: str,
        *,
        retries: int = 2,
        backoff_factor: float = 0.5,
    ) -> None:
        if not base_url or not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http:// or https:// URL")

        self.base_url = base_url.rstrip("/") + "/"
        self.session = requests.Session()
        retry = Retry(
            total=retries,
            connect=retries,
            read=retries,
            status=retries,
            backoff_factor=backoff_factor,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "EndpointChecker":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def check(self, spec: EndpointSpec) -> CheckResult:
        url = urljoin(self.base_url, spec.path.lstrip("/"))
        try:
            response = self.session.request(
                method=spec.method.upper(),
                url=url,
                headers=spec.headers or None,
                params=spec.params or None,
                json=spec.json_body,
                timeout=spec.timeout,
            )
        except requests.RequestException as exc:
            return CheckResult(
                spec=spec,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
            )

        elapsed_ms = response.elapsed.total_seconds() * 1000
        status_ok = response.status_code in spec.expected_statuses
        body = ""
        try:
            body = response.text[:500]
        except (AttributeError, UnicodeDecodeError):
            body = "<unreadable response body>"

        return CheckResult(
            spec=spec,
            success=status_ok,
            status_code=response.status_code,
            elapsed_ms=elapsed_ms,
            error=None if status_ok else (
                f"expected status {list(spec.expected_statuses)}, "
                f"received {response.status_code}"
            ),
            response_body=body,
        )

    def run(self, specs: Iterable[EndpointSpec]) -> list[CheckResult]:
        return [self.check(spec) for spec in specs]


def parse_headers(values: Iterable[str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"invalid header {value!r}; expected Name=Value")
        name, header_value = value.split("=", 1)
        if not name.strip():
            raise ValueError(f"invalid header {value!r}; header name is empty")
        headers[name.strip()] = header_value.strip()
    return headers


def parse_statuses(value: Any) -> tuple[int, ...]:
    if value is None:
        return (200,)
    if isinstance(value, int):
        return (value,)
    if isinstance(value, list) and value and all(isinstance(item, int) for item in value):
        return tuple(value)
    raise ValueError("expected_statuses must be an integer or a non-empty integer array")


def endpoint_from_mapping(data: Mapping[str, Any], index: int) -> EndpointSpec:
    try:
        path = str(data["path"])
    except KeyError as exc:
        raise ValueError(f"endpoint #{index + 1} is missing 'path'") from exc

    try:
        timeout = float(data.get("timeout", 10.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"endpoint #{index + 1} has invalid timeout") from exc
    if timeout <= 0:
        raise ValueError(f"endpoint #{index + 1} timeout must be greater than zero")

    headers = data.get("headers", {})
    params = data.get("params", {})
    if not isinstance(headers, dict) or not isinstance(params, dict):
        raise ValueError(
            f"endpoint #{index + 1} fields 'headers' and 'params' must be JSON objects"
        )

    return EndpointSpec(
        name=str(data.get("name", path)),
        method=str(data.get("method", "GET")).upper(),
        path=path,
        headers=headers,
        params=params,
        json_body=data.get("json"),
        expected_statuses=parse_statuses(data.get("expected_statuses")),
        timeout=timeout,
    )


def load_config(path: Path) -> list[EndpointSpec]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"cannot read config {path}: {exc}") from exc

    entries = data.get("endpoints") if isinstance(data, dict) else data
    if not isinstance(entries, list) or not entries:
        raise ValueError("config must contain a non-empty 'endpoints' array")
    if not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("every endpoint config entry must be a JSON object")
    return [endpoint_from_mapping(entry, index) for index, entry in enumerate(entries)]


def print_result(result: CheckResult) -> None:
    marker = "PASS" if result.success else "FAIL"
    elapsed = f" | {result.elapsed_ms:.1f} ms" if result.elapsed_ms is not None else ""
    status = f" | HTTP {result.status_code}" if result.status_code is not None else ""
    print(
        f"[{marker}] {result.spec.name} "
        f"{result.spec.method} {result.spec.path}{status}{elapsed}"
    )
    if result.error:
        print(f"       {result.error}")
    if not result.success and result.response_body:
        print(f"       body: {result.response_body}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check HTTP endpoints with requests")
    parser.add_argument("--base-url", required=True, help="Base URL, for example http://127.0.0.1:8000")
    parser.add_argument("--config", type=Path, help="JSON endpoint configuration")
    parser.add_argument("--endpoint", default="/health", help="Single endpoint path")
    parser.add_argument("--method", default="GET", help="Single endpoint HTTP method")
    parser.add_argument("--header", action="append", default=[], help="Header in Name=Value format")
    parser.add_argument("--expected-status", type=int, action="append", help="Expected HTTP status (repeatable)")
    parser.add_argument("--timeout", type=float, default=10.0, help="Request timeout in seconds")
    parser.add_argument("--retries", type=int, default=2, help="Retry count for transient failures")
    parser.add_argument("--json", dest="json_body", help="JSON request body")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        if args.retries < 0:
            raise ValueError("retries must be zero or greater")

        if args.config:
            specs = load_config(args.config)
        else:
            json_body = json.loads(args.json_body) if args.json_body else None
            specs = [
                EndpointSpec(
                    name=args.endpoint,
                    method=args.method.upper(),
                    path=args.endpoint,
                    headers=parse_headers(args.header),
                    json_body=json_body,
                    expected_statuses=tuple(args.expected_status) if args.expected_status else (200,),
                    timeout=args.timeout,
                )
            ]

        with EndpointChecker(args.base_url, retries=args.retries) as checker:
            results = checker.run(specs)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    for result in results:
        print_result(result)
    return 0 if all(result.success for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
