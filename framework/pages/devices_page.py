"""Page Object Model for EcoTelemetry™ login, navigation, assets, and admin console.

SDET Rule: Page Objects expose **actions** and **getters** ONLY — no `assert`
statements belong here. Assertions live strictly inside `tests/ui/`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page


class DevicesPage:
    """UI wrapper for sign-in, sidebar navigation, Connected Assets, and lag controls."""

    def __init__(self, page: Page, base_url: str) -> None:
        self.page = page
        self.base_url = base_url.rstrip("/")

        # Auth locators
        self._username_input = page.locator('[data-testid="login-username"]')
        self._password_input = page.locator('[data-testid="login-password"]')
        self._login_btn = page.locator('[data-testid="login-btn"]')
        self._login_error = page.locator('[data-testid="login-error"]')
        self._logout_btn = page.locator('[data-testid="logout-btn"]')
        self._login_status = page.locator('[data-testid="login-status"]')

        # Workspace locators
        self._site_selector = page.locator('[data-testid="site-selector"]')
        self._device_count = page.locator('[data-testid="device-count"]')
        self._device_rows = page.locator('[data-testid="devices-table"] tbody tr[data-testid^="device-row-"]')
        self._error_banner = page.locator('[data-testid="error-banner"]')
        self._consumer_badge = page.locator('[data-testid="consumer-status-badge"]')
        self._lag_value = page.locator('[data-testid="lag-value"]')
        self._pause_btn = page.locator('[data-testid="pause-consumer-btn"]')
        self._resume_btn = page.locator('[data-testid="resume-consumer-btn"]')
        self._refresh_admin_btn = page.locator('[data-testid="refresh-admin-btn"]')
        self._quarantine_rows = page.locator('[data-testid="quarantine-table"] tbody tr[data-testid^="quarantine-row-"]')

    def open(self) -> DevicesPage:
        """Navigate to `/` (redirects to `/login` if unauthenticated)."""
        self.page.goto(self.base_url)
        return self

    def open_login(self) -> DevicesPage:
        self.page.goto(f"{self.base_url}/login")
        self._login_btn.wait_for(state="visible")
        return self

    def login(self, username: str, password: str) -> DevicesPage:
        self._username_input.fill(username)
        self._password_input.fill(password)
        self._login_btn.click()
        return self

    def logout(self) -> DevicesPage:
        self._logout_btn.click()
        return self

    def go_to_view(self, view_name: str) -> DevicesPage:
        """Switch sidebar tab ('overview', 'assets', 'telemetry', 'quarantine', 'access')."""
        self.page.locator(f'.nav-item[data-view="{view_name}"]').click()
        return self

    def select_site(self, tenant_id: str) -> DevicesPage:
        self._site_selector.select_option(tenant_id)
        return self

    def select_device(self, device_id: str) -> None:
        self.page.locator(f'[data-testid="select-device-{device_id}"]').click()

    def pause_consumer(self) -> None:
        self._pause_btn.click()

    def resume_consumer(self) -> None:
        self._resume_btn.click()

    def refresh_admin_status(self) -> None:
        self._refresh_admin_btn.click()

    # -----------------------------------------------------------------------
    # Pure getters (no assertions!)
    # -----------------------------------------------------------------------

    def wait_for_path(self, expected_path: str, *, timeout_ms: int = 5000) -> DevicesPage:
        """Use Playwright's event-loop-aware URL waiter (sync Playwright requires it)."""
        target = f"{self.base_url}{expected_path}" if expected_path.startswith("/") else expected_path
        self.page.wait_for_url(target, timeout=timeout_ms)
        return self

    def get_current_url(self) -> str:
        return self.page.url

    def get_login_error(self) -> str:
        if not self._login_error.is_visible():
            return ""
        return self._login_error.inner_text().strip()

    def get_current_user_text(self) -> str:
        return self._login_status.inner_text().strip()

    def get_device_ids(self) -> list[str]:
        count = self._device_rows.count()
        ids: list[str] = []
        for idx in range(count):
            row = self._device_rows.nth(idx)
            text = row.locator("td").first.inner_text().strip()
            if text:
                ids.append(text)
        return ids

    def get_device_count_text(self) -> str:
        return self._device_count.inner_text().strip()

    def get_quarantine_row_count(self) -> int:
        return self._quarantine_rows.count()

    def get_error_text(self) -> str:
        if not self._error_banner.is_visible():
            return ""
        return self._error_banner.inner_text().strip()

    def get_consumer_status(self) -> str:
        return self._consumer_badge.inner_text().strip()

    def get_lag_value(self) -> int:
        return int(self._lag_value.inner_text().strip())
