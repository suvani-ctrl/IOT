"""Authentication, PBKDF2 password hashing, and server-side session management.

Three clear, intentional auth flows:
  1. Operator Login (`POST /api/auth/login`):
     Verifies username + password against the `users` store (MongoDB or memory)
     using PBKDF2-HMAC-SHA256. Issues a random opaque session token saved in
     the `sessions` store (MongoDB or memory) and set as an `HttpOnly` cookie
     (`eco_session`). Admin sessions (like `sarlaya`) can view all sites once
     authenticated. Logout (`POST /api/auth/logout`) revokes the session token.
  2. Platform REST API (`/api/devices/...`, `/api/quarantine`, `/admin/*`):
     Accepts either a valid `eco_session` cookie OR `X-Authorization` header
     (supporting raw API key, `Bearer <api_key>`, or `Bearer <session_token>`).
     - Tenant API keys are strictly isolated to their own `tenant_id` (E2E-06).
     - Admin sessions can access cross-site admin overview & controls.
  3. Device Telemetry (`POST /api/v1/{device_token}/telemetry`):
     Authenticates using the device's `access_token` in the URL path, matching
     ThingsBoard's ingestion design. No user session or platform API key needed.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from adapters.base import MetadataStore
from app.config import Settings

SESSION_COOKIE_NAME = "eco_session"


class AuthError(Exception):
    """Raised when credentials or sessions are missing, invalid, or expired."""


class ForbiddenError(Exception):
    """Raised when an authenticated caller lacks permission for an admin action."""


@dataclass(frozen=True)
class AuthContext:
    """Resolved caller identity attached to every protected request."""

    kind: str  # "session" or "api_key"
    tenant_id: str
    role: str  # "admin" or "tenant"
    username: str | None = None
    display_name: str | None = None
    email: str | None = None
    session_token: str | None = None
    expires_at: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt_bytes = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 100_000)
    return f"{salt_bytes.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a password against `salt$digest`."""
    try:
        salt_hex, digest_hex = stored_hash.split("$", 1)
        salt_bytes = bytes.fromhex(salt_hex)
        expected = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 100_000)
        return hmac.compare_digest(expected.hex(), digest_hex)
    except Exception:
        return False


def ensure_default_admin(metadata: MetadataStore, settings: Settings) -> dict[str, Any]:
    """Ensure the configured operator account (default: sarlaya) exists in MetadataStore."""
    username = settings.admin_username.strip()
    existing = metadata.get_user(username)
    if existing is not None:
        return existing
    return metadata.upsert_user(
        {
            "username": username,
            "display_name": settings.admin_display_name,
            "email": settings.admin_email,
            "password_hash": hash_password(settings.admin_password),
            "tenant_id": "tenant-a",
            "role": "admin",
            "active": True,
        }
    )


def authenticate_user(
    username: str,
    password: str,
    metadata: MetadataStore,
) -> dict[str, Any]:
    """Verify username & password against MetadataStore; raise AuthError on failure."""
    clean_username = username.strip()
    if not clean_username or not password:
        raise AuthError("Username and password are required.")
    user = metadata.get_user(clean_username)
    if not user or user.get("active", True) is False:
        raise AuthError("Invalid username or password.")
    if not verify_password(password, user["password_hash"]):
        raise AuthError("Invalid username or password.")
    return user


def create_user_session(
    user: dict[str, Any],
    metadata: MetadataStore,
    ttl_hours: int = 12,
) -> dict[str, Any]:
    """Create and persist a random opaque session token with UTC expiration."""
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=max(1, ttl_hours))
    session = {
        "session_token": secrets.token_urlsafe(32),
        "username": user["username"],
        "display_name": user.get("display_name", user["username"]),
        "email": user.get("email", ""),
        "tenant_id": user["tenant_id"],
        "role": user.get("role", "tenant"),
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
    }
    return metadata.create_session(session)


def _is_session_expired(session: dict[str, Any]) -> bool:
    expires_raw = session.get("expires_at")
    if not expires_raw:
        return True
    try:
        expires = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= expires
    except ValueError:
        return True


def extract_auth_token(x_authorization: str | None) -> str:
    """Strip an optional 'Bearer ' prefix from X-Authorization."""
    if not x_authorization or not x_authorization.strip():
        raise AuthError("Missing X-Authorization header.")

    raw = x_authorization.strip()
    if raw.lower().startswith("bearer "):
        token = raw[7:].strip()
        if not token:
            raise AuthError("Empty Bearer token in X-Authorization header.")
        return token
    return raw


def _session_to_context(session: dict[str, Any]) -> AuthContext:
    return AuthContext(
        kind="session",
        tenant_id=session["tenant_id"],
        role=session.get("role", "tenant"),
        username=session.get("username"),
        display_name=session.get("display_name"),
        email=session.get("email"),
        session_token=session.get("session_token"),
        expires_at=session.get("expires_at"),
    )


def resolve_session_token(
    session_token: str | None,
    metadata: MetadataStore,
) -> AuthContext | None:
    """Return AuthContext if cookie/token corresponds to an active, unexpired session."""
    if not session_token or not session_token.strip():
        return None
    session = metadata.get_session(session_token.strip())
    if not session:
        return None
    if _is_session_expired(session):
        metadata.delete_session(session_token.strip())
        return None
    return _session_to_context(session)


def resolve_auth_context(
    *,
    x_authorization: str | None,
    cookie_token: str | None,
    metadata: MetadataStore,
) -> AuthContext:
    """Authenticate a caller via X-Authorization header OR HttpOnly session cookie."""
    if x_authorization is not None and x_authorization.strip():
        token = extract_auth_token(x_authorization)
        # 1. Check if token is a server-side session token first.
        session_ctx = resolve_session_token(token, metadata)
        if session_ctx is not None:
            return session_ctx
        # 2. Otherwise check if it is a tenant API key.
        tenant_id = metadata.get_tenant_by_credential(token)
        if tenant_id:
            return AuthContext(kind="api_key", tenant_id=tenant_id, role="tenant")
        raise AuthError("Invalid or expired X-Authorization credential.")

    # 3. Fallback to HttpOnly session cookie (used by authenticated browser UI).
    cookie_ctx = resolve_session_token(cookie_token, metadata)
    if cookie_ctx is not None:
        return cookie_ctx

    raise AuthError("Authentication required. Please sign in or provide X-Authorization.")


def resolve_tenant_id(
    x_authorization: str | None,
    metadata: MetadataStore,
) -> str:
    """Backward-compatible helper returning only tenant_id for an X-Authorization header."""
    ctx = resolve_auth_context(
        x_authorization=x_authorization,
        cookie_token=None,
        metadata=metadata,
    )
    return ctx.tenant_id
