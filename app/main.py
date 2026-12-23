"""FastAPI entry point for EcoTelemetry™ — an Industrial IoT Telemetry & SDET Platform.

Authentication model:
  - Unauthenticated browsers hitting `/` are redirected (HTTP 302) to `/login`.
  - The dashboard HTML is NEVER served without a valid `eco_session` HttpOnly cookie.
  - `POST /api/auth/login` validates username & password (PBKDF2-HMAC-SHA256) and
    stores an opaque random session token in MetadataStore (`sessions` collection
    in MongoDB when STORAGE_MODE=real).
  - ALL REST endpoints (`/api/devices/...`, `/api/quarantine`, `/api/admin/*`,
    `/admin/consumer/*`, `/admin/lag`) require authentication (`401` otherwise).
  - Tenant API keys remain strictly isolated to their own tenant (E2E-06: `404`).
  - Admin sessions (e.g. `sarlaya`) can inspect all sites, assets, telemetry,
    quarantine, and consumer controls once signed in.
  - `POST /api/v1/{device_token}/telemetry` authenticates via the device token
    in the URL path (matching ThingsBoard's device ingestion flow).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from adapters.base import MetadataStore, TelemetryStore
from adapters.memory import InMemoryMetadataStore, InMemoryTelemetryStore
from app.auth import (
    AuthContext,
    AuthError,
    SESSION_COOKIE_NAME,
    authenticate_user,
    create_user_session,
    ensure_default_admin,
    resolve_auth_context,
    resolve_session_token,
)
from app.config import Settings, get_settings
from app.ingestion import IngestionService
from scripts.seed import seed_metadata, seed_rich_demo_data

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
LOGIN_TEMPLATE_PATH = TEMPLATES_DIR / "login.html"
DASHBOARD_TEMPLATE_PATH = TEMPLATES_DIR / "index.html"


def build_stores(settings: Settings) -> tuple[MetadataStore, TelemetryStore]:
    """Instantiate storage adapters based on STORAGE_MODE."""
    if settings.storage_mode == "real":
        from adapters.mongo import MongoMetadataStore
        from adapters.timescale import TimescaleTelemetryStore

        metadata: MetadataStore = MongoMetadataStore(settings.mongo_uri, settings.mongo_db_name)
        telemetry: TelemetryStore = TimescaleTelemetryStore(settings.timescale_dsn)
        return metadata, telemetry

    return InMemoryMetadataStore(), InMemoryTelemetryStore()


def create_app(
    settings: Settings | None = None,
    metadata: MetadataStore | None = None,
    telemetry: TelemetryStore | None = None,
    auto_seed: bool = True,
    seed_demo_data: bool | None = None,
) -> FastAPI:
    """App factory so tests can spin up isolated apps with zero shared state."""
    cfg = settings or get_settings()
    if metadata is None or telemetry is None:
        metadata, telemetry = build_stores(cfg)

    ingestion = IngestionService(
        metadata=metadata,
        telemetry=telemetry,
        drain_delay_ms=cfg.consumer_drain_delay_ms,
    )

    use_demo_seed = cfg.seed_demo_data if seed_demo_data is None else seed_demo_data

    # Always make sure default operator account exists so login works in every mode.
    if auto_seed:
        if cfg.storage_mode == "memory":
            ensure_default_admin(metadata, cfg)
            if use_demo_seed:
                seed_rich_demo_data(metadata, ingestion, cfg)
            else:
                seed_metadata(metadata, cfg)
        else:
            ensure_default_admin(metadata, cfg)
            if use_demo_seed:
                seed_rich_demo_data(
                    metadata,
                    ingestion,
                    cfg,
                    include_quarantine=False,
                )

    app = FastAPI(
        title="EcoTelemetry™ — Industrial IoT Telemetry Platform",
        description="ThingsBoard & Schneider-Electric-inspired IoT platform & SDET practice lab.",
        version="2.0.0",
    )

    # Expose internals on app.state for fixtures and easy inspection.
    app.state.settings = cfg
    app.state.metadata = metadata
    app.state.telemetry = telemetry
    app.state.ingestion = ingestion

    # -----------------------------------------------------------------------
    # Auth dependencies
    # -----------------------------------------------------------------------

    def require_auth(
        x_authorization: str | None = Header(default=None, alias="X-Authorization"),
        eco_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    ) -> AuthContext:
        try:
            return resolve_auth_context(
                x_authorization=x_authorization,
                cookie_token=eco_session,
                metadata=metadata,
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    def require_admin(ctx: AuthContext = Depends(require_auth)) -> AuthContext:
        if not ctx.is_admin:
            raise HTTPException(status_code=403, detail="Admin session required.")
        return ctx

    def _get_accessible_device_or_404(device_id: str, ctx: AuthContext) -> dict[str, Any]:
        """Strict cross-tenant isolation helper (E2E-06).

        - Non-admin callers (tenant API keys): return 404 when a device belongs
          to another tenant so attackers cannot enumerate device IDs.
        - Authenticated admin sessions (`sarlaya`): may access any site's device.
        """
        device = metadata.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail=f"Device {device_id!r} not found.")
        if not ctx.is_admin and device.get("tenant_id") != ctx.tenant_id:
            raise HTTPException(status_code=404, detail=f"Device {device_id!r} not found.")
        return device

    # -----------------------------------------------------------------------
    # Public Health & Server-Protected HTML Pages
    # -----------------------------------------------------------------------

    @app.get("/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"status": "ok", "storage_mode": cfg.storage_mode}

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_page(
        eco_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    ) -> Response:
        if resolve_session_token(eco_session, metadata) is not None:
            return RedirectResponse(url="/", status_code=302)
        return HTMLResponse(content=LOGIN_TEMPLATE_PATH.read_text(encoding="utf-8"))

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard_page(
        eco_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    ) -> Response:
        # Strict server-side gate: never send dashboard HTML unless logged in.
        if resolve_session_token(eco_session, metadata) is None:
            return RedirectResponse(url="/login", status_code=302)
        return HTMLResponse(content=DASHBOARD_TEMPLATE_PATH.read_text(encoding="utf-8"))

    # -----------------------------------------------------------------------
    # Authentication Endpoints
    # -----------------------------------------------------------------------

    @app.post("/api/auth/login", tags=["auth"])
    def login(body: dict[str, Any], response: Response) -> dict[str, Any]:
        """Authenticate with username & password and issue an opaque server session."""
        username = str(body.get("username", ""))
        password = str(body.get("password", ""))
        try:
            user = authenticate_user(username, password, metadata)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        session = create_user_session(user, metadata, ttl_hours=cfg.session_ttl_hours)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session["session_token"],
            httponly=True,
            samesite="lax",
            path="/",
            max_age=cfg.session_ttl_hours * 3600,
        )
        return {
            "username": session["username"],
            "display_name": session["display_name"],
            "email": session["email"],
            "tenant_id": session["tenant_id"],
            "role": session["role"],
            "access_token": session["session_token"],
            "expires_at": session["expires_at"],
        }

    @app.post("/api/auth/logout", tags=["auth"])
    def logout(
        response: Response,
        x_authorization: str | None = Header(default=None, alias="X-Authorization"),
        eco_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    ) -> dict[str, Any]:
        if eco_session:
            metadata.delete_session(eco_session)
        if x_authorization:
            raw = x_authorization.strip()
            if raw.lower().startswith("bearer "):
                raw = raw[7:].strip()
            if raw:
                metadata.delete_session(raw)
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return {"logged_out": True}

    @app.get("/api/auth/me", tags=["auth"])
    def get_current_user(ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
        return {
            "kind": ctx.kind,
            "username": ctx.username,
            "display_name": ctx.display_name,
            "email": ctx.email,
            "tenant_id": ctx.tenant_id,
            "role": ctx.role,
            "expires_at": ctx.expires_at,
        }

    # -----------------------------------------------------------------------
    # Device Telemetry Ingestion (NO user session or platform API key needed)
    # -----------------------------------------------------------------------

    @app.post("/api/v1/{device_token}/telemetry", tags=["ingestion"])
    async def ingest_telemetry(
        device_token: str,
        request: Request,
        x_correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
    ) -> JSONResponse:
        """Accept raw JSON bytes (single object or batch array) from a device."""
        raw_body = await request.body()
        status_code, body = ingestion.submit_raw(
            device_token=device_token,
            raw_body=raw_body,
            header_correlation_id=x_correlation_id,
        )
        return JSONResponse(status_code=status_code, content=body)

    # -----------------------------------------------------------------------
    # Admin Cross-Site Console API (requires authenticated admin session)
    # -----------------------------------------------------------------------

    @app.get("/api/admin/sites", tags=["admin"])
    def list_sites(_ctx: AuthContext = Depends(require_admin)) -> list[dict[str, Any]]:
        tenants = metadata.list_tenants()
        all_devices = metadata.list_all_devices()
        counts: dict[str, int] = {}
        for dev in all_devices:
            tid = dev["tenant_id"]
            counts[tid] = counts.get(tid, 0) + 1
        out: list[dict[str, Any]] = []
        for t in tenants:
            entry = dict(t)
            entry["device_count"] = counts.get(t["tenant_id"], 0)
            out.append(entry)
        return out

    @app.get("/api/admin/overview", tags=["admin"])
    def admin_overview(
        tenant_id: str | None = Query(default=None),
        _ctx: AuthContext = Depends(require_admin),
    ) -> dict[str, Any]:
        """Single summary payload powering the EcoTelemetry™ executive overview."""
        tenants = metadata.list_tenants()
        all_devices = metadata.list_all_devices()
        devices = (
            [d for d in all_devices if d["tenant_id"] == tenant_id]
            if tenant_id and tenant_id != "all"
            else all_devices
        )

        enriched_devices: list[dict[str, Any]] = []
        voltages: list[float] = []
        total_power_kw = 0.0
        temps: list[float] = []

        for dev in devices:
            latest = telemetry.get_latest(dev["tenant_id"], dev["device_id"])
            if "voltage" in latest and latest["voltage"]["value"] > 0:
                voltages.append(float(latest["voltage"]["value"]))
            if "power" in latest:
                val = float(latest["power"]["value"])
                unit = latest["power"]["unit"]
                total_power_kw += val / 1000.0 if unit == "W" else val
            if "temperature" in latest:
                temps.append(float(latest["temperature"]["value"]))
            item = dict(dev)
            item["latest"] = latest
            item["attributes"] = metadata.get_attributes(dev["tenant_id"], dev["device_id"])
            enriched_devices.append(item)

        effective_q_tenant = tenant_id if tenant_id and tenant_id != "all" else None
        quarantine_items = telemetry.get_quarantine(tenant_id=effective_q_tenant, limit=50)
        lag = ingestion.get_lag()

        # Build site cards with per-site counts
        sites_summary = []
        for t in tenants:
            site_devs = [d for d in all_devices if d["tenant_id"] == t["tenant_id"]]
            site_q = [q for q in telemetry.get_quarantine(tenant_id=t["tenant_id"], limit=200)]
            sites_summary.append(
                {
                    **t,
                    "device_count": len(site_devs),
                    "quarantine_count": len(site_q),
                }
            )

        return {
            "kpis": {
                "device_count": len(devices),
                "site_count": len(tenants),
                "avg_voltage_v": round(sum(voltages) / len(voltages), 1) if voltages else 0.0,
                "total_power_kw": round(total_power_kw, 2),
                "avg_temperature_c": round(sum(temps) / len(temps), 1) if temps else 0.0,
                "quarantine_count": len(quarantine_items),
                "lag": lag["lag"],
            },
            "lag": lag,
            "sites": sites_summary,
            "devices": enriched_devices,
            "recent_quarantine": quarantine_items[:6],
        }

    # -----------------------------------------------------------------------
    # Device & Telemetry REST API (strict auth + E2E-06 tenant isolation)
    # -----------------------------------------------------------------------

    @app.get("/api/devices", tags=["devices"])
    def list_devices(
        tenant_id: str | None = Query(default=None),
        all_sites: bool = Query(default=False, alias="all"),
        ctx: AuthContext = Depends(require_auth),
    ) -> list[dict[str, Any]]:
        """List devices scoped to caller's tenant (admin sessions may query all sites)."""
        if ctx.is_admin:
            if all_sites:
                return metadata.list_all_devices()
            target_tenant = tenant_id or ctx.tenant_id
            return metadata.list_devices(target_tenant)
        # Non-admin API keys cannot override tenant_id via query parameters (E2E-06).
        return metadata.list_devices(ctx.tenant_id)

    @app.post("/api/devices", status_code=201, tags=["devices"])
    def create_device(
        body: dict[str, Any],
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        """Register a device scoped to the authenticated tenant (or chosen tenant for admin)."""
        device_id = str(body.get("device_id", "")).strip()
        access_token = str(body.get("access_token", "")).strip()
        if not device_id or not access_token:
            raise HTTPException(
                status_code=400,
                detail="Both 'device_id' and 'access_token' are required.",
            )

        target_tenant = (
            str(body.get("tenant_id", ctx.tenant_id)).strip()
            if ctx.is_admin
            else ctx.tenant_id
        )
        if metadata.get_tenant(target_tenant) is None:
            raise HTTPException(status_code=400, detail=f"Unknown tenant_id {target_tenant!r}.")

        existing = metadata.get_device(device_id)
        if existing and existing["tenant_id"] != target_tenant:
            raise HTTPException(status_code=409, detail="Device ID already exists.")

        device = {
            "device_id": device_id,
            "tenant_id": target_tenant,
            "name": str(body.get("name", device_id)).strip() or device_id,
            "profile": str(body.get("profile", "generic-sensor")).strip(),
            "zone": str(body.get("zone", "Unassigned")).strip(),
            "bidirectional_allowed": bool(body.get("bidirectional_allowed", False)),
            "default_unit": str(body.get("default_unit", "V")).strip(),
            "access_token": access_token,
        }
        return metadata.upsert_device(device)

    @app.get("/api/devices/{device_id}", tags=["devices"])
    def get_device(
        device_id: str,
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        return _get_accessible_device_or_404(device_id, ctx)

    @app.delete("/api/devices/{device_id}", tags=["devices"])
    def delete_device(
        device_id: str,
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        device = _get_accessible_device_or_404(device_id, ctx)
        owner = device["tenant_id"]
        deleted = metadata.delete_device(owner, device_id)
        telemetry.delete_device_data(owner, device_id)
        return {"deleted": deleted, "device_id": device_id}

    @app.get("/api/devices/{device_id}/attributes", tags=["devices"])
    def get_device_attributes(
        device_id: str,
        scope: str | None = Query(default=None),
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        device = _get_accessible_device_or_404(device_id, ctx)
        return metadata.get_attributes(device["tenant_id"], device_id, scope=scope)

    @app.post("/api/devices/{device_id}/attributes/{scope}", tags=["devices"])
    def set_device_attributes(
        device_id: str,
        scope: str,
        body: dict[str, Any],
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        device = _get_accessible_device_or_404(device_id, ctx)
        if scope not in ("shared", "client"):
            raise HTTPException(status_code=400, detail="scope must be 'shared' or 'client'.")
        return metadata.set_attributes(device["tenant_id"], device_id, scope, body)

    @app.get("/api/devices/{device_id}/telemetry/latest", tags=["telemetry"])
    def get_latest_telemetry(
        device_id: str,
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        device = _get_accessible_device_or_404(device_id, ctx)
        latest = telemetry.get_latest(device["tenant_id"], device_id)
        return {"device_id": device_id, "tenant_id": device["tenant_id"], "latest": latest}

    @app.get("/api/devices/{device_id}/telemetry/history", tags=["telemetry"])
    def get_telemetry_history(
        device_id: str,
        metric: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        device = _get_accessible_device_or_404(device_id, ctx)
        readings = telemetry.get_history(device["tenant_id"], device_id, metric=metric, limit=limit)
        return {"device_id": device_id, "tenant_id": device["tenant_id"], "readings": readings}

    # -----------------------------------------------------------------------
    # Quarantine & Consumer Lag Endpoints (strictly require auth!)
    # -----------------------------------------------------------------------

    @app.get("/api/quarantine", tags=["quarantine"])
    def list_quarantine(
        limit: int = Query(default=100, ge=1, le=1000),
        tenant_id: str | None = Query(default=None),
        ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        """Inspect quarantined poison pills and conflicts (authenticated only).

        - Non-admin callers are strictly scoped to their own tenant_id.
        - Admin sessions (`sarlaya`) see all entries (or filter via `?tenant_id=`).
        """
        effective_tenant = (
            (tenant_id if tenant_id and tenant_id != "all" else None)
            if ctx.is_admin
            else ctx.tenant_id
        )
        entries = telemetry.get_quarantine(tenant_id=effective_tenant, limit=limit)
        return {"count": len(entries), "items": entries}

    @app.post("/admin/consumer/pause", tags=["admin"])
    def pause_consumer(_ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
        return ingestion.pause()

    @app.post("/admin/consumer/resume", tags=["admin"])
    def resume_consumer(
        drain_delay_ms: int | None = Query(default=None, ge=0, le=5000),
        _ctx: AuthContext = Depends(require_auth),
    ) -> dict[str, Any]:
        return ingestion.resume(drain_delay_ms=drain_delay_ms)

    @app.get("/admin/lag", tags=["admin"])
    def consumer_lag(_ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
        return ingestion.get_lag()

    return app


# Module-level app instance used by `uvicorn app.main:app`.
app = create_app()
