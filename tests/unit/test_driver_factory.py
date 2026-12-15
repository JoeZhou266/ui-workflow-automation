"""Unit tests for DriverFactory — no real browser required."""
from __future__ import annotations

from unittest.mock import MagicMock

from src.driver.driver_factory import DriverFactory


def _make_playwright():
    pw = MagicMock()
    for engine_name in ("chromium", "firefox"):
        engine = getattr(pw, engine_name)
        browser = MagicMock()
        context = MagicMock()
        page = MagicMock()
        engine.launch.return_value = browser
        browser.new_context.return_value = context
        context.new_page.return_value = page
    return pw


class TestDriverFactoryEngineMapping:
    def test_chrome_uses_chromium_with_chrome_channel(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="chrome")
        pw.chromium.launch.assert_called_once()
        assert pw.chromium.launch.call_args.kwargs.get("channel") == "chrome"

    def test_firefox_uses_firefox_engine_no_channel(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="firefox")
        pw.firefox.launch.assert_called_once()
        assert "channel" not in pw.firefox.launch.call_args.kwargs

    def test_edge_uses_chromium_with_msedge_channel(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="edge")
        pw.chromium.launch.assert_called_once()
        assert pw.chromium.launch.call_args.kwargs.get("channel") == "msedge"

    def test_headless_flag_forwarded(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="chrome", headless=True)
        assert pw.chromium.launch.call_args.kwargs.get("headless") is True


class TestDriverFactoryBinaryPath:
    """binary_path maps to Playwright's executable_path and suppresses channel."""

    def test_binary_path_sets_executable_path_and_drops_channel(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="chrome", binary_path="/opt/chrome")
        kwargs = pw.chromium.launch.call_args.kwargs
        assert kwargs.get("executable_path") == "/opt/chrome"
        assert "channel" not in kwargs

    def test_no_binary_path_uses_channel(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="chrome", binary_path=None)
        kwargs = pw.chromium.launch.call_args.kwargs
        assert kwargs.get("channel") == "chrome"
        assert "executable_path" not in kwargs


class TestDriverFactoryViewportAndTimeouts:
    def test_viewport_passed_to_new_context(self):
        pw = _make_playwright()
        DriverFactory.create(pw, browser="chrome", window_width=1280, window_height=720)
        context_kwargs = pw.chromium.launch.return_value.new_context.call_args.kwargs
        assert context_kwargs["viewport"] == {"width": 1280, "height": 720}

    def test_timeouts_set_on_context(self):
        pw = _make_playwright()
        DriverFactory.create(
            pw, browser="chrome", page_load_timeout=45, explicit_wait_timeout=20
        )
        context = pw.chromium.launch.return_value.new_context.return_value
        context.set_default_navigation_timeout.assert_called_once_with(45000)
        context.set_default_timeout.assert_called_once_with(20000)

    def test_returns_browser_and_page(self):
        pw = _make_playwright()
        browser, page = DriverFactory.create(pw, browser="chrome")
        assert browser is pw.chromium.launch.return_value
        assert page is pw.chromium.launch.return_value.new_context.return_value.new_page.return_value
