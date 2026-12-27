from fastapi.testclient import TestClient
import pytest

from app.auth import hash_password
from app.config import Settings
from app.main import create_app
from framework.data.factories import build_telemetry


pytestmark = pytest.mark.api


@pytest.fixture
def client() -> TestClient:
    app = create_app(
        settings=Settings(
            storage_mode="memory",
            admin_username="admin",
            admin_password="admin-password",
            seed_tenant_a_api_key="tenant-a-seeded-key",
        ),
        seed_demo_data=False,
    )
    return TestClient(app)


@pytest.fixture
def tenant_a_key(client: TestClient) -> str:
    return client.app.state.settings.seed_tenant_a_api_key


def _login_as_admin(client: TestClient) -> dict[str, str]:
    settings = client.app.state.settings
    response = client.post(
        "/api/auth/login",
        json={
            "username": settings.admin_username,
            "password": settings.admin_password,
        },
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    "path",
    ["/api/auth/me", "/api/devices", "/api/admin/sites"],
)
def test_unauthenticated_users_cannot_access_protected_endpoints(
    client: TestClient,
    path: str,
) -> None:
    response = client.get(path)

    assert response.status_code == 401


def test_unauthenticated_dashboard_redirects_to_login(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "/login"


def test_admin_login_accepts_configured_credentials(client: TestClient) -> None:
    session = _login_as_admin(client)

    assert session["username"] == client.app.state.settings.admin_username
    assert session["role"] == "admin"
    assert session["access_token"]
    assert session["access_token"] != client.app.state.settings.seed_tenant_a_api_key
    assert client.cookies.get("eco_session") == session["access_token"]


@pytest.mark.parametrize(
    ("username", "password"),
    [("unknown-user", "admin-password"), ("admin", "incorrect-password")],
)
def test_login_rejects_invalid_credentials(
    client: TestClient,
    username: str,
    password: str,
) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )

    assert response.status_code == 401


def test_admin_can_access_dashboard_after_login(client: TestClient) -> None:
    _login_as_admin(client)

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200


def test_device_can_submit_telemetry_without_user_login(client: TestClient) -> None:
    settings = client.app.state.settings
    response = client.post(
        f"/api/v1/{settings.seed_temp_001_token}/telemetry",
        json=build_telemetry(metric="temperature", value=21.5, unit="C"),
    )

    assert response.status_code == 200
    assert response.json()["accepted"] == 1


def test_admin_session_authorizes_protected_endpoints(client: TestClient) -> None:
    session = _login_as_admin(client)
    headers = {"X-Authorization": f"Bearer {session['access_token']}"}

    me_response = client.get("/api/auth/me", headers=headers)
    overview_response = client.get("/api/admin/overview", headers=headers)
    sites_response = client.get("/api/admin/sites", headers=headers)

    assert me_response.status_code == 200
    assert overview_response.status_code == 200
    assert sites_response.status_code == 200


def test_logout_revokes_admin_session(client: TestClient) -> None:
    session = _login_as_admin(client)
    headers = {"X-Authorization": f"Bearer {session['access_token']}"}

    logout_response = client.post("/api/auth/logout", headers=headers)
    assert logout_response.status_code == 200

    me_response = client.get("/api/auth/me", headers=headers)
    overview_response = client.get("/api/admin/overview", headers=headers)

    assert me_response.status_code == 401
    assert overview_response.status_code == 401


def test_tenant_role_cannot_access_admin_endpoint(client: TestClient) -> None:
    client.app.state.metadata.upsert_user(
        {
            "username": "tenant-user",
            "password_hash": hash_password("tenant-password"),
            "tenant_id": "tenant-a",
            "role": "tenant",
            "active": True,
        }
    )
    login = client.post(
        "/api/auth/login",
        json={"username": "tenant-user", "password": "tenant-password"},
    )
    assert login.status_code == 200

    response = client.get("/api/admin/sites")

    assert response.status_code == 403


def test_tenant_api_key_cannot_access_admin_routes(
    client: TestClient,
    tenant_a_key: str,
) -> None:
    headers = {"X-Authorization": tenant_a_key}

    overview_response = client.get("/api/admin/overview", headers=headers)
    sites_response = client.get("/api/admin/sites", headers=headers)

    assert overview_response.status_code == 403
    assert sites_response.status_code == 403
