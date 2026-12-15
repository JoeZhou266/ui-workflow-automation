"""Unit tests for DriverManager binary_path threading — no browser required."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.driver.driver_manager import DriverManager


def _make_config(binary_path=None):
    config = MagicMock()
    config.browser = "chrome"
    config.headless = False
    config.window_width = 1920
    config.window_height = 1080
    config.page_load_timeout = 30
    config.explicit_wait_timeout = 10
    config.browser_binary_path = binary_path
    return config


class TestDriverManagerPaths:

    @patch("src.driver.driver_manager.sync_playwright")
    @patch("src.driver.driver_manager.DriverFactory.create")
    def test_binary_path_from_config_is_passed_to_factory(self, mock_create, mock_sync_playwright):
        mock_create.return_value = (MagicMock(), MagicMock())
        manager = DriverManager(_make_config(binary_path="/opt/google/chrome"))
        manager.start()
        assert mock_create.call_args.kwargs["binary_path"] == "/opt/google/chrome"

    @patch("src.driver.driver_manager.sync_playwright")
    @patch("src.driver.driver_manager.DriverFactory.create")
    def test_constructor_binary_path_takes_priority_over_config(self, mock_create, mock_sync_playwright):
        mock_create.return_value = (MagicMock(), MagicMock())
        config = _make_config(binary_path="/config/chrome")
        manager = DriverManager(config, binary_path="/explicit/chrome")
        manager.start()
        assert mock_create.call_args.kwargs["binary_path"] == "/explicit/chrome"

    @patch("src.driver.driver_manager.sync_playwright")
    @patch("src.driver.driver_manager.DriverFactory.create")
    def test_none_binary_path_when_config_has_none(self, mock_create, mock_sync_playwright):
        mock_create.return_value = (MagicMock(), MagicMock())
        manager = DriverManager(_make_config())
        manager.start()
        assert mock_create.call_args.kwargs["binary_path"] is None

    @patch("src.driver.driver_manager.sync_playwright")
    @patch("src.driver.driver_manager.DriverFactory.create")
    def test_start_returns_active_page_wrapping_created_page(self, mock_create, mock_sync_playwright):
        from src.driver.active_page import ActivePage

        fake_page = MagicMock()
        mock_create.return_value = (MagicMock(), fake_page)
        manager = DriverManager(_make_config())
        result = manager.start()
        assert isinstance(result, ActivePage)
        assert result.current is fake_page

    @patch("src.driver.driver_manager.sync_playwright")
    @patch("src.driver.driver_manager.DriverFactory.create")
    def test_stop_closes_browser_and_playwright(self, mock_create, mock_sync_playwright):
        browser = MagicMock()
        mock_create.return_value = (browser, MagicMock())
        pw_instance = mock_sync_playwright.return_value.start.return_value
        manager = DriverManager(_make_config())
        manager.start()

        manager.stop()

        browser.close.assert_called_once()
        pw_instance.stop.assert_called_once()
        assert manager.driver is None
