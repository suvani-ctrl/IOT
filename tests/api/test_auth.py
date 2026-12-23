"""API authentication, session lifecycle, and RBAC tests."""

import pytest

from framework.data.factories import build_telemetry


@pytest.mark.api
def test_dashboard_redirects_unauthenticated_visitors_to_login(platform_client):
    resp = platform_client._http.get(
        platform_client._url("/"),
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/login"


@pytest.mark.api
def test_protected_endpoints_reject_unauthenticated_requests(platform_client):
    assert platform_client.list_devices(api_key=None).status_code == 401
    assert platform_client.get_quarantine(api_key=None).status_code == 401
    assert platform_client.get_lag(api_key=None).status_code == 401
    assert platform_client.pause_consumer(api_key=None).status_code == 401
    assert platform_client.admin_overview(api_key=None).status_code == 401
    assert platform_client.admin_sites(api_key=None).status_code == 401
    assert platform_client.me(api_key=None).status_code == 401


@pytest.mark.api
def test_invalid_login_and_invalid_key_return_401(platform_client, settings):
    bad_pw = platform_client.login(settings.admin_username, "wrong-password")
    assert bad_pw.status_code == 401
    assert platform_client.get_device("TEMP-001", api_key="not-a-real-key").status_code == 401


@pytest.mark.api
def test_admin_login_session_lifecycle_and_revocation(platform_client, settings):
    login_resp = platform_client.login(settings.admin_username, settings.admin_password)
    assert login_resp.status_code == 200
    body = login_resp.json()
    token = body["access_token"]
    assert body["username"] == settings.admin_username
    assert body["role"] == "admin"
    assert token != settings.seed_tenant_a_api_key

    assert platform_client.me(api_key=token).status_code == 200
    assert platform_client.admin_overview(api_key=token).status_code == 200
    assert platform_client.admin_sites(api_key=token).status_code == 200

    logout_resp = platform_client.logout(api_key=token)
    assert logout_resp.status_code == 200
    assert platform_client.me(api_key=token).status_code == 401
    assert platform_client.admin_overview(api_key=token).status_code == 401


@pytest.mark.api
def test_tenant_api_key_cannot_access_admin_cross_site_routes(platform_client, tenant_a_key):
    assert platform_client.admin_overview(api_key=tenant_a_key).status_code == 403
    assert platform_client.admin_sites(api_key=tenant_a_key).status_code == 403


@pytest.mark.api
def test_bearer_prefix_is_accepted_on_x_authorization(platform_client, tenant_a_key):
    resp = platform_client.get_device("TEMP-001", api_key=tenant_a_key, use_bearer=True)
    assert resp.status_code == 200
    assert resp.json()["device_id"] == "TEMP-001"


@pytest.mark.api
def test_device_ingestion_needs_no_platform_api_key(telemetry_client, settings):
    payload = build_telemetry(metric="temperature", value=22.5, unit="C")
    resp = telemetry_client.send_json(settings.seed_temp_001_token, payload)
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 1
