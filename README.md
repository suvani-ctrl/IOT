# Local IoT Telemetry Platform & SDET Practice Framework


## Quick Start

### Option 1: Fast Zero-Docker Mode (In-Memory Adapters)

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium

# Run unit, API, and E2E tests (isolated in-memory app per test)
pytest -m unit
pytest -m api
pytest -m e2e

# Run Playwright POM tests (auto-starts local uvicorn stub UI)
pytest -m ui
```

Or launch the API + stub Web UI manually:

```bash
uvicorn app.main:app --reload
# Open http://127.0.0.1:8000 in your browser
# Open http://127.0.0.1:8000/docs for interactive Swagger UI
```

### Check live endpoints with requests

Run a one-off health check:

```bash
python scripts/check_endpoints.py --base-url http://127.0.0.1:8000
```

Check a protected endpoint or send a JSON body:

```bash
python scripts/check_endpoints.py --base-url http://127.0.0.1:8000 \
  --endpoint /api/devices \
  --header "X-Authorization=tb-key-tenant-a-local" \
  --expected-status 200
```

The checker also accepts an optional JSON array or `{"endpoints": [...]}` config.
Example:

```json
{
  "endpoints": [
    {"name": "health", "path": "/health", "expected_statuses": [200]},
    {"name": "devices", "path": "/api/devices", "headers": {"X-Authorization": "tb-key-tenant-a-local"}}
  ]
}
```

```bash
python scripts/check_endpoints.py --base-url http://127.0.0.1:8000 --config endpoint-checks.json
```

### Option 2: Full Dual-Database Mode (Docker Compose)

```bash
cp .env.example .env
docker compose up --build -d

# Wait for seed container to finish, then inspect:
docker compose logs seed

# The app is rich-seeded automatically. To add poison-pill examples and
# Tenant B sample data explicitly, from the host run:
python -m scripts.populate_demo

# Point the EXACT SAME test suites at the live Docker stack:
# PowerShell:
$env:BASE_URL="http://127.0.0.1:8000"
pytest
```

### MongoDB vs TimescaleDB: what to inspect

- **MongoDB `iot_metadata`**: tenants, users, sessions, API keys, devices, and device attributes.
- **TimescaleDB `iot_telemetry`**: `telemetry_readings` (history), `telemetry_latest` (latest value per metric), `idempotency_keys`, and `quarantine_events`.

MongoDB does not store telemetry readings. The Docker app stores metadata in MongoDB and normalized time-series data in TimescaleDB/PostgreSQL.

Example MongoDB inspection:

```bash
docker exec -it iot-mongo mongosh iot_metadata --eval "db.tenants.find().pretty(); db.devices.find().pretty(); db.attributes.find().pretty()"
```

Example TimescaleDB inspection:

```bash
docker exec -it iot-timescaledb psql -U iot_user -d iot_telemetry -c "TABLE telemetry_readings;"
docker exec -it iot-timescaledb psql -U iot_user -d iot_telemetry -c "TABLE telemetry_latest;"
docker exec -it iot-timescaledb psql -U iot_user -d iot_telemetry -c "TABLE quarantine_events;"
```

## Seeded Local Entities

| Entity | ID / Key | Details |
| :--- | :--- | :--- |
| Tenant A | `tenant-a` | API key: `tb-key-tenant-a-local` (override via `.env`) |
| Tenant B | `tenant-b` | API key: `tb-key-tenant-b-local` (override via `.env`) |
| Temperature Sensor | `TEMP-001` | Owned by `tenant-a`, default unit `C`, token `tok-temp-001-local` |
| Power Meter | `PWR-1` | Owned by `tenant-a`, `bidirectional_allowed=False`, unit `V`, token `tok-pwr-1-local` |

## Documentation

Read [docs/STUDY_GUIDE.md](docs/STUDY_GUIDE.md) for:
- The complete **file-to-failure-mode map**
- How to trace every step of the ingestion pipeline
- **3 homework test variants** to practice writing SDET tests yourself
