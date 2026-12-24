"""TimescaleDB / PostgreSQL adapter for normalized telemetry and quarantine.
a
Tables created automatically on startup (idempotent DDL):
  - telemetry_readings: hypertable (when Timescale extension is present) storing history
  - telemetry_latest:   one row per (tenant_id, device_id, metric) guarded by event_time
  - idempotency_keys:   (device_id, event_id) -> normalized payload_hash
  - quarantine_events:  invalid, poison-pill, or conflicting telemetry records
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from adapters.base import TelemetryStore


def _iso_utc(value: Any) -> str:
    """Convert a Postgres datetime (or ISO string) into canonical ISO-8601 UTC string."""
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return str(value)


class TimescaleTelemetryStore(TelemetryStore):
    """Concrete TelemetryStore backed by TimescaleDB / PostgreSQL via psycopg v3."""

    def __init__(self, dsn: str) -> None:
        # Imported lazily so unit/memory runs do not require psycopg installed.
        import psycopg
        from psycopg.rows import dict_row

        self._psycopg = psycopg
        self._dict_row = dict_row
        self._dsn = dsn
        self._init_schema()

    def _connect(self):
        return self._psycopg.connect(self._dsn, row_factory=self._dict_row)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Enable TimescaleDB if available (gracefully skipped on plain Postgres).
                try:
                    cur.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
                except Exception:
                    conn.rollback()

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry_readings (
                        tenant_id       TEXT NOT NULL,
                        device_id       TEXT NOT NULL,
                        metric          TEXT NOT NULL,
                        value           DOUBLE PRECISION NOT NULL,
                        unit            TEXT NOT NULL,
                        event_time      TIMESTAMPTZ NOT NULL,
                        correlation_id  TEXT NOT NULL,
                        ingested_at     TIMESTAMPTZ NOT NULL,
                        event_id        TEXT
                    );
                    """
                )
                try:
                    cur.execute(
                        "SELECT create_hypertable('telemetry_readings', 'event_time', if_not_exists => TRUE);"
                    )
                except Exception:
                    conn.rollback()

                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_telemetry_lookup
                    ON telemetry_readings (tenant_id, device_id, metric, event_time DESC);
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry_latest (
                        tenant_id       TEXT NOT NULL,
                        device_id       TEXT NOT NULL,
                        metric          TEXT NOT NULL,
                        value           DOUBLE PRECISION NOT NULL,
                        unit            TEXT NOT NULL,
                        event_time      TIMESTAMPTZ NOT NULL,
                        correlation_id  TEXT NOT NULL,
                        ingested_at     TIMESTAMPTZ NOT NULL,
                        event_id        TEXT,
                        PRIMARY KEY (tenant_id, device_id, metric)
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS idempotency_keys (
                        device_id       TEXT NOT NULL,
                        event_id        TEXT NOT NULL,
                        payload_hash    TEXT NOT NULL,
                        correlation_id  TEXT NOT NULL,
                        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (device_id, event_id)
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS quarantine_events (
                        quarantine_id   BIGSERIAL PRIMARY KEY,
                        tenant_id       TEXT,
                        device_id       TEXT,
                        event_id        TEXT,
                        reason          TEXT NOT NULL,
                        detail          TEXT NOT NULL,
                        correlation_id  TEXT NOT NULL,
                        raw_payload     TEXT,
                        quarantined_at  TIMESTAMPTZ NOT NULL
                    );
                    """
                )
            conn.commit()

    def write_reading(self, reading: dict[str, Any]) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                # 1. Always append to historical readings table.
                cur.execute(
                    """
                    INSERT INTO telemetry_readings
                        (tenant_id, device_id, metric, value, unit, event_time, correlation_id, ingested_at, event_id)
                    VALUES
                        (%(tenant_id)s, %(device_id)s, %(metric)s, %(value)s, %(unit)s,
                         %(event_time)s, %(correlation_id)s, %(ingested_at)s, %(event_id)s);
                    """,
                    reading,
                )

                # 2. Out-of-order guard (E2E-04) performed atomically in SQL:
                # Only update telemetry_latest when incoming event_time >= stored event_time.
                cur.execute(
                    """
                    INSERT INTO telemetry_latest
                        (tenant_id, device_id, metric, value, unit, event_time, correlation_id, ingested_at, event_id)
                    VALUES
                        (%(tenant_id)s, %(device_id)s, %(metric)s, %(value)s, %(unit)s,
                         %(event_time)s, %(correlation_id)s, %(ingested_at)s, %(event_id)s)
                    ON CONFLICT (tenant_id, device_id, metric) DO UPDATE
                    SET value          = EXCLUDED.value,
                        unit           = EXCLUDED.unit,
                        event_time     = EXCLUDED.event_time,
                        correlation_id = EXCLUDED.correlation_id,
                        ingested_at    = EXCLUDED.ingested_at,
                        event_id       = EXCLUDED.event_id
                    WHERE EXCLUDED.event_time >= telemetry_latest.event_time
                    RETURNING event_time;
                    """,
                    reading,
                )
                updated_row = cur.fetchone()
            conn.commit()

        result = dict(reading)
        result["latest_updated"] = updated_row is not None
        return result

    def get_latest(
        self,
        tenant_id: str,
        device_id: str,
    ) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT tenant_id, device_id, metric, value, unit, event_time,
                           correlation_id, ingested_at, event_id
                    FROM telemetry_latest
                    WHERE tenant_id = %s AND device_id = %s;
                    """,
                    (tenant_id, device_id),
                )
                rows = cur.fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(row)
            item["event_time"] = _iso_utc(item["event_time"])
            item["ingested_at"] = _iso_utc(item["ingested_at"])
            out[item["metric"]] = item
        return out

    def get_history(
        self,
        tenant_id: str,
        device_id: str,
        metric: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if metric:
                    cur.execute(
                        """
                        SELECT tenant_id, device_id, metric, value, unit, event_time,
                               correlation_id, ingested_at, event_id
                        FROM telemetry_readings
                        WHERE tenant_id = %s AND device_id = %s AND metric = %s
                        ORDER BY event_time DESC
                        LIMIT %s;
                        """,
                        (tenant_id, device_id, metric, limit),
                    )
                else:
                    cur.execute(
                        """
                        SELECT tenant_id, device_id, metric, value, unit, event_time,
                               correlation_id, ingested_at, event_id
                        FROM telemetry_readings
                        WHERE tenant_id = %s AND device_id = %s
                        ORDER BY event_time DESC
                        LIMIT %s;
                        """,
                        (tenant_id, device_id, limit),
                    )
                rows = cur.fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["event_time"] = _iso_utc(item["event_time"])
            item["ingested_at"] = _iso_utc(item["ingested_at"])
            out.append(item)
        return out

    def write_quarantine(self, entry: dict[str, Any]) -> dict[str, Any]:
        raw_payload = entry.get("raw_payload")
        if raw_payload is not None and not isinstance(raw_payload, str):
            raw_payload = json.dumps(raw_payload, default=str)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO quarantine_events
                        (tenant_id, device_id, event_id, reason, detail, correlation_id, raw_payload, quarantined_at)
                    VALUES
                        (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING quarantine_id;
                    """,
                    (
                        entry.get("tenant_id"),
                        entry.get("device_id"),
                        entry.get("event_id"),
                        entry["reason"],
                        entry["detail"],
                        entry["correlation_id"],
                        raw_payload,
                        entry["quarantined_at"],
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        saved = dict(entry)
        saved["quarantine_id"] = row["quarantine_id"]
        return saved

    def get_quarantine(
        self,
        tenant_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if tenant_id is not None:
                    cur.execute(
                        """
                        SELECT quarantine_id, tenant_id, device_id, event_id, reason, detail,
                               correlation_id, raw_payload, quarantined_at
                        FROM quarantine_events
                        WHERE tenant_id = %s
                        ORDER BY quarantine_id DESC
                        LIMIT %s;
                        """,
                        (tenant_id, limit),
                    )
                else:
                    cur.execute(
                        """
                        SELECT quarantine_id, tenant_id, device_id, event_id, reason, detail,
                               correlation_id, raw_payload, quarantined_at
                        FROM quarantine_events
                        ORDER BY quarantine_id DESC
                        LIMIT %s;
                        """,
                        (limit,),
                    )
                rows = cur.fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["quarantined_at"] = _iso_utc(item["quarantined_at"])
            out.append(item)
        return out

    def get_idempotency_record(
        self,
        device_id: str,
        event_id: str,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT device_id, event_id, payload_hash, correlation_id
                    FROM idempotency_keys
                    WHERE device_id = %s AND event_id = %s;
                    """,
                    (device_id, event_id),
                )
                row = cur.fetchone()
        return dict(row) if row else None

    def save_idempotency_record(
        self,
        device_id: str,
        event_id: str,
        payload_hash: str,
        correlation_id: str,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO idempotency_keys (device_id, event_id, payload_hash, correlation_id)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (device_id, event_id) DO NOTHING;
                    """,
                    (device_id, event_id, payload_hash, correlation_id),
                )
            conn.commit()

    def delete_device_data(self, tenant_id: str, device_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM telemetry_readings WHERE tenant_id = %s AND device_id = %s;",
                    (tenant_id, device_id),
                )
                cur.execute(
                    "DELETE FROM telemetry_latest WHERE tenant_id = %s AND device_id = %s;",
                    (tenant_id, device_id),
                )
                cur.execute(
                    "DELETE FROM idempotency_keys WHERE device_id = %s;",
                    (device_id,),
                )
                cur.execute(
                    "DELETE FROM quarantine_events WHERE tenant_id = %s AND device_id = %s;",
                    (tenant_id, device_id),
                )
            conn.commit()
