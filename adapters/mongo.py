"""MongoDB adapter for metadata (tenants, API keys/JWTs, devices, attributes).
a
Collections used:
  - tenants:    {tenant_id, name, ...}
  - api_keys:   {token, tenant_id, kind ('api_key'|'jwt'), active}
  - devices:    {device_id, tenant_id, profile, bidirectional_allowed, default_unit, access_token}
  - attributes: {tenant_id, device_id, shared: {...}, client: {...}}
"""

from __future__ import annotations

from typing import Any

from adapters.base import MetadataStore


class MongoMetadataStore(MetadataStore):
    """Concrete MetadataStore backed by MongoDB via pymongo."""

    def __init__(self, mongo_uri: str, db_name: str) -> None:
        # Imported lazily so unit/memory runs do not require pymongo installed.
        from pymongo import MongoClient

        self._client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
        self._db = self._client[db_name]
        self._ensure_indexes()

    def _ensure_indexes(self) -> None:
        self._db.tenants.create_index("tenant_id", unique=True)
        self._db.users.create_index("username", unique=True)
        self._db.sessions.create_index("session_token", unique=True)
        self._db.api_keys.create_index("token", unique=True)
        self._db.devices.create_index("device_id", unique=True)
        self._db.devices.create_index("access_token", unique=True)
        self._db.devices.create_index("tenant_id")
        self._db.attributes.create_index(
            [("tenant_id", 1), ("device_id", 1)],
            unique=True,
        )

    @staticmethod
    def _strip_id(doc: dict[str, Any] | None) -> dict[str, Any] | None:
        if doc is None:
            return None
        clean = dict(doc)
        clean.pop("_id", None)
        return clean

    def upsert_tenant(self, tenant: dict[str, Any]) -> dict[str, Any]:
        self._db.tenants.update_one(
            {"tenant_id": tenant["tenant_id"]},
            {"$set": dict(tenant)},
            upsert=True,
        )
        return self._strip_id(self._db.tenants.find_one({"tenant_id": tenant["tenant_id"]})) or {}

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        return self._strip_id(self._db.tenants.find_one({"tenant_id": tenant_id}))

    def list_tenants(self) -> list[dict[str, Any]]:
        cursor = self._db.tenants.find({})
        return [self._strip_id(doc) for doc in cursor if doc is not None]

    def upsert_user(self, user: dict[str, Any]) -> dict[str, Any]:
        self._db.users.update_one(
            {"username": user["username"]},
            {"$set": dict(user)},
            upsert=True,
        )
        return self._strip_id(self._db.users.find_one({"username": user["username"]})) or {}

    def get_user(self, username: str) -> dict[str, Any] | None:
        return self._strip_id(self._db.users.find_one({"username": username}))

    def create_session(self, session: dict[str, Any]) -> dict[str, Any]:
        self._db.sessions.insert_one(dict(session))
        return self._strip_id(self._db.sessions.find_one({"session_token": session["session_token"]})) or {}

    def get_session(self, session_token: str) -> dict[str, Any] | None:
        return self._strip_id(self._db.sessions.find_one({"session_token": session_token}))

    def delete_session(self, session_token: str) -> bool:
        result = self._db.sessions.delete_one({"session_token": session_token})
        return result.deleted_count > 0

    def upsert_api_key(self, credential: dict[str, Any]) -> dict[str, Any]:
        self._db.api_keys.update_one(
            {"token": credential["token"]},
            {"$set": dict(credential)},
            upsert=True,
        )
        return self._strip_id(self._db.api_keys.find_one({"token": credential["token"]})) or {}

    def get_tenant_by_credential(self, token: str) -> str | None:
        cred = self._db.api_keys.find_one({"token": token})
        if not cred or cred.get("active", True) is False:
            return None
        return cred["tenant_id"]

    def upsert_device(self, device: dict[str, Any]) -> dict[str, Any]:
        self._db.devices.update_one(
            {"device_id": device["device_id"]},
            {"$set": dict(device)},
            upsert=True,
        )
        # Ensure an attributes document exists for this device.
        self._db.attributes.update_one(
            {"tenant_id": device["tenant_id"], "device_id": device["device_id"]},
            {"$setOnInsert": {"shared": {}, "client": {}}},
            upsert=True,
        )
        return self._strip_id(self._db.devices.find_one({"device_id": device["device_id"]})) or {}

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        return self._strip_id(self._db.devices.find_one({"device_id": device_id}))

    def get_device_by_token(self, access_token: str) -> dict[str, Any] | None:
        return self._strip_id(self._db.devices.find_one({"access_token": access_token}))

    def list_devices(self, tenant_id: str) -> list[dict[str, Any]]:
        cursor = self._db.devices.find({"tenant_id": tenant_id})
        return [self._strip_id(doc) for doc in cursor if doc is not None]

    def list_all_devices(self) -> list[dict[str, Any]]:
        cursor = self._db.devices.find({})
        return [self._strip_id(doc) for doc in cursor if doc is not None]

    def delete_device(self, tenant_id: str, device_id: str) -> bool:
        result = self._db.devices.delete_one({"tenant_id": tenant_id, "device_id": device_id})
        if result.deleted_count == 0:
            return False
        self._db.attributes.delete_one({"tenant_id": tenant_id, "device_id": device_id})
        return True

    def set_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str,
        attributes: dict[str, Any],
    ) -> dict[str, Any]:
        if scope not in ("shared", "client"):
            raise ValueError(f"Unsupported attribute scope: {scope!r}")
        updates = {f"{scope}.{k}": v for k, v in attributes.items()}
        self._db.attributes.update_one(
            {"tenant_id": tenant_id, "device_id": device_id},
            {"$set": updates, "$setOnInsert": {("client" if scope == "shared" else "shared"): {}}},
            upsert=True,
        )
        doc = self._db.attributes.find_one({"tenant_id": tenant_id, "device_id": device_id})
        return dict(doc.get(scope, {})) if doc else {}

    def get_attributes(
        self,
        tenant_id: str,
        device_id: str,
        scope: str | None = None,
    ) -> dict[str, Any]:
        doc = self._db.attributes.find_one({"tenant_id": tenant_id, "device_id": device_id})
        if not doc:
            return {} if scope else {"shared": {}, "client": {}}
        if scope is not None:
            return dict(doc.get(scope, {}))
        return {"shared": dict(doc.get("shared", {})), "client": dict(doc.get("client", {}))}
