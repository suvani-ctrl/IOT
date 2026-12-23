"""Page Object Model for the Telemetry Panel inside the local stub Web UI.

Contains actions and getters only — assertions live in the test files.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page


class TelemetryPanel:
    """UI wrapper for the selected device's latest & historical telemetry tables."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self._selected_device = page.locator('[data-testid="selected-device-id"]')
        self._refresh_btn = page.locator('[data-testid="refresh-telemetry-btn"]')
        self._latest_rows = page.locator('[data-testid="latest-telemetry-table"] tbody tr[data-testid^="latest-row-"]')
        self._history_rows = page.locator('[data-testid="history-telemetry-table"] tbody tr')

    def click_refresh(self) -> TelemetryPanel:
        self._refresh_btn.click()
        return self

    def get_selected_device_id(self) -> str:
        return self._selected_device.inner_text().strip()

    def get_latest_value(self, metric: str) -> str | None:
        cell = self.page.locator(f'[data-testid="latest-value-{metric}"]')
        if cell.count() == 0:
            return None
        return cell.inner_text().strip()

    def get_latest_unit(self, metric: str) -> str | None:
        cell = self.page.locator(f'[data-testid="latest-unit-{metric}"]')
        if cell.count() == 0:
            return None
        return cell.inner_text().strip()

    def get_latest_metrics(self) -> dict[str, dict[str, str]]:
        """Return {metric: {'value': ..., 'unit': ...}} from the rendered table."""
        out: dict[str, dict[str, str]] = {}
        count = self._latest_rows.count()
        for idx in range(count):
            cells = self._latest_rows.nth(idx).locator("td")
            metric = cells.nth(0).inner_text().strip()
            value = cells.nth(1).inner_text().strip()
            unit = cells.nth(2).inner_text().strip()
            out[metric] = {"value": value, "unit": unit}
        return out

    def get_history_row_count(self) -> int:
        if self._history_rows.count() == 1:
            text = self._history_rows.first.inner_text().strip()
            if "No history" in text:
                return 0
        return self._history_rows.count()
