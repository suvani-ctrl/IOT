# SDET Study Guide & Failure-Mode Map

This lab is designed so you can read a failure scenario, jump straight to the exact procedural code that guards it, and then write or extend a test in `tests/`.

## Architecture at a Glance

```mermaid
flowchart LR
    D["Device / Simulator"] -->|"POST /api/v1/{device_token}/telemetry"| Q["IngestionService FIFO Queue"]
    Q --> P["Procedural Pipeline\n(parse -> validate -> normalize -> rules -> idempotency)"]
    P -->|Valid| TS["TelemetryStore\n(Memory or TimescaleDB)"]
    P -->|"Poison Pill / Conflict"| QR["Quarantine Log"]
    UI["Stub Web UI / API Client"] -->|"X-Authorization"| API["FastAPI REST Routes"]
    API --> MD["MetadataStore\n(Memory or MongoDB)"]
    API --> TS
    API -->|"Pause / Resume / Lag"| Q
```

## File-to-Failure-Mode Map

| Failure Mode / Scenario | Core Implementation | Key Function / Check | Starter Test(s) |
| :--- | :--- | :--- | :--- |
| **Unit normalization** (`V <-> kV <-> mV`, `C <-> F <-> K`) | [app/units.py](../app/units.py) | `normalize_unit()`, `convert_unit()` | [test_units.py](../tests/unit/test_units.py) |
| **Poison pills: non-JSON, empty body, NaN/Inf JSON tokens** | [app/validation.py](../app/validation.py) | `parse_raw_json_bytes()` with `parse_constant` | [test_validation.py](../tests/unit/test_validation.py), [test_poison_pills_e2e07.py](../tests/e2e/test_poison_pills_e2e07.py) |
| **Poison pills: `bool` masquerading as `int`, strings, `NaN`, `Inf`** | [app/validation.py](../app/validation.py) | `validate_numeric_value()` (checks `isinstance(x, bool)` first!) | [test_validation.py](../tests/unit/test_validation.py), [test_poison_pills_e2e07.py](../tests/e2e/test_poison_pills_e2e07.py) |
| **Negative voltage on non-bidirectional meter** | [app/validation.py](../app/validation.py) | `check_domain_rules()` checks `device["bidirectional_allowed"]` | [test_validation.py](../tests/unit/test_validation.py), [test_poison_pills_e2e07.py](../tests/e2e/test_poison_pills_e2e07.py) |
| **Unknown device token & mixed batch resilience (E2E-07)** | [app/ingestion.py](../app/ingestion.py) | `submit_raw()` enqueues batch items separately; Step 1 quarantines `UNKNOWN_DEVICE` | [test_poison_pills_e2e07.py](../tests/e2e/test_poison_pills_e2e07.py) |
| **Correlation ID preservation & fallback `trace_id`** | [app/validation.py](../app/validation.py) | `ensure_correlation_id()` | [test_validation.py](../tests/unit/test_validation.py), [test_poison_pills_e2e07.py](../tests/e2e/test_poison_pills_e2e07.py) |
| **Idempotency duplicate vs conflict after normalization (E2E-03)** | [app/validation.py](../app/validation.py), [app/ingestion.py](../app/ingestion.py) | `compute_idempotency_hash()` + Step 7 in `_process_queued_item()` | [test_idempotency.py](../tests/unit/test_idempotency.py), [test_idempotency_e2e03.py](../tests/e2e/test_idempotency_e2e03.py) |
| **Out-of-order timestamps (E2E-04)** | [adapters/memory.py](../adapters/memory.py), [adapters/timescale.py](../adapters/timescale.py) | `write_reading()` (`event_time >= current.event_time` / SQL `WHERE EXCLUDED.event_time >= ...`) | [test_idempotency.py](../tests/unit/test_idempotency.py), [test_out_of_order_e2e04.py](../tests/e2e/test_out_of_order_e2e04.py) |
| **Cross-tenant isolation (E2E-06)** | [app/auth.py](../app/auth.py), [app/main.py](../app/main.py) | `resolve_tenant_id()`, `_get_owned_device_or_404()` (returns `404`, not `403`) | [test_auth.py](../tests/api/test_auth.py), [test_isolation_e2e06.py](../tests/api/test_isolation_e2e06.py) |
| **Consumer lag simulation & recovery (E2E-08)** | [app/ingestion.py](../app/ingestion.py) | `pause()`, `resume()`, `get_lag()`, `_drain_loop()` | [test_lag_recovery_e2e08.py](../tests/e2e/test_lag_recovery_e2e08.py) |
| **Swappable dual-DB adapter contracts** | [adapters/base.py](../adapters/base.py), [adapters/mongo.py](../adapters/mongo.py), [adapters/timescale.py](../adapters/timescale.py) | `MetadataStore`, `TelemetryStore` | Used transparently by `create_app()` |
| **API contract regression detection** | [framework/data/schemas.py](../framework/data/schemas.py) | Pydantic `model_validate()` schemas | [test_contracts.py](../tests/api/test_contracts.py) |
| **UI locator/assertion separation (POM)** | [framework/pages/devices_page.py](../framework/pages/devices_page.py), [framework/pages/telemetry_panel.py](../framework/pages/telemetry_panel.py) | Actions & getters only — assertions live in tests | [test_devices_ui.py](../tests/ui/test_devices_ui.py) |

## Tracing the Ingestion Pipeline Step by Step

Open [app/ingestion.py](../app/ingestion.py) and follow `_process_queued_item()`:

1. **Authenticate device token**: Unknown tokens never return a 500 or crash the consumer; they land in quarantine as `UNKNOWN_DEVICE`.
2. **Pre-enqueue JSON errors**: Malformed JSON, empty bodies, or raw `NaN`/`Infinity` tokens are caught by `parse_raw_json_bytes()` and quarantined as `INVALID_JSON` or `NAN_OR_INF_JSON`.
3. **Structural & numeric guards**: Missing fields (`MISSING_FIELDS`), booleans (`BOOLEAN_VALUE`), non-numeric strings (`NON_NUMERIC_VALUE`), and `NaN`/`Inf` floats are rejected explicitly.
4. **Canonical timestamp**: `event_time` is normalized to UTC ending in `Z` so `+02:00` and `Z` representing the same instant compare cleanly.
5. **Normalize units first**: `1.0 kV` becomes `1000.0 V`; `68 F` becomes `20.0 C`. Doing this *before* Step 6 and Step 7 is the single most important design invariant in the platform.
6. **Domain rules**: Rejects negative voltage on devices with `bidirectional_allowed=False` and temperatures below absolute zero (`-273.15 C`).
7. **Idempotency check (E2E-03)**: Computes a SHA-256 fingerprint from the normalized payload. Same hash -> `duplicate` (ignored). Different hash -> `IDEMPOTENCY_CONFLICT` (quarantined).
8. **Write reading with out-of-order guard (E2E-04)**: Always appends to history; only updates `latest` when `event_time >= current_latest.event_time`.

## Why Wait With `wait_for()` Instead of `time.sleep()`?

See [framework/fixtures/polling.py](../framework/fixtures/polling.py).
- Hardcoded sleeps are **both too slow** (waiting 2s for work that took 15ms) **and too flaky** (failing when CI takes 2.1s).
- `wait_for(predicate, timeout=5.0, interval=0.05)` exits immediately on success and raises an actionable `TimeoutError` on failure.

## 3 Homework Test Variants to Implement

Try adding these three tests on your own without modifying `app/` unless you find a real bug!

### Homework 1: Temperature Idempotency & Tie-Breaking (Unit + E2E-03/E2E-04 Variant)
- **Goal**: Prove that sending `event_id="evt-temp-tie"` as `68 F` at `2026-06-01T12:00:00+02:00` and retrying it as `20 C` at `2026-06-01T10:00:00Z` is treated as an **idempotent duplicate** (1 history row, `duplicate == 1`).
- **Bonus**: Send a *second* unique `event_id` with the exact same `event_time` (`2026-06-01T10:00:00Z`) and a different temperature (`21 C`). Trace `adapters/memory.py` and `adapters/timescale.py` to decide whether `>=` should overwrite `latest`, then assert that documented tie-breaker behavior.
- **Where to add**: `tests/e2e/test_idempotency_e2e03.py`

### Homework 2: Cross-Tenant Quarantine & Delete Isolation (API / E2E-06 Variant)
- **Goal**: Verify that `tenant-b` **cannot**:
  1. Delete a `tenant-a` device (`DELETE /api/devices/{id}` returns `404` and the device still exists for `tenant-a`).
  2. Read `tenant-a`'s quarantined conflict records via `GET /api/quarantine` when sending `tenant-b`'s `X-Authorization` header.
- **Bonus**: Check what happens if `tenant-b` passes `?tenant_id=tenant-a` *together with* `tenant-b`'s `X-Authorization` header. Confirm `app/main.py` overrides the query param with the authenticated tenant!
- **Where to add**: `tests/api/test_isolation_e2e06.py`

### Homework 3: Poison Pill During Consumer Lag Recovery (E2E-07 + E2E-08 Combined + UI Variant)
- **Goal**:
  1. Pause the consumer via `DevicesPage.pause_consumer()` (or API).
  2. Ingest a **mixed batch** containing 1 valid voltage reading, 1 boolean poison pill, and 1 negative voltage reading on a non-bidirectional meter.
  3. Assert `lag == 3` and the UI badge displays `PAUSED`.
  4. Resume via `DevicesPage.resume_consumer()`, poll with `wait_for()` until `lag == 0`, then verify:
     - The valid reading appears in `TelemetryPanel`.
     - The 2 poison pills appear in the quarantine table with their exact `correlation_id` values.
     - No valid message was dropped or reordered behind a failed message.
- **Where to add**: `tests/e2e/test_lag_recovery_e2e08.py` (API) and `tests/ui/test_devices_ui.py` (Playwright POM)
