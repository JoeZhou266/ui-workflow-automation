"""Unit tests for BasePage window/tab management methods using a mocked ActivePage."""
from __future__ import annotations

from unittest.mock import MagicMock
import pytest


def _make_page():
    from src.ui.base_page import BasePage

    page = BasePage.__new__(BasePage)
    page._driver = MagicMock()  # stands in for an ActivePage proxy
    page._wm = MagicMock()
    page._screenshots = MagicMock()
    return page


class TestOpenNewWindow:
    def test_opens_new_page_on_context_and_makes_it_current(self):
        page = _make_page()
        new_page = MagicMock()
        page._driver.context.new_page.return_value = new_page

        page.open_new_window("window")

        page._driver.context.new_page.assert_called_once()
        assert page._driver.current == new_page

    def test_tab_hint_behaves_identically_to_window_hint(self):
        """Playwright has one mechanism for both — a new Page in the same context."""
        page = _make_page()
        new_page = MagicMock()
        page._driver.context.new_page.return_value = new_page

        page.open_new_window("tab")

        page._driver.context.new_page.assert_called_once()
        assert page._driver.current == new_page

    def test_default_type_hint_is_window(self):
        page = _make_page()
        new_page = MagicMock()
        page._driver.context.new_page.return_value = new_page

        page.open_new_window()

        page._driver.context.new_page.assert_called_once()
        assert page._driver.current == new_page


class TestSwitchToLatestWindow:
    def test_waits_then_switches_to_new_page(self):
        page = _make_page()
        old_page = MagicMock()
        new_page = MagicMock()
        page._driver.context.pages = [old_page]

        def fake_wait_for(action, description, timeout=None):
            page._driver.context.pages = [old_page, new_page]
            action()

        page._wm.wait_for.side_effect = fake_wait_for

        page.switch_to_latest_window()

        assert page._driver.current == new_page
        new_page.bring_to_front.assert_called_once()

    def test_uses_set_difference_not_index(self):
        """New page must be identified by set subtraction, not [-1] index."""
        page = _make_page()
        page_a = MagicMock()
        page_b = MagicMock()
        page._driver.context.pages = [page_a]

        def fake_wait_for(action, description, timeout=None):
            page._driver.context.pages = [page_a, page_b]
            action()

        page._wm.wait_for.side_effect = fake_wait_for
        page.switch_to_latest_window()
        assert page._driver.current == page_b

    def test_passes_timeout_to_wait_manager(self):
        """Custom timeout must be forwarded to self._wm.wait_for."""
        page = _make_page()
        old_page = MagicMock()
        new_page = MagicMock()
        page._driver.context.pages = [old_page]

        def fake_wait_for(action, description, timeout=None):
            page._driver.context.pages = [old_page, new_page]
            action()

        page._wm.wait_for.side_effect = fake_wait_for
        page.switch_to_latest_window(timeout=5)

        page._wm.wait_for.assert_called_once()
        _, kwargs = page._wm.wait_for.call_args
        assert kwargs.get("timeout") == 5

    def test_no_new_page_raises_element_action_error(self):
        """Defensive branch: if the wait reports success but no new page actually
        materialized (e.g. it was closed again immediately — a race), raise
        rather than silently proceeding with no target page. Simulates the wait
        "succeeding" without invoking the real poll loop, since that's the one
        path a mocked WaitManager can represent without a real timeout."""
        from src.core.exceptions import ElementActionError

        page = _make_page()
        old_page = MagicMock()
        page._driver.context.pages = [old_page]
        page._wm.wait_for.side_effect = lambda action, description, timeout=None: None

        with pytest.raises(ElementActionError, match="No new window handle found"):
            page.switch_to_latest_window()
