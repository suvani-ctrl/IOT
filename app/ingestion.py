"""Step-by-step procedural telemetry ingestion pipeline + lag simulation queue.

Read `_process_queued_item()` top-to-bottom to trace EVERY reliability rule:
  Step 1: Authenticate device token (unknown device -> quarantine, never crash)
  Step 2: Check for JSON decode poison pill (e.g. non-JSON bytes, NaN token)
  Step 3: Validate required fields & numeric guards (bool, str, NaN, Inf)
  Step 4: Parse & canonicalize event_time to UTC
  Step 5: Normalize units (V <-> kV, C <-> F, etc.) BEFORE idempotency & range checks
  Step 6: Run domain rules (e.g. negative voltage on non-bidirectional meters)
  Step 7: Check idempotency (E2E-03: identical -> skip, conflicting -> quarantine)
  Step 8: Write reading (E2E-04: always store history, never overwrite newer latest)

Lag / recovery simulation (E2E-08):
  An in-process FIFO deque holds incoming items with monotonic offsets.
  - While running (`paused=False`): items are enqueued and drained right away.
  - While paused  (`paused=True`):  items wait in the queue; `GET /admin/lag`
    reports growing `lag = latest_offset - committed_offset`.
  - On `resume()`: queued items drain in FIFO offset order until `lag == 0`.
  
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from adapters.base import MetadataStore, TelemetryStore
from app.units import normalize_unit
from app.validation import (
    ValidationError,
    check_domain_rules,
    compute_idempotency_hash,
    ensure_correlation_id,
    parse_raw_json_bytes,
    validate_event_time,
    validate_numeric_value,
    validate_required_fields,
)


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class QueuedItem:
    """One raw telemetry envelope waiting inside the consumer FIFO queue."""

    offset: int
    device_token: str
    payload: Any
    correlation_id: str
    enqueued_at: str
    pre_error: ValidationError | None = None
    raw_preview: str | None = None


class IngestionService:
    """Coordinates validation, normalization, idempotency, storage, and pause/resume."""

    def __init__(
        self,
        metadata: MetadataStore,
        telemetry: TelemetryStore,
        drain_delay_ms: int = 0,
    ) -> None:
        self.metadata = metadata
        self.telemetry = telemetry
        self.drain_delay_ms = drain_delay_ms

        self._lock = threading.Lock()
        self._queue: deque[QueuedItem] = deque()
        self._paused: bool = False
        self._next_offset: int = 1
        self._committed_offset: int = 0
        self._draining: bool = False

    # -----------------------------------------------------------------------
    # Admin consumer controls (E2E-08)
    # -----------------------------------------------------------------------

    def pause(self) -> dict[str, Any]:
        """Pause the consumer so incoming telemetry accumulates as lag."""
        with self._lock:
            self._paused = True
        return self.get_lag()

    def resume(self, drain_delay_ms: int | None = None) -> dict[str, Any]:
        """Resume the consumer and drain all buffered items in FIFO order.

        If `drain_delay_ms` > 0, draining happens on a background daemon thread
        so E2E tests can poll `GET /admin/lag` and watch offsets catch up live.
        If 0 (default), draining finishes synchronously before returning.
        """
        delay = self.drain_delay_ms if drain_delay_ms is None else max(0, int(drain_delay_ms))

        with self._lock:
            self._paused = False
            if delay > 0 and not self._draining and self._queue:
                self._draining = True
                worker = threading.Thread(
                    target=self._drain_loop,
                    args=(delay,),
                    daemon=True,
                    name="telemetry-drain-worker",
                )
                worker.start()
                return self._lag_snapshot_unlocked()

        # Fast deterministic synchronous drain when delay == 0.
        self._drain_all_sync()
        return self.get_lag()

    def get_lag(self) -> dict[str, Any]:
        with self._lock:
            return self._lag_snapshot_unlocked()

    def _lag_snapshot_unlocked(self) -> dict[str, Any]:
        latest_offset = self._next_offset - 1
        return {
            "paused": self._paused,
            "draining": self._draining,
            "latest_offset": latest_offset,
            "committed_offset": self._committed_offset,
            "lag": len(self._queue),
        }

    def _drain_loop(self, delay_ms: int) -> None:
        while True:
            with self._lock:
                if self._paused or not self._queue:
                    self._draining = False
                    return
                item = self._queue.popleft()
            self._process_queued_item(item)
            with self._lock:
                self._committed_offset = item.offset
            time.sleep(delay_ms / 1000.0)

    def _drain_all_sync(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        while True:
            with self._lock:
                if self._paused or not self._queue:
                    return results
                item = self._queue.popleft()
            result = self._process_queued_item(item)
            with self._lock:
                self._committed_offset = item.offset
            results.append(result)

    # -----------------------------------------------------------------------
    # Public ingestion entry point
    # -----------------------------------------------------------------------

    def submit_raw(
        self,
        device_token: str,
        raw_body: bytes,
        header_correlation_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Accept raw HTTP bytes for a single reading or a batch list.

        Returns `(http_status_code, response_body_dict)`.
        Never raises on poison pills — bad items are quarantined safely.
        """
        raw_preview = raw_body.decode("utf-8", errors="replace")[:500]
        fallback_cid = ensure_correlation_id(header_value=header_correlation_id)

        # Decode raw bytes strictly so malformed JSON or `NaN` tokens don't
        # crash the worker or bypass quarantine with a FastAPI 422.
        items_to_enqueue: list[QueuedItem] = []
        now = _now_utc_iso()

        try:
            decoded = parse_raw_json_bytes(raw_body)
        except ValidationError as exc:
            items_to_enqueue.append(
                self._make_queued_item(
                    device_token=device_token,
                    payload=None,
                    correlation_id=fallback_cid,
                    enqueued_at=now,
                    pre_error=exc,
                    raw_preview=raw_preview,
                )
            )
        else:
            # Support both a single JSON object `{...}` and a batch array `[{...}, {...}]`.
            # Processing batch entries independently ensures valid items keep flowing
            # even when one entry in the batch is a poison pill (E2E-07).
            raw_list = decoded if isinstance(decoded, list) else [decoded]
            if not raw_list:
                items_to_enqueue.append(
                    self._make_queued_item(
                        device_token=device_token,
                        payload=raw_list,
                        correlation_id=fallback_cid,
                        enqueued_at=now,
                        pre_error=ValidationError("EMPTY_BATCH", "Telemetry batch list is empty."),
                        raw_preview=raw_preview,
                    )
                )
            else:
                for entry in raw_list:
                    entry_cid = ensure_correlation_id(
                        payload_value=entry.get("correlation_id") if isinstance(entry, dict) else None,
                        header_value=header_correlation_id,
                    )
                    items_to_enqueue.append(
                        self._make_queued_item(
                            device_token=device_token,
                            payload=entry,
                            correlation_id=entry_cid,
                            enqueued_at=now,
                            raw_preview=str(entry)[:500],
                        )
                    )

        # Enqueue every item in order.
        offsets: list[int] = []
        with self._lock:
            for item in items_to_enqueue:
                item.offset = self._next_offset
                self._next_offset += 1
                offsets.append(item.offset)
                self._queue.append(item)
            paused = self._paused
            lag_info = self._lag_snapshot_unlocked()

        # When paused (E2E-08), acknowledge receipt with 202 and leave items in queue.
        if paused:
            return 202, {
                "status": "queued",
                "queued": len(items_to_enqueue),
                "offsets": offsets,
                "lag": lag_info["lag"],
                "correlation_ids": [i.correlation_id for i in items_to_enqueue],
            }

        # When running, drain immediately and return a per-item breakdown.
        results = self._drain_all_sync()
        summary = {
            "accepted": sum(1 for r in results if r["status"] == "accepted"),
            "duplicate": sum(1 for r in results if r["status"] == "duplicate"),
            "quarantined": sum(1 for r in results if r["status"] == "quarantined"),
            "results": results,
        }
        return 200, summary

    def _make_queued_item(
        self,
        device_token: str,
        payload: Any,
        correlation_id: str,
        enqueued_at: str,
        pre_error: ValidationError | None = None,
        raw_preview: str | None = None,
    ) -> QueuedItem:
        return QueuedItem(
            offset=0,  # Assigned under lock during enqueue.
            device_token=device_token,
            payload=payload,
            correlation_id=correlation_id,
            enqueued_at=enqueued_at,
            pre_error=pre_error,
            raw_preview=raw_preview,
        )

    # -----------------------------------------------------------------------
    # Core procedural pipeline — trace every failure path right here!
    # -----------------------------------------------------------------------

    def _quarantine(
        self,
        *,
        tenant_id: str | None,
        device_id: str | None,
        event_id: str | None,
        reason: str,
        detail: str,
        correlation_id: str,
        raw_payload: Any,
        offset: int,
    ) -> dict[str, Any]:
        entry = self.telemetry.write_quarantine(
            {
                "tenant_id": tenant_id,
                "device_id": device_id,
                "event_id": event_id,
                "reason": reason,
                "detail": detail,
                "correlation_id": correlation_id,
                "raw_payload": raw_payload,
                "quarantined_at": _now_utc_iso(),
            }
        )
        return {
            "offset": offset,
            "status": "quarantined",
            "reason": reason,
            "detail": detail,
            "correlation_id": correlation_id,
            "quarantine_id": entry["quarantine_id"],
        }

    def _process_queued_item(self, item: QueuedItem) -> dict[str, Any]:
        correlation_id = item.correlation_id
        event_id = item.payload.get("event_id") if isinstance(item.payload, dict) else None

        # Catch-all safety net so an unexpected bug in one message never kills the worker.
        try:
            # Step 1: Authenticate device token (E2E-07: unknown device -> quarantine).
            device = self.metadata.get_device_by_token(item.device_token)
            if device is None:
                return self._quarantine(
                    tenant_id=None,
                    device_id=None,
                    event_id=event_id,
                    reason="UNKNOWN_DEVICE",
                    detail=f"No device registered for token {item.device_token!r}.",
                    correlation_id=correlation_id,
                    raw_payload=item.raw_preview,
                    offset=item.offset,
                )

            tenant_id = device["tenant_id"]
            device_id = device["device_id"]

            # Step 2: Check for JSON decoding / NaN-token error caught before enqueue.
            if item.pre_error is not None:
                return self._quarantine(
                    tenant_id=tenant_id,
                    device_id=device_id,
                    event_id=event_id,
                    reason=item.pre_error.reason,
                    detail=item.pre_error.detail,
                    correlation_id=correlation_id,
                    raw_payload=item.raw_preview,
                    offset=item.offset,
                )

            # Step 3: Validate required fields and numeric guards (bool, str, NaN, Inf).
            try:
                payload = validate_required_fields(item.payload)
                raw_value = validate_numeric_value(payload["value"])
                # Step 4: Canonicalize event_time to UTC ISO-8601 ('Z').
                canonical_time = validate_event_time(payload["event_time"])
                # Step 5: Normalize units BEFORE idempotency and range checks.
                normalized_value, normalized_unit = normalize_unit(raw_value, payload["unit"])
                # Step 6: Domain rules (negative voltage on non-bidirectional meter, etc.).
                check_domain_rules(payload["metric"], normalized_value, normalized_unit, device)
            except ValidationError as exc:
                return self._quarantine(
                    tenant_id=tenant_id,
                    device_id=device_id,
                    event_id=event_id,
                    reason=exc.reason,
                    detail=exc.detail,
                    correlation_id=correlation_id,
                    raw_payload=item.raw_preview,
                    offset=item.offset,
                )
            except ValueError as exc:
                # Raised by normalize_unit() on unsupported unit strings.
                return self._quarantine(
                    tenant_id=tenant_id,
                    device_id=device_id,
                    event_id=event_id,
                    reason="UNSUPPORTED_UNIT",
                    detail=str(exc),
                    correlation_id=correlation_id,
                    raw_payload=item.raw_preview,
                    offset=item.offset,
                )

            metric = payload["metric"].strip()

            # Step 7: Idempotency check (E2E-03).
            # Only enforced when the caller supplies an `event_id`.
            payload_hash = compute_idempotency_hash(
                device_id=device_id,
                metric=metric,
                normalized_value=normalized_value,
                normalized_unit=normalized_unit,
                canonical_event_time=canonical_time,
            )
            if isinstance(event_id, str) and event_id.strip():
                event_id = event_id.strip()
                existing = self.telemetry.get_idempotency_record(device_id, event_id)
                if existing is not None:
                    if existing["payload_hash"] == payload_hash:
                        # Exact same event after unit normalization -> safely ignore retry!
                        return {
                            "offset": item.offset,
                            "status": "duplicate",
                            "device_id": device_id,
                            "event_id": event_id,
                            "correlation_id": correlation_id,
                            "payload_hash": payload_hash,
                        }
                    # Same event_id, DIFFERENT normalized payload -> flag as conflict!
                    return self._quarantine(
                        tenant_id=tenant_id,
                        device_id=device_id,
                        event_id=event_id,
                        reason="IDEMPOTENCY_CONFLICT",
                        detail=(
                            f"event_id {event_id!r} was already seen for {device_id} "
                            f"with a different normalized payload."
                        ),
                        correlation_id=correlation_id,
                        raw_payload=item.raw_preview,
                        offset=item.offset,
                    )

            # Step 8: Persist reading (E2E-04 out-of-order guard runs inside the adapter).
            reading = {
                "tenant_id": tenant_id,
                "device_id": device_id,
                "metric": metric,
                "value": normalized_value,
                "unit": normalized_unit,
                "event_time": canonical_time,
                "correlation_id": correlation_id,
                "ingested_at": _now_utc_iso(),
                "event_id": event_id,
            }
            saved = self.telemetry.write_reading(reading)

            if isinstance(event_id, str) and event_id:
                self.telemetry.save_idempotency_record(
                    device_id=device_id,
                    event_id=event_id,
                    payload_hash=payload_hash,
                    correlation_id=correlation_id,
                )

            return {
                "offset": item.offset,
                "status": "accepted",
                "device_id": device_id,
                "metric": metric,
                "value": normalized_value,
                "unit": normalized_unit,
                "event_time": canonical_time,
                "latest_updated": saved["latest_updated"],
                "correlation_id": correlation_id,
                "event_id": event_id,
            }
        except Exception as exc:
            # Final guardrail: log into quarantine instead of crashing the consumer loop.
            return self._quarantine(
                tenant_id=None,
                device_id=None,
                event_id=event_id,
                reason="INTERNAL_PROCESSING_ERROR",
                detail=f"{type(exc).__name__}: {exc}",
                correlation_id=correlation_id,
                raw_payload=item.raw_preview,
                offset=item.offset,
            )
