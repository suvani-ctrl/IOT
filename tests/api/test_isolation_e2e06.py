"""E2E-06: Strict cross-tenant isolation tests.

Tenant B must NEVER read, inspect telemetry for, or delete Tenant A's devices
(and vice versa). Returning 404 prevents tenant enumeration leaks.
"""

import pytest

from framework.data.factories import build_telemetry


@pytest.mark.api
def test_tenant_b_cannot_access_tenant_a_device_metadata(
    platform_client, tenant_b_key
):
    resp = platform_client.get_device("TEMP-001", tenant_b_key)
    assert resp.status_code == 404


@pytest.mark.api
def test_tenant_b_cannot_read_tenant_a_latest_telemetry(
    platform_client, telemetry_client, tenant_b_key, temp_device
):
    # Populate telemetry for tenant-a's device.
    ingest = telemetry_client.send_json(
        temp_device["access_token"],
        build_telemetry(metric="voltage", value=230.0, unit="V"),
    )
    assert ingest.status_code == 200

    # Tenant B tries to read tenant-a's latest telemetry -> must return 404.
    resp = platform_client.get_latest(temp_device["device_id"], tenant_b_key)
    assert resp.status_code == 404


@pytest.mark.api
def test_tenant_list_devices_is_strictly_scoped(
    platform_client, tenant_a_key, tenant_b_key, tenant_b_device
):
    a_ids = [d["device_id"] for d in platform_client.list_devices(tenant_a_key).json()]
    b_ids = [d["device_id"] for d in platform_client.list_devices(tenant_b_key).json()]

    assert "TEMP-001" in a_ids
    assert tenant_b_device["device_id"] not in a_ids
    assert tenant_b_device["device_id"] in b_ids
    assert "TEMP-001" not in b_ids
