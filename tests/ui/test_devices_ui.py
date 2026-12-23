"""Playwright POM tests for EcoTelemetry™ authentication gate and rich dashboard UI.

All assertions live HERE — DevicesPage and TelemetryPanel only perform
actions and return UI state.
"""

import pytest

from framework.fixtures.polling import wait_for
from framework.pages.devices_page import DevicesPage
from framework.pages.telemetry_panel import TelemetryPanel


@pytest.mark.ui
def test_unauthenticated_visit_redirects_to_login_and_rejects_bad_password(page, live_server_url):
    devices_page = DevicesPage(page, live_server_url).open()
    devices_page.wait_for_path("/login")
    assert "/login" in devices_page.get_current_url()

    devices_page.login("sarlaya", "wrong-pass")
    wait_for(
        lambda: devices_page.get_login_error() != "",
        timeout=5.0,
        description="invalid password alert",
    )
    assert "Invalid" in devices_page.get_login_error()


@pytest.mark.ui
def test_authenticated_admin_sees_all_sites_assets_telemetry_and_quarantine(
    page, live_server_url, settings
):
    devices_page = DevicesPage(page, live_server_url).open_login()
    devices_page.login(settings.admin_username, settings.admin_password)
    devices_page.wait_for_path("/")

    wait_for(
        lambda: settings.admin_display_name in devices_page.get_current_user_text(),
        timeout=5.0,
        description="operator profile loaded",
    )

    # Check Connected Assets across both sites (tenant-a + tenant-b)
    devices_page.go_to_view("assets")
    wait_for(
        lambda: len(devices_page.get_device_ids()) >= 7,
        timeout=5.0,
        description="all seeded assets to render",
    )
    all_ids = devices_page.get_device_ids()
    assert "PWR-1" in all_ids
    assert "TEMP-001" in all_ids
    assert "TB-INV-01" in all_ids

    # Open Live Telemetry for PWR-1
    devices_page.select_device("PWR-1")
    panel = TelemetryPanel(page)
    wait_for(
        lambda: panel.get_latest_value("voltage") is not None,
        timeout=5.0,
        description="PWR-1 voltage telemetry to render",
    )
    assert panel.get_selected_device_id() == "PWR-1"
    assert panel.get_latest_unit("voltage") == "V"
    assert panel.get_history_row_count() >= 10

    # Open Stream & Quarantine console and verify seeded poison pills appear
    devices_page.go_to_view("quarantine")
    wait_for(
        lambda: devices_page.get_quarantine_row_count() >= 5,
        timeout=5.0,
        description="seeded quarantine rows to render",
    )
    assert devices_page.get_consumer_status() == "RUNNING"

    # Sign out must revoke session and return to /login
    devices_page.logout()
    devices_page.wait_for_path("/login")
    devices_page.open()
    devices_page.wait_for_path("/login")
    assert "/login" in devices_page.get_current_url()
